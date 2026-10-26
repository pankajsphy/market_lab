"""Read-only OpenD market data and local, forward-only option quote recordings.

No trade context, account lookup or order endpoint is used. Snapshots are sampled
observations, not historical NBBO or guaranteed executions.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Lock, Thread
import hashlib
import json
import math
import os
import tempfile
import re
import time
import uuid

import pandas as pd

from market_lab.forecasting.distribution.config import symbol
from . import catalog
from .packages import PackageStructure, trade_columns, trades_from_frame, validate_trade
from .strangle import StrangleTrade
from .spreads import SpreadTrade, SpreadStructure, _validate_strikes
from market_lab.forecasting.distribution.data.moomoo_client import MoomooClient
from market_lab.forecasting.distribution.data.storage import json_safe

NY = 'America/New_York'
ID = re.compile(r'[a-f0-9]{32}')
INTERVAL = 10
QUOTE_COLUMNS = ['timestamp', 'contract', 'bid', 'ask', 'bid_size', 'ask_size', 'quote_at', 'source_update_time', 'quality_issue']


def utcnow():
    return pd.Timestamp(datetime.now(timezone.utc))


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def market_time(value):
    try:
        if value is None or str(value) in ('', 'N/A', 'NaT'):
            return None
        timestamp = pd.Timestamp(value)
        if pd.isna(timestamp):
            return None
        return (timestamp.tz_localize(NY) if timestamp.tzinfo is None else timestamp).tz_convert('UTC')
    except (TypeError, ValueError):
        return None


def date_string(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('Choose an expiry date in YYYY-MM-DD format.')
    return pd.Timestamp(value).date().isoformat()


def integer(value, name, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f'{name} must be a whole number between 1 and {maximum}.')
    return value


def quote_row(raw, code, observed):
    """Preserve invalid updates so the replay cannot carry an older valid quote."""
    source = raw.get('update_time')
    quote_at = market_time(source)
    values = [number(raw.get(key)) for key in ('bid_price', 'ask_price', 'bid_vol', 'ask_vol')]
    bid, ask, bid_size, ask_size = values
    issue = ''
    if quote_at is None:
        issue = 'missing_source_timestamp'
    elif quote_at > observed:
        issue = 'future_source_timestamp'
    elif (observed - quote_at).total_seconds() > 60:
        issue = 'stale_snapshot'
    if any(v is None for v in values) or (bid is not None and ask is not None and (bid < 0 or ask <= 0 or bid > ask)):
        issue = issue or 'missing_or_invalid_bid_ask'
    if any(v is None or v < 0 or not v.is_integer() for v in (bid_size, ask_size)):
        issue = issue or 'missing_or_invalid_size'
    if issue in ('missing_source_timestamp', 'future_source_timestamp'):
        # Keep the source value for audit; invalid prices prevent a fabricated fill.
        quote_at, bid, ask = observed, None, None
    return dict(zip(QUOTE_COLUMNS, [observed.isoformat(), code, bid, ask, bid_size, ask_size,
                                    quote_at.isoformat(), str(source or ''), issue]))


def session_for(days, date):
    """US equity regular hours; unknown/afternoon-only calendars fail closed."""
    row = next((r for r in days if str(r.get('time'))[:10] == date), None)
    if row is None:
        raise ValueError('The US equity market has no trading session today.')
    kind = str(row.get('trade_date_type'))
    if kind not in ('WHOLE', 'MORNING'):
        raise ValueError('OpenD returned an unsupported session type; upload an explicit session calendar instead.')
    opening = pd.Timestamp(date + ' 09:30', tz=NY).tz_convert('UTC')
    closing = pd.Timestamp(date + (' 16:00' if kind == 'WHOLE' else ' 13:00'), tz=NY).tz_convert('UTC')
    return {'open_at': opening.isoformat(), 'close_at': closing.isoformat()}


class OpenDData:
    def __init__(self, endpoint, *, client_factory=MoomooClient, now=utcnow):
        self.endpoint = dict(endpoint)
        self.factory, self.now = client_factory, now
        self.lock = Lock()
        self.cache = {}

    def _call(self, action):
        # One local quote context at a time; the existing client applies rate limits.
        with self.lock:
            try:
                with self.factory(self.endpoint['host'], self.endpoint['port']) as client:
                    return action(client, client._require_ctx())
            except (OSError, RuntimeError) as exc:
                if 'OpenD is not reachable' in str(exc):
                    raise RuntimeError(f"OpenD is not reachable at {self.endpoint['host']}:{self.endpoint['port']}. Start Moomoo OpenD and sign in, then try Search again.") from exc
                raise RuntimeError(f'OpenD market data unavailable: {str(exc)[:500]}') from exc

    @staticmethod
    def _reply(reply, label):
        if reply[0] != 0:
            raise RuntimeError(f'{label}: {str(reply[1])[:400]}')
        return reply[1]

    def _cached(self, key, seconds):
        item = self.cache.get(key)
        return item[1] if item and time.monotonic() - item[0] < seconds else None

    def stocks(self, query):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 60:
            raise ValueError('Enter a US stock ticker or company name (1–60 characters).')
        rows = self._cached('stocks', 900)
        if rows is None:
            frame = self._call(lambda c, ctx: self._reply(ctx.get_stock_basicinfo(market='US', stock_type='STOCK'), 'US stock directory'))
            rows = [{'symbol': str(r['code']), 'name': str(r.get('name', ''))} for r in frame.to_dict('records')
                    if str(r.get('code', '')).startswith('US.') and str(r.get('stock_type', 'STOCK')) == 'STOCK']
            self.cache['stocks'] = time.monotonic(), rows
        needle = query.strip().upper()
        matches = [r for r in rows if needle in r['symbol'].removeprefix('US.') or needle in r['name'].upper()]
        matches.sort(key=lambda r: (r['symbol'].removeprefix('US.') != needle.removeprefix('US.'), r['symbol']))
        return {'stocks': matches[:40], 'matched': len(matches)}

    def expiries(self, code):
        code = symbol(code)
        def action(client, ctx):
            snapshots = client.get_market_snapshot([code])
            raw = next((r for r in snapshots if r.get('code') == code), None)
            if not raw or raw.get('option_valid') == True or str(raw.get('stock_owner', '')).startswith('US.'):
                raise ValueError('Choose a US underlying stock, not an option contract.')
            spot = number(raw.get('last_price'))
            if spot is None or spot <= 0:
                raise ValueError('No underlying stock price is available for that ticker.')
            dates = self._reply(ctx.get_option_expiration_date(code), 'Option expiries')
            today = self.now().tz_convert(NY).date().isoformat()
            expiries = sorted({date_string(str(v)) for v in dates.get('strike_time', []) if str(v) >= today})
            return {'symbol': code, 'name': str(raw.get('name', code)), 'spot': spot,
                    'stock_updated_at': str(raw.get('update_time', '')), 'observed_at': self.now().isoformat(), 'expiries': expiries}
        result = self._call(action)
        self.cache[('stock', code)] = time.monotonic(), result
        return result

    def chain(self, code, expiry):
        code, expiry = symbol(code), date_string(expiry)
        stock = self._cached(('stock', code), 120) or self.expiries(code)
        if expiry not in stock['expiries']:
            raise ValueError('Choose one of the listed expiries for this stock.')
        key = ('chain', code, expiry)
        cached = self._cached(key, 120)
        if cached is not None:
            return cached
        def action(client, ctx):
            frame = self._reply(ctx.get_option_chain(code, start=expiry, end=expiry), 'Option chain')
            contracts = []
            for raw in frame.to_dict('records'):
                kind, strike = str(raw.get('option_type', '')).lower(), number(raw.get('strike_price'))
                # No adjusted deliverables, nonstandard multiplier or suspended contracts.
                if (raw.get('stock_owner') != code or str(raw.get('strike_time')) != expiry
                        or number(raw.get('lot_size')) != 100 or str(raw.get('option_standard_type')) != 'STANDARD'
                        or kind not in ('call', 'put') or strike is None or strike <= 0 or raw.get('suspension') == True):
                    continue
                contracts.append({'code': str(raw['code']), 'option_type': kind, 'strike': strike, 'expiry': expiry,
                                  'underlying': code, 'contract_size': 100})
            contracts.sort(key=lambda r: (r['option_type'], r['strike']))
            if not contracts:
                raise ValueError('No eligible standard 100-share contracts were returned for this expiry.')
            # Price nearby contracts in one batch; other strikes receive quotes when selected.
            nearby = sorted(contracts, key=lambda r: abs(r['strike'] - stock['spot']))[:80]
            try:
                snapshots = {r['code']: r for r in client.get_market_snapshot([r['code'] for r in nearby])}
                warning = ''
            except RuntimeError as exc:
                snapshots, warning = {}, 'Contract list loaded, but option quotes are unavailable: ' + str(exc)[:300]
            observed = self.now()
            for contract in contracts:
                raw = snapshots.get(contract['code'], {})
                contract.update(self._display(raw, contract['code'], observed))
            return {**stock, 'expiry': expiry, 'observed_at': observed.isoformat(), 'contracts': contracts, 'warning': warning}
        result = self._call(action)
        self.cache[key] = time.monotonic(), result
        return result

    @staticmethod
    def _display(raw, code, observed):
        q = quote_row(raw, code, observed)
        return {**q, 'last_price': number(raw.get('last_price')), 'iv_percent': number(raw.get('option_implied_volatility')),
                'delta': number(raw.get('option_delta')), 'gamma': number(raw.get('option_gamma')),
                'theta': number(raw.get('option_theta')), 'vega': number(raw.get('option_vega')),
                'open_interest': number(raw.get('option_open_interest')), 'volume': number(raw.get('volume'))}

    def selection(self, payload):
        """(stock, expiry, contracts) for a preview or recording.

        Two-leg strategies name `first_contract` and `second_contract`. Package
        strategies name a contract per leg in `legs`, from `expiry`, or from
        `back_expiry` for the later leg of a calendar or diagonal; each
        contract then carries its `role`.
        """
        code, expiry = symbol(payload.get('symbol', '')), date_string(payload.get('expiry'))
        strategy = payload.get('strategy', 'strangle')
        chain = self.chain(code, expiry)
        if strategy == 'strangle' or strategy in ('ratio_spread', 'backspread'):
            by_code = {r['code']: r for r in chain['contracts']}
            keys = [payload.get('first_contract'), payload.get('second_contract')]
            if any(not isinstance(k, str) or k not in by_code for k in keys) or keys[0] == keys[1]:
                raise ValueError('Choose two distinct contracts from the selected stock and expiry.')
            return code, expiry, [by_code[k] for k in keys]
        spec = catalog.get(strategy)
        chains = {'front': chain}
        if spec.time_spread:
            back = date_string(payload.get('back_expiry'))
            if back <= expiry:
                raise ValueError('Choose a later expiry for the later leg.')
            chains['back'] = self.chain(code, back)
        legs = payload.get('legs')
        if not isinstance(legs, dict) or set(legs) != {r.name for r in spec.roles}:
            raise ValueError(f'Choose a contract for every leg of the {spec.label.lower()}.')
        contracts = []
        for role in spec.roles:
            found = {r['code']: r for r in chains[role.expiry]['contracts']}.get(legs[role.name])
            if found is None:
                raise ValueError(f'Choose the {role.label.lower()} leg from its listed contracts.')
            if found['option_type'] != role.option_type:
                raise ValueError(f'The {role.label.lower()} leg must be a {role.option_type}.')
            contracts.append({**found, 'role': role.name})
        if len({c['code'] for c in contracts}) != len(contracts):
            raise ValueError('Each leg must be a different contract.')
        return code, expiry, contracts

    def sample(self, code, contracts):
        codes = [r['code'] for r in contracts]
        def action(client, ctx):
            raw = {r['code']: r for r in client.get_market_snapshot([code, *codes])}
            observed = self.now()
            stock = raw.get(code, {})
            rows = []
            for contract in codes:
                record = raw.get(contract, {})
                size = number(record.get('option_contract_size'))
                if size is not None and size != 100:
                    raise ValueError('OpenD reports an adjusted contract size; this replay supports 100-share contracts only.')
                rows.append(self._display(record, contract, observed))
            return {'observed_at': observed.isoformat(), 'spot': number(stock.get('last_price')),
                    'stock_updated_at': str(stock.get('update_time', '')), 'quotes': rows}
        return self._call(action)

    def preview(self, payload):
        code, expiry, contracts = self.selection(payload)
        back = sorted({c['expiry'] for c in contracts} - {expiry})
        return {'symbol': code, 'expiry': expiry, 'back_expiry': back[0] if back else None,
                'contracts': contracts, **self.sample(code, contracts)}

    def calendar(self, date):
        days = self._call(lambda c, ctx: self._reply(ctx.request_trading_days(market='US', start=date, end=date), 'US trading calendar'))
        return session_for(days, date)


class Recordings:
    """One bounded recording at a time. Files survive browser and server restarts."""
    def __init__(self, root, gateway, *, threaded=True):
        self.root, self.gateway = Path(root), gateway
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock, self.event = Lock(), Event()
        self.active, self.thread, self.threaded = None, None, threaded

    def _folder(self, capture_id):
        if not isinstance(capture_id, str) or not ID.fullmatch(capture_id):
            raise ValueError('Invalid recording identifier.')
        folder = (self.root / capture_id).resolve()
        if not folder.is_relative_to(self.root.resolve()):
            raise ValueError('Invalid recording directory.')
        for name in ('recording.json', 'quotes.csv', 'entries.csv', 'sessions.csv'):
            if not (folder / name).resolve().is_relative_to(folder):
                raise ValueError('Invalid recording file.')
        return folder

    def _write(self, path, content):
        fd, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
        try:
            with os.fdopen(fd, 'w') as stream:
                stream.write(content)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _save(self, record):
        self._write(self._folder(record['id']) / 'recording.json', json.dumps(json_safe(record), allow_nan=False))

    def get(self, capture_id):
        record = json.loads((self._folder(capture_id) / 'recording.json').read_text())
        if record['status'] == 'recording' and self.active != capture_id:
            record['status'] = 'interrupted'
            record['error'] = 'Recording stopped when the server restarted; no missing quotes were filled in.'
        return record

    def history(self):
        records = []
        for folder in self.root.iterdir():
            if ID.fullmatch(folder.name):
                try:
                    records.append(self.get(folder.name))
                except (OSError, ValueError):
                    continue
        return sorted(records, key=lambda r: r['created_at'], reverse=True)[:50]

    def start(self, payload):
        with self.lock:
            if self.active:
                raise ValueError('A quote recording is already running. Stop it before starting another.')
            strategy = payload.get('strategy', 'strangle')
            if strategy != 'strangle' and strategy not in catalog.STRATEGIES:
                raise ValueError('Choose a valid strategy.')
            settings = payload.get('structure', {})
            if not isinstance(settings, dict) or 'strategy' in settings:
                raise ValueError('Invalid spread settings.')
            two_leg = strategy in ('strangle', 'ratio_spread', 'backspread')
            structure = (None if strategy == 'strangle' else SpreadStructure(strategy=strategy, **settings) if two_leg
                         else PackageStructure(strategy=strategy, **settings))
            quantity = integer(payload.get('quantity', 1), 'Spread units', 100)
            minutes = integer(payload.get('duration_minutes', 5), 'Recording minutes', 390)
            code, expiry, contracts = self.gateway.selection(payload)
            now = self.gateway.now()
            session = self.gateway.calendar(now.tz_convert(NY).date().isoformat())
            sample = self.gateway.sample(code, contracts)
            entry = pd.Timestamp(sample['observed_at'])
            final = entry + pd.Timedelta(minutes=minutes)
            expiry_at = pd.Timestamp(expiry + ' 16:00', tz=NY).tz_convert('UTC')   # the nearest leg's expiry
            if not pd.Timestamp(session['open_at']) <= entry < pd.Timestamp(session['close_at']):
                raise ValueError('Recording is available during the US regular session only. You can browse option chains now.')
            if final + pd.Timedelta(seconds=60) >= min(pd.Timestamp(session['close_at']), expiry_at):
                raise ValueError('Choose a shorter recording window: final exit plus its 60-second retry must precede the session close and expiry.')
            stock_time = market_time(sample['stock_updated_at'])
            if (sample['spot'] is None or sample['spot'] <= 0 or stock_time is None
                    or not 0 <= (entry - stock_time).total_seconds() <= 60):
                raise ValueError('A fresh underlying stock quote is required to start a recording.')
            if any(q['quality_issue'] for q in sample['quotes']):
                raise ValueError('Every leg needs fresh bid/ask data and sizes to start. Check option quote permissions or choose more liquid strikes.')
            capture_id = uuid.uuid4().hex
            common = dict(trade_id='opend-' + capture_id, symbol=code, entry_at=entry, exit_at=final,
                          expiry_at=expiry_at, spot=sample['spot'], quantity=quantity)
            if not two_leg:
                row = {k: v for k, v in common.items() if k != 'expiry_at'}
                for contract in contracts:
                    name = contract['role']
                    row[name + '_contract'], row[name + '_strike'] = contract['code'], contract['strike']
                    leg_expiry = pd.Timestamp(contract['expiry'] + ' 16:00', tz=NY).tz_convert('UTC')
                    if structure.spec.time_spread:
                        row[name + '_expiry'] = leg_expiry
                    else:
                        row['expiry_at'] = leg_expiry
                row['earnings_at'] = ''
                required, optional = trade_columns(strategy)
                entries = pd.DataFrame([row])[required + optional]
                validate_trade(trades_from_frame(entries, strategy)[0], structure)
            else:
                first, second = contracts
                if strategy == 'strangle':
                    if first['option_type'] != 'call' or second['option_type'] != 'put':
                        raise ValueError('A strangle needs a call first and a put second.')
                    trade = StrangleTrade(**common, call_contract=first['code'], put_contract=second['code'],
                                          call_strike=first['strike'], put_strike=second['strike'])
                else:
                    if any(c['option_type'] != structure.option_type for c in contracts):
                        raise ValueError('Both contracts must match the selected call/put strategy.')
                    trade = SpreadTrade(**common, long_contract=first['code'], short_contract=second['code'],
                                        long_strike=first['strike'], short_strike=second['strike'])
                    _validate_strikes(trade, structure)
                entries = pd.DataFrame([asdict(trade)])
            back = sorted({c.get('expiry', expiry) for c in contracts} - {expiry})
            record = {'id': capture_id, 'status': 'recording', 'source': 'moomoo_opend_recording', 'symbol': code,
                      'expiry': expiry, 'back_expiry': back[0] if back else None, 'strategy': strategy, 'structure': ({k:v for k,v in asdict(structure).items() if k != 'strategy'} if structure else {}),
                      'contracts': contracts, 'quantity': quantity, 'created_at': entry.isoformat(), 'planned_exit_at': final.isoformat(),
                      'deadline': (final + pd.Timedelta(seconds=60)).isoformat(), 'interval_seconds': INTERVAL,
                      'samples': 1, 'quote_rows': len(contracts), 'last_observed_at': entry.isoformat(), 'error': '', 'quality_issues': 0}
            folder = self._folder(capture_id)
            folder.mkdir()
            self._write(folder / 'entries.csv', entries.to_csv(index=False))
            self._write(folder / 'sessions.csv', pd.DataFrame([session]).to_csv(index=False))
            self._write(folder / 'quotes.csv', pd.DataFrame(sample['quotes'])[QUOTE_COLUMNS].to_csv(index=False))
            self.active = capture_id
            self.event.clear()
            self._save(record)
            if self.threaded:
                self.thread = Thread(target=self._record, args=(capture_id,), daemon=True)
                self.thread.start()
            return record

    def tick(self, capture_id):
        """Collect one sample; separated from waiting for deterministic tests."""
        with self.lock:
            record = self.get(capture_id)
            if record['status'] != 'recording':
                return record
            if self.gateway.now() > pd.Timestamp(record['deadline']):
                record['status'] = 'completed'
                self.active = None
                self._save(record)
                return record
        try:
            sample = self.gateway.sample(record['symbol'], record['contracts'])
            failure = ''
        except (RuntimeError, ValueError, OSError) as exc:
            sample, failure = None, str(exc)[:600]
        with self.lock:
            record = self.get(capture_id)
            if record['status'] != 'recording':
                return record
            observed = pd.Timestamp(sample['observed_at']) if sample else self.gateway.now()
            if sample and observed > pd.Timestamp(record['last_observed_at']) and observed <= pd.Timestamp(record['deadline']):
                folder = self._folder(capture_id)
                # Atomically publish the accumulated file so downloads never see a partial row.
                existing = (folder / 'quotes.csv').read_text()
                self._write(folder / 'quotes.csv', existing + pd.DataFrame(sample['quotes'])[QUOTE_COLUMNS].to_csv(index=False, header=False))
                record['samples'] += 1
                record['quote_rows'] += len(sample['quotes'])
                record['last_observed_at'] = observed.isoformat()
                record['quality_issues'] += sum(bool(q['quality_issue']) for q in sample['quotes'])
            record['error'] = failure
            if observed >= pd.Timestamp(record['deadline']):
                record['status'] = 'completed'
                self.active = None
            self._save(record)
            return record

    def _record(self, capture_id):
        try:
            while not self.event.wait(INTERVAL):
                if self.tick(capture_id)['status'] != 'recording':
                    break
        except Exception as exc:
            with self.lock:
                record = self.get(capture_id)
                if record['status'] == 'recording':
                    record.update(status='failed', error='Recording stopped: ' + str(exc)[:500])
                    self.active = None
                    self._save(record)

    def stop(self, capture_id):
        with self.lock:
            record = self.get(capture_id)
            if record['status'] == 'recording':
                record['status'] = 'stopped'
                record['error'] = 'Stopped early. The planned final exit is unchanged; missing exits remain incomplete.'
                self.event.set()
                self.active = None
                self._save(record)
            return record

    def frames(self, capture_id):
        with self.lock:
            record = self.get(capture_id)
            if record['status'] == 'recording':
                raise ValueError('Wait for the recording to finish, or stop it before comparing targets.')
            folder = self._folder(capture_id)
            payloads = {k: (folder / (name + '.csv')).read_bytes() for k, name in [('quotes','quotes'), ('trades','entries'), ('sessions','sessions')]}
            from io import BytesIO
            frames = [pd.read_csv(BytesIO(payloads[k])) for k in ('quotes', 'trades', 'sessions')]
            hashes = {k: {'sha256': hashlib.sha256(v).hexdigest()} for k,v in payloads.items()}
            return record, frames, hashes

    def close(self):
        if self.active:
            self.stop(self.active)
        self.event.set()

"""The brief: a standing structured read, separate from the chat.

The format itself is a prompt and cannot be unit tested -- what can, and what
would break silently, is the wiring: that a brief gathers the same
measurements research does, that it does not inherit the chat's system
prompt, that it is stored as research, and that the two prompts cannot drift
apart in the calibration they share.
"""

import pytest

from market_lab.dashboard_api import claude_routes
from market_lab.dashboard_api import claude_routes as routes
from market_lab.dashboard_api.claude_bridge import (
    _BRIEF_PROMPT,
    _PROMPTS,
    _RESEARCH_BODY,
    _RESEARCH_PROMPT,
)
from market_lab.dashboard_api.claude_routes import _BRIEF_REQUEST, AskRequest, _prompt
from tests.dashboard_api.test_research_notes_routes import (  # noqa: F401
    _answer,
    _stream,
    client,
    isolated_db,
)


def _req(**over) -> AskRequest:
    body = {"question": "ignored", "mode": "brief", "symbol": "ZIP.AX"}
    body.update(over)
    return AskRequest(**body)


# ------------------------------------------------------- the shared calibration
def test_both_modes_share_one_body_of_calibration():
    """Everything about what the blocks mean -- the divergence caveats, the
    sample-size rule, the wave fit scores, the four-day staleness on short
    interest -- is written once. A lesson added for research applies to the
    brief without anyone remembering to copy it, which is the only way two
    long prompts stay honest with each other."""
    assert _BRIEF_PROMPT.startswith(_RESEARCH_BODY)
    assert _RESEARCH_PROMPT.startswith(_RESEARCH_BODY)


def test_only_the_shape_differs():
    brief_tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):]
    research_tail = _RESEARCH_PROMPT[len(_RESEARCH_BODY):]

    assert "Scenario A" in brief_tail and "Scenario A" not in research_tail
    # Research answers a question and may be one sentence; the brief is a
    # standing document with fixed sections. Both may use tables now, but
    # only the brief mandates where.
    assert "Do not impose structure the answer lacks" in research_tail
    assert "Do not impose structure" not in brief_tail


def test_the_brief_is_its_own_mode():
    assert _PROMPTS["brief"] is _BRIEF_PROMPT
    assert _PROMPTS["brief"] != _PROMPTS["research"]


# ------------------------------------------------------------ what it forbids
def test_the_brief_still_refuses_to_advise():
    """The source format this is modelled on publishes trade calls. This one
    may not, and the instruction has to survive in the half of the prompt
    that was rewritten."""
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):]

    assert "must not tell the user to buy or sell" in tail
    assert "no entry, no stop, no position size" in tail


def test_a_liquidity_pool_is_named_as_a_located_draw_not_a_projection():
    """The refinement a second BigBeluga post prompted.

    Their targets are not extrapolations -- "Peak liquidity zone: $16.813
    (November high)" is a place where stops rest. We detect exactly that
    (`core/liquidity.py`), and the CONTEXT already carries it as "the draw".
    So a pool gets named with its ATR distance and its stack depth, under an
    explicit statement that the *location* is measured and the chance of
    reaching it is not -- which is a different claim from a projection with
    no rate, and a more useful one.
    """
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):]

    flat = tail.replace("\\\n", "")

    assert "the draw" in flat
    assert "`stacked` count every time" in flat
    # It may only come from a block that actually carries a pool. The
    # key-level stacks name "liquidity" as a contributing family without the
    # price, the depth, or whether it still rests -- exactly enough to invent
    # a draw from and not enough to report one.
    assert "never assemble" in flat and "key-level stacks" in flat
    # The honesty that separates a located pool from a projection.
    assert "not a forecast" in flat or "location is measured" in flat


def test_pools_are_reported_on_both_sides():
    """The third BigBeluga post makes this the heart of the format: the pool
    above is the draw, the pool below is what a pullback collects on the way
    ("the first pool price has to collect"). Reporting one side describes half
    the map, and leaves Scenario A predicting a dip without saying where it
    would be met."""
    flat = _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\
", "")

    assert "Report both sides" in flat
    assert "pool below is what a pullback would collect" in flat


def test_the_warning_level_is_distinct_from_the_invalidation():
    """They are different events. A close below the pool the pullback was
    meant to collect turns a sweep into a breakdown long before the protected
    low goes, and a brief that names only the far level reads as intact
    through the entire move that ruins it."""
    flat = _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\
", "")

    assert "earlier warning" in flat
    assert "turns a sweep into a breakdown" in flat


def test_a_delivered_objective_is_named_as_delivered():
    """An extension price has already cleared is history. Listing it as
    pending is the easiest way for a brief to look prescient about something
    that already happened."""
    flat = _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\
", "")

    assert "already been delivered" in flat


def test_a_spent_liquidity_pool_is_never_offered_as_a_draw():
    """A pool closed through has been consumed; quoting it as a destination
    points at something that is no longer there. A wick sweep is different --
    the level was defended -- and the CONTEXT distinguishes them, so the
    brief has no excuse to."""
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):]

    assert "swept **by a close** is spent" in tail.replace("\\\n", "")
    assert "swept by a wick was defended" in tail.replace("\\\n", "")


def test_scenario_b_offers_both_shapes_not_just_the_sweep():
    """The prompt was written from one post, whose Scenario B was a deeper
    sweep. The second post's is a direct continuation -- no retrace offered
    at all. Both are the same rule (another path for the *same* bias), so
    neither may be the default."""
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\\\n", "")

    assert "deeper sweep" in tail and "direct continuation" in tail
    assert "do not default to the sweep" in tail
    # And the bear case still belongs in Invalidation, not here.
    assert "The bear case is invalidation" in tail


def test_precision_discipline_covers_atr_distances_too():
    """Both source posts quote three decimals on a twelve-dollar asset. The
    same theatre is available in an ATR distance, and the CONTEXT hands one
    over at full float precision."""
    assert "2.7361 ATR" in _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\\\n", "")


def test_a_target_may_only_carry_a_rate_that_was_measured():
    """The one attainment rate this repo has measured is for channel and
    wedge breaks. Letting the model attach a hit rate to a value-area edge or
    a wave projection would be inventing a number, which is worse than
    leaving it off."""
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):]

    flat = tail.replace("\\\n", "")

    # The one rate this repo actually measured, and it belongs to exactly one
    # kind of target.
    assert "40.5%" in flat and "48.2%" in flat
    assert "channel and wedge breaks" in flat
    # Everything else is named without a rate, and inventing one is worse
    # than leaving it off.
    assert "has not been measured here" in flat
    assert "Never attach a hit rate to a level that does not have one" in flat


def test_the_level_that_decides_must_come_from_the_context():
    """A brief invents its own level the moment it is allowed to, and an
    invented level is worse than no brief -- it looks exactly like a measured
    one."""
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):]

    assert "never derived \\\nby you" in tail or "never derived by you" in tail.replace("\\\n", "")


# ----------------------------------------------------------------- the routing
def test_a_brief_gathers_the_same_measurements_research_does(monkeypatch):
    seen = []
    monkeypatch.setattr(routes, "_research", lambda sym: seen.append(sym) or ["LADDER: ..."])

    text = _prompt(_req())

    assert seen == ["ZIP.AX"]
    assert "CONTEXT (research on ZIP.AX" in text
    assert "LADDER: ..." in text


def test_the_backend_owns_the_wording_not_the_browser(monkeypatch):
    """The button sends no prose. If the request text lived in the frontend it
    could drift out of step with the format the system prompt describes, and
    nothing would catch it."""
    monkeypatch.setattr(routes, "_research", lambda sym: ["LADDER: ..."])

    text = _prompt(_req(question="please write me something nice"))

    assert text.endswith(_BRIEF_REQUEST)
    assert "something nice" not in text


def test_a_brief_without_a_ticker_says_so_rather_than_inventing_one():
    text = _prompt(_req(symbol=None))

    assert "no ticker set" in text
    assert text.endswith(_BRIEF_REQUEST)


def test_a_failed_context_gather_still_produces_a_request(monkeypatch):
    """The gather touches the gateway, news and several databases. One of them
    being down should degrade the brief, not refuse it."""
    def explode(_sym):
        raise RuntimeError("moomoo is not running")

    monkeypatch.setattr(routes, "_research", explode)

    text = _prompt(_req())

    assert "context unavailable: RuntimeError" in text
    assert text.endswith(_BRIEF_REQUEST)


def test_a_brief_is_stored_as_research_on_the_ticker(monkeypatch, isolated_db):
    """A brief is the standing read the next question should start from, so it
    goes in the same store every other answer does."""
    monkeypatch.setattr(claude_routes.bridge, "ask",
                        _answer("# ZIP.AX | Order block held\n\n## The bias\nBullish above 2.34."))

    client.post("/api/claude/ask", json={
        "question": "brief", "mode": "brief", "symbol": "ZIP.AX"})

    notes = isolated_db.list("ZIP.AX")
    assert len(notes) == 1
    assert "Order block held" in notes[0]["answer"]


def test_a_brief_that_errored_is_never_stored(monkeypatch, isolated_db):
    """Half a brief saved as research would be read back as a settled view
    with its invalidation missing -- the one section that makes it checkable."""
    monkeypatch.setattr(claude_routes.bridge, "ask", _stream(
        {"type": "text", "text": "# ZIP.AX | "},
        {"type": "error", "error": "claude exited"},
    ))

    client.post("/api/claude/ask", json={
        "question": "brief", "mode": "brief", "symbol": "ZIP.AX"})

    assert isolated_db.list("ZIP.AX") == []


def test_the_brief_mode_reaches_the_bridge(monkeypatch, isolated_db):
    """The mode picks the system prompt at spawn, so a brief arriving as
    "research" would answer in prose and nothing would look wrong."""
    seen = {}

    def _ask(prompt, session_id=None, mode="chart"):
        seen["mode"] = mode
        seen["session_id"] = session_id
        yield {"type": "text", "text": "ok"}
        yield {"type": "done"}

    monkeypatch.setattr(claude_routes.bridge, "ask", _ask)

    client.post("/api/claude/ask", json={
        "question": "brief", "mode": "brief", "symbol": "ZIP.AX"})

    assert seen["mode"] == "brief"
    # No session id: the prompt is fixed for the life of a CLI subprocess, so
    # reusing the chat's session would silently answer with the wrong one.
    assert seen["session_id"] is None


def test_a_turn_that_ends_badly_is_not_cached_even_without_an_error_event(
        monkeypatch, isolated_db):
    """The CLI can fail on the closing `done` rather than by emitting an
    `error`. Checking only for `error` cached those as settled research --
    and a brief is exactly the thing later questions build on."""
    monkeypatch.setattr(claude_routes.bridge, "ask", _stream(
        {"type": "text", "text": "# ZIP.AX | partial"},
        {"type": "done", "is_error": True},
    ))

    client.post("/api/claude/ask", json={
        "question": "brief", "mode": "brief", "symbol": "ZIP.AX"})

    assert isolated_db.list("ZIP.AX") == []


def test_a_clean_turn_is_still_cached(monkeypatch, isolated_db):
    """The guard above must not swallow ordinary successes -- `done` carries
    is_error on every turn, false on the good ones."""
    monkeypatch.setattr(claude_routes.bridge, "ask", _stream(
        {"type": "text", "text": "# ZIP.AX | fine"},
        {"type": "done", "is_error": False},
    ))

    client.post("/api/claude/ask", json={
        "question": "brief", "mode": "brief", "symbol": "ZIP.AX"})

    assert len(isolated_db.list("ZIP.AX")) == 1


def test_both_modes_are_told_they_render_as_markdown():
    """They are rendered by the same component, so neither should be emitting
    pipes and asterisks as literal text."""
    for prompt in (_BRIEF_PROMPT, _RESEARCH_PROMPT):
        tail = prompt[len(_RESEARCH_BODY):].replace("\\\n", "")
        assert "table" in tail


def test_the_brief_puts_its_levels_in_a_table():
    """Three levels with a role and a provenance each is the same three fields
    repeated -- which is what a table is for. As prose the reader has to hold
    three prices in their head to compare them."""
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\\\n", "")

    assert "levels** section is a ladder table" in tail
    assert "Everything else is prose" in tail


def test_research_is_told_when_not_to_use_structure():
    """The failure mode of 'you may use tables' is a two-row table wrapping a
    one-sentence answer. The restraint clause is the half that keeps short
    answers short."""
    tail = _RESEARCH_PROMPT[len(_RESEARCH_BODY):].replace("\\\n", "")

    assert "Do not impose structure the answer lacks" in tail
    assert "is a sentence" in tail


# ------------------------------- the invalidation rule a review caught wrong
def test_a_wave_entry_is_invalidated_by_a_trade_not_a_close():
    """The defect a review of a real 4DX brief found, and the worst error this
    format can make: it told the reader a dead setup was still alive.

    `core/wave_entries.py` ends a long count when a bar's *low* goes through
    the invalidation, whatever the close does -- "the count is wrong
    regardless of where price sits relative to the zone". The brief carried
    BigBeluga's sweep convention as a blanket rule ("a break is a candle
    close, not a wick"), which is right for a structural level and exactly
    backwards here.
    """
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\\\n", "")

    assert "A **wave entry** does not" in tail
    assert "the low for a long, the high for a short" in tail
    assert "already invalidated it" in tail
    # And the sweep convention survives where it does belong.
    assert "A **structural** level" in tail and "sweep convention" in tail


def test_the_fit_score_is_not_attached_to_an_entry_level():
    """A count is fitted and scored; an entry zone is projected from pivots and
    a Fibonacci extension and never scored at all. Quoting the count's 0.69
    beside an entry level reads as though the level had been scored."""
    assert "two different objects" in _RESEARCH_BODY.replace("\\\n", "")
    assert "carries no fit score" in _RESEARCH_BODY.replace("\\\n", "")


def test_a_watchlist_rate_may_not_be_restated_as_this_tickers():
    """49.6% over 7,821 is a population statistic the CONTEXT explicitly
    labels "on this watchlist". Dropped, it becomes a claim about the name in
    front of you -- and a 12-trade intraday result does not become an edge by
    sitting beside it."""
    body = _RESEARCH_BODY.replace("\\\n", "")

    assert "not this ticker's rate" in body
    assert "not evidence for a daily read" in body
    assert "Say which population, every time." in body


def test_a_rate_is_always_read_against_what_it_has_to_beat():
    """Three baselines, because a bare percentage hides all of them: the
    unconditional rate, the breakeven its own reward:risk demands, and how
    many cells were tested to find it."""
    body = _RESEARCH_BODY.replace("\\\n", "")

    assert "not a finding; it needs the rate it has to beat" in body
    assert "unconditional rate beside the conditional" in body
    assert "55% is strong at 1:2 and losing at 1:0.5" in body
    assert "chances for noise to look like a result" in body


def test_overlapping_measurements_are_flagged_as_arithmetic():
    """The cheapest way to manufacture a correlation is to measure the same
    price move twice. Reproduced on NFLX: 73.9% on overlapping windows
    against 54.1% measured open-to-close within each."""
    body = _RESEARCH_BODY.replace("\\\n", "")

    assert "share their inputs will agree" in body
    assert "19 of 24 hours" in body
    assert "after that window has closed" in body


# ----------------------------------------- the restructure, after a worked example
def test_the_levels_are_a_ladder_with_both_sides_of_price():
    """Restructured against a vendor write-up whose most useful element was a
    resistance/support ladder with a 'why' column. One decisive level still
    anchors the read -- that is what makes a brief checkable -- but a reader
    acting on it needs the map around it, not a single price."""
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\\\n", "")

    assert "## The levels" in tail
    assert "nearest-first above and below" in tail
    assert "what makes it one" in tail
    # The anchor survives the restructure, demoted to a subsection.
    assert "### The level that decides" in tail
    assert "Never round a level into a tidy number" in tail


def test_the_opening_section_leads_with_figures():
    """A brief that opens with adjectives is not checkable. Price, the day's
    range and the position in the 52-week range are the things a reader can
    verify before trusting anything that follows."""
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\\\n", "")

    assert "## Where it stands" in tail
    assert "52-week range" in tail
    assert "Lead with figures, not adjectives" in tail


def test_analyst_targets_are_labelled_a_poll_not_a_forecast():
    """The enrichment most likely to be misread. A consensus target is a poll
    of opinions with no hit rate attached; quoting the mean alone turns twelve
    people disagreeing from 3.20 to 5.84 into a destination."""
    tail = _BRIEF_PROMPT[len(_RESEARCH_BODY):].replace("\\\n", "")

    assert "poll of opinions, never as a probability" in tail
    assert "spread and the count rather than the mean alone" in tail
    # And the vendor is named, because fundamentals disagree between them.
    assert "Say the vendor" in tail

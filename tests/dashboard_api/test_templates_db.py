"""Chart templates.

A template is a saved way of *looking* at a chart. The tests that matter pin
the two decisions that follow from that: it never carries a symbol, and it
outlives the catalog it was saved against.
"""

import pytest

from market_lab.dashboard_api.templates_db import MAX_NAME_LENGTH, TemplatesDB


@pytest.fixture
def db(tmp_path):
    return TemplatesDB(db_path=str(tmp_path / "templates.db"))


def _make(db, name="Swing study", **kw):
    body = dict(ktype="daily", lookback_days=380,
                indicators=["structure", "ema10", "sfp_liquidity_combo"])
    body.update(kw)
    return db.create(name.lower().replace(" ", "-"), name, **body)


# --------------------------------------------------------------- storing
def test_a_template_round_trips(db):
    created = _make(db)

    stored = db.get(created["id"])

    assert stored["name"] == "Swing study"
    assert stored["ktype"] == "daily"
    assert stored["lookback_days"] == 380
    assert stored["indicators"] == ["structure", "ema10", "sfp_liquidity_combo"]


def test_a_template_carries_no_symbol(db):
    """The whole point: a way of looking, not a thing to look at. A template
    that pinned a ticker would be a saved card, which a tab already is.
    """
    stored = db.get(_make(db)["id"])

    assert "symbol" not in stored


def test_indicators_and_setups_share_one_list(db):
    """The catalog treats them as one -- `sfp_liquidity_combo` is an id
    exactly as `ema10` is -- so splitting them here would invent a
    distinction the renderer does not have.
    """
    stored = db.get(_make(db)["id"])

    assert "ema10" in stored["indicators"]
    assert "sfp_liquidity_combo" in stored["indicators"]


def test_duplicate_indicators_are_dropped_but_order_is_kept(db):
    created = _make(db, indicators=["structure", "ema10", "structure", "volume"])

    assert created["indicators"] == ["structure", "ema10", "volume"]


def test_a_duplicate_name_is_refused_case_insensitively(db):
    """A name is how a template is picked from a menu, so two the same is a
    usability bug.
    """
    _make(db, "Swing study")

    with pytest.raises(ValueError, match="already exists"):
        _make(db, "SWING STUDY")


def test_a_blank_or_overlong_name_is_refused(db):
    with pytest.raises(ValueError):
        _make(db, "   ")
    with pytest.raises(ValueError):
        _make(db, "x" * (MAX_NAME_LENGTH + 1))


def test_an_empty_indicator_set_is_allowed(db):
    """A bare chart is a legitimate way of looking at one."""
    created = _make(db, indicators=[])

    assert created["indicators"] == []


# -------------------------------------------------------------- changing
def test_a_template_can_be_renamed(db):
    created = _make(db)

    assert db.update(created["id"], name="Renamed") is True
    assert db.get(created["id"])["name"] == "Renamed"


def test_a_template_can_be_overwritten_with_a_different_setup(db):
    created = _make(db)

    db.update(created["id"], ktype="4h", lookback_days=60, indicators=["volume"])

    stored = db.get(created["id"])
    assert (stored["ktype"], stored["lookback_days"]) == ("4h", 60)
    assert stored["indicators"] == ["volume"]


def test_renaming_onto_an_existing_name_is_refused(db):
    _make(db, "First")
    second = _make(db, "Second")

    with pytest.raises(ValueError, match="already exists"):
        db.update(second["id"], name="First")


def test_an_unknown_field_is_refused_rather_than_ignored(db):
    created = _make(db)

    with pytest.raises(ValueError, match="Unknown template field"):
        db.update(created["id"], symbol="AAPL")


def test_updating_a_missing_template_reports_it(db):
    assert db.update("nope", name="x") is False


def test_deleting_reports_whether_it_matched(db):
    created = _make(db)

    assert db.delete(created["id"]) is True
    assert db.delete(created["id"]) is False


def test_the_list_is_newest_first(db):
    _make(db, "One")
    _make(db, "Two")

    assert [t["name"] for t in db.list()][0] == "Two"

import pytest

from market_lab.dashboard_api.cards_db import CardsDB


@pytest.fixture
def db(tmp_path):
    return CardsDB(db_path=str(tmp_path / "chart_cards.db"))


def test_starts_empty(db):
    assert db.list_tabs() == []


def test_tab_round_trip(db):
    created = db.create_tab("t1", "Charts", symbol="bhp.ax")

    assert created["symbol"] == "BHP.AX"  # normalized on the way in
    assert db.list_tabs() == [{"id": "t1", "name": "Charts", "symbol": "BHP.AX", "position": 0}]


def test_tabs_append_in_order(db):
    db.create_tab("t1", "One")
    db.create_tab("t2", "Two")
    db.create_tab("t3", "Three")

    assert [t["position"] for t in db.list_tabs()] == [0, 1, 2]
    assert [t["id"] for t in db.list_tabs()] == ["t1", "t2", "t3"]


def test_reorder_tabs(db):
    for i in range(3):
        db.create_tab(f"t{i}", f"Tab {i}")

    db.reorder_tabs(["t2", "t0", "t1"])

    assert [t["id"] for t in db.list_tabs()] == ["t2", "t0", "t1"]


def test_rename_and_reticker_a_tab(db):
    db.create_tab("t1", "Charts")

    db.update_tab("t1", name="ASX swing", symbol="ltr.ax")

    tab = db.list_tabs()[0]
    assert tab["name"] == "ASX swing"
    assert tab["symbol"] == "LTR.AX"


def test_unknown_tab_field_is_rejected(db):
    db.create_tab("t1", "Charts")
    with pytest.raises(ValueError):
        db.update_tab("t1", colour="red")


def test_updating_a_missing_tab_raises(db):
    with pytest.raises(KeyError):
        db.update_tab("nope", name="x")


def test_card_round_trip(db):
    db.create_tab("t1", "Charts")

    created = db.create_card("c1", "t1", ktype="15min", lookback_days=10, indicators=["rsi"])

    assert created["position"] == 0
    cards = db.list_cards("t1")
    assert len(cards) == 1
    assert cards[0]["ktype"] == "15min"
    assert cards[0]["lookback_days"] == 10
    assert cards[0]["indicators"] == ["rsi"]


def test_a_new_card_inherits_the_tab_symbol_by_default(db):
    # NULL symbol is the "follow the tab" signal, so a multi-timeframe tab
    # retickers in one edit rather than one per card.
    db.create_tab("t1", "Charts", symbol="BHP.AX")
    db.create_card("c1", "t1")

    assert db.list_cards("t1")[0]["symbol"] is None


def test_a_card_can_be_pinned_to_its_own_symbol(db):
    db.create_tab("t1", "Charts", symbol="BHP.AX")
    db.create_card("c1", "t1", symbol="ltr.ax")

    assert db.list_cards("t1")[0]["symbol"] == "LTR.AX"


def test_clearing_a_pinned_symbol_returns_the_card_to_the_tab(db):
    db.create_tab("t1", "Charts", symbol="BHP.AX")
    db.create_card("c1", "t1", symbol="LTR.AX")

    db.update_card("c1", symbol="")

    assert db.list_cards("t1")[0]["symbol"] is None


def test_cards_are_scoped_to_their_own_tab(db):
    db.create_tab("t1", "One")
    db.create_tab("t2", "Two")
    db.create_card("c1", "t1")
    db.create_card("c2", "t2")

    assert [c["id"] for c in db.list_cards("t1")] == ["c1"]
    assert [c["id"] for c in db.list_cards("t2")] == ["c2"]


def test_card_positions_are_per_tab(db):
    db.create_tab("t1", "One")
    db.create_tab("t2", "Two")
    db.create_card("a1", "t1")
    db.create_card("b1", "t2")  # first card of its own tab, so position 0

    assert db.list_cards("t1")[0]["position"] == 0
    assert db.list_cards("t2")[0]["position"] == 0


def test_deleting_a_card_leaves_its_neighbours_alone(db):
    db.create_tab("t1", "One")
    for i in range(3):
        db.create_card(f"c{i}", "t1")

    db.delete_card("c1")

    assert [c["id"] for c in db.list_cards("t1")] == ["c0", "c2"]


def test_deleting_a_tab_takes_its_cards_and_spares_the_others(db):
    """No FOREIGN KEY is declared -- SQLite ignores them unless every
    connection opts in -- so `delete_tab` owns this rule explicitly.
    """
    db.create_tab("t1", "One")
    db.create_tab("t2", "Two")
    db.create_card("c1", "t1")
    db.create_card("c2", "t2")

    db.delete_tab("t1")

    assert [t["id"] for t in db.list_tabs()] == ["t2"]
    assert db.list_cards("t1") == []
    assert [c["id"] for c in db.list_cards("t2")] == ["c2"]


def test_reorder_cards(db):
    db.create_tab("t1", "One")
    for i in range(3):
        db.create_card(f"c{i}", "t1")

    db.reorder_cards(["c2", "c0", "c1"])

    assert [c["id"] for c in db.list_cards("t1")] == ["c2", "c0", "c1"]


def test_update_card_fields(db):
    db.create_tab("t1", "One")
    db.create_card("c1", "t1")

    db.update_card("c1", ktype="1h", lookback_days=20, indicators=["macd", "rsi"], height=700)

    card = db.list_cards("t1")[0]
    assert card["ktype"] == "1h"
    assert card["lookback_days"] == 20
    assert card["indicators"] == ["macd", "rsi"]
    assert card["height"] == 700


def test_unknown_card_field_is_rejected(db):
    db.create_tab("t1", "One")
    db.create_card("c1", "t1")
    with pytest.raises(ValueError):
        db.update_card("c1", colour="blue")


def test_updating_or_deleting_a_missing_card_raises(db):
    with pytest.raises(KeyError):
        db.update_card("nope", ktype="1h")
    with pytest.raises(KeyError):
        db.delete_card("nope")

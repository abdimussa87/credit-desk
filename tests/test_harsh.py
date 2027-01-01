from desk import control


def test_third_harsh_step_refused():
    book = {"borrowers": {"B01": {"limit": 100.0, "drawn": 50.0}, "B02": {"limit": 100.0, "drawn": 50.0}}}
    lim = control.Limits(funds=1000.0, cap=500.0, groups_known=True)
    plan, log = control.check(book, {"security": ["B01", "B02"]}, 7, lim, harsh_recent=1)
    assert [s["borrower"] for s in plan["security"]] == ["B01"]
    assert any(e["rule"] == "harsh_steps" and e["borrower"] == "B02" for e in log)
    plan, _ = control.check(book, {"security": ["B01"]}, 7, lim, harsh_recent=0)
    assert len(plan["security"]) == 1


def test_steady_kinds_keep_their_room_and_others_are_cut_to_need():
    from desk import kinds
    book = {"borrowers": {
        "B01": {"limit": 8000.0, "drawn": 6000.0, "suppliers_waiting": 0, "status": "trading"},
        "B02": {"limit": 8000.0, "drawn": 6000.0, "suppliers_waiting": 0, "status": "trading"}}}
    ks = {"B01": {"kind": "hub", "failing": False, "why": "x"}, "B02": {"kind": "coffee_advance", "failing": False, "why": "y"}}
    p = kinds.plan(book, ks, 8, 57000.0, 20000.0, {"B01": "B01", "B02": "B02"}, {"B01": [6000.0, 6000.0], "B02": [6000.0, 6000.0]},
                   {}, 0, set(), 0)
    assert "B01" not in p["limits"]          # hub: need is within 250 of drawn, so no cut
    assert p["limits"]["B02"]["limit"] < 8000  # coffee after the lot weeks: cut to need

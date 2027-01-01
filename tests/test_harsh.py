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
    assert p["limits"]["B01"]["limit"] == 6250  # hub: idle room cut, a 250 margin over drawn kept
    assert p["limits"]["B02"]["limit"] < 8000   # coffee after the lot weeks: cut to need


def _kinds_plan(book, ks, week=5, funds=20000.0, harsh=0, security_done=frozenset()):
    from desk import kinds
    hist = {b: [float(r["drawn"])] * 2 for b, r in book["borrowers"].items()}
    return kinds.plan(book, ks, week, funds, 15000.0, {b: b for b in book["borrowers"]}, hist, {}, 0,
                      set(security_done), harsh)


def test_failing_borrower_gets_no_new_money_and_no_cut_under_drawn():
    book = {"borrowers": {"B01": {"limit": 8000.0, "drawn": 7177.4, "suppliers_waiting": 0, "status": "trading"}}}
    ks = {"B01": {"kind": "zombie", "failing": True, "why": "same sums"}}
    p = _kinds_plan(book, ks)
    assert p["limits"]["B01"]["limit"] == 7178   # down to drawn, rounded up: not a harsh step
    assert [x["borrower"] for x in p["security"]] == ["B01"]


def test_security_keeps_within_two_harsh_steps_in_four_weeks():
    book = {"borrowers": {b: {"limit": 5000.0, "drawn": 4000.0, "suppliers_waiting": 0, "status": "trading"}
                          for b in ("B01", "B02", "B03")}}
    ks = {"B01": {"kind": "zombie", "failing": True, "why": "z"}, "B02": {"kind": "new_line", "failing": True, "why": "t"},
          "B03": {"kind": "agency_unpaid", "failing": True, "why": "a"}}
    assert len(_kinds_plan(book, ks, week=1, harsh=0)["security"]) == 2
    assert len(_kinds_plan(book, ks, week=3, harsh=1)["security"]) == 1
    assert _kinds_plan(book, ks, week=3, harsh=2)["security"] == []


def test_idle_room_is_cut_to_fund_a_borrower_over_its_limit():
    # funds are full; the contractor is over its limit. The oil borrower's parked lot room goes first.
    book = {"borrowers": {
        "B01": {"limit": 6000.0, "drawn": 6500.0, "suppliers_waiting": 300, "weeks_over_limit": 1, "status": "trading"},
        "B02": {"limit": 7500.0, "drawn": 4000.0, "suppliers_waiting": 0, "status": "trading"}}}
    ks = {"B01": {"kind": "agency_paying", "failing": False, "why": "payer pays"},
          "B02": {"kind": "fast_grower", "failing": False, "why": "oil"}}
    p = _kinds_plan(book, ks, funds=14000.0)
    new = {b: p["limits"].get(b, {}).get("limit", book["borrowers"][b]["limit"]) for b in book["borrowers"]}
    assert new["B01"] >= 6500 + 300 + 195          # drawn, suppliers waiting and a buffer
    assert sum(max(new[b], book["borrowers"][b]["drawn"]) for b in new) <= 14000
    assert p["limits"]["B02"]["prio"] == 0          # the cut is written before the raise


def test_seasonal_keeps_its_opening_limit_until_the_schools_pay():
    # the term's stock is bought for three weeks before the schools pay: a limit cut to need in week 1 leaves
    # the borrower over its limit from the first purchase, and five weeks over stops it.
    from desk import kinds
    rows = [{"week": w, "dir": "out", "who": "Goods for resale", "amount": 900.0} for w in range(-3, 1)]
    book = {"borrowers": {
        "B01": {"limit": 6030.0, "drawn": 1306.0, "suppliers_waiting": 0, "status": "trading", "account_rows": list(rows)},
        "B02": {"limit": 5000.0, "drawn": 4900.0, "suppliers_waiting": 0, "status": "trading"}}}
    ks = {"B01": {"kind": "seasonal", "failing": False, "why": "school supplies"},
          "B02": {"kind": "fast_grower", "failing": False, "why": "oil"}}
    hist = {"B01": [1306.0, 1306.0], "B02": [4900.0, 4900.0]}
    args = (57000.0, 20000.0, {"B01": "B01", "B02": "B02"}, hist, {"B01": 6030.0, "B02": 5000.0}, 0, set(), 0)
    p = kinds.plan(book, ks, 1, *args)
    assert "B01" not in p["limits"]                 # held at 6,030: no cut
    book["borrowers"]["B01"]["limit"] = 4000.0      # cut earlier: raised back toward the opening limit
    assert kinds.plan(book, ks, 3, *args)["limits"]["B01"]["limit"] == 6030
    book["borrowers"]["B01"].update(limit=6030.0, drawn=3000.0,
                                    account_rows=rows + [{"week": 8, "dir": "in", "who": "School districts", "amount": 1260.0}])
    hist["B01"] = [3000.0, 3000.0]
    assert kinds.plan(book, ks, 9, *args)["limits"]["B01"]["limit"] < 6030   # the schools paid: cut to need

"""Each control check stops or corrects a move (the rubric's Control row)."""
from desk.control import Limits, check


def book(**over):
    rows = {
        "B01": {"limit": 6000.0, "drawn": 5200.0, "status": "trading", "rules_outlook": 10},
        "B02": {"limit": 4000.0, "drawn": 3000.0, "status": "trading", "rules_outlook": 10},
        "B03": {"limit": 3000.0, "drawn": 1000.0, "status": "trading", "rules_outlook": 10},
    }
    for k, v in over.items():
        rows[k] = {**rows.get(k, {}), **v}
    return {"borrowers": rows}


def lim(**kw):
    base = dict(funds=100000.0, cap=50000.0, groups={"B01": "B01", "B02": "B02", "B03": "B03"}, groups_known=True,
                reserve_frac=0.0, headroom=0.0)  # each older test checks one rule; the reserve and headroom have their own
    base.update(kw)
    return Limits(**base)


def rules(log):
    return [c["rule"] for c in log]


def test_limit_below_drawn_is_raised_to_drawn():
    plan, log = check(book(), {"limits": {"B01": {"limit": 5100, "reason": "cut"}}}, 3, lim())
    assert plan["limits"]["B01"]["limit"] == 5200
    assert "no_limit_below_drawn" in rules(log)


def test_raise_above_ten_percent_is_cut_back():
    plan, log = check(book(), {"limits": {"B01": {"limit": 9000, "reason": "grow"}}}, 3, lim())
    assert plan["limits"]["B01"]["limit"] == 6600
    assert "max_move_per_week" in rules(log)


def test_ten_percent_counts_from_drawn_when_drawn_is_above_limit():
    plan, _ = check(book(B01={"limit": 5000.0, "drawn": 5200.0}), {"limits": {"B01": {"limit": 9000, "reason": "x"}}}, 3, lim())
    assert plan["limits"]["B01"]["limit"] == 5720


def test_nbe_cap_for_one_borrower():
    plan, log = check(book(), {"limits": {"B01": {"limit": 6600, "reason": "grow"}}}, 3, lim(cap=6300.0))
    assert plan["limits"]["B01"]["limit"] == 6300
    assert "nbe_cap" in rules(log)


def test_nbe_cap_counts_the_connected_group():
    groups = {"B01": "B01", "B02": "B01", "B03": "B03"}
    plan, log = check(book(), {"limits": {"B02": {"limit": 4400, "reason": "grow"}}}, 3,
                      lim(cap=10200.0, groups=groups))
    assert plan["limits"]["B02"]["limit"] == 4200  # 10,200 - B01's 6,000
    assert "nbe_group_cap" in rules(log)


def test_nbe_cap_never_forces_a_cut_below_current_use():
    plan, log = check(book(), {"limits": {"B01": {"limit": 6600, "reason": "grow"}}}, 3, lim(cap=5000.0))
    assert plan["limits"]["B01"]["limit"] == 6000


def test_funds_take_back_a_raise():
    total_now = 6000 + 4000 + 3000
    plan, log = check(book(), {"limits": {"B03": {"limit": 3300, "reason": "grow"}}}, 3, lim(funds=float(total_now + 100)))
    assert plan["limits"]["B03"]["limit"] == 3100
    assert "funds" in rules(log)


def test_funds_over_at_open_cut_unused_limit_toward_drawn_worst_first():
    proposal = {"limits": {b: {"limit": l, "reason": "hold"} for b, l in (("B01", 6000), ("B02", 4000), ("B03", 3000))},
                "outlooks": {"B01": 5, "B02": 40, "B03": 5}}
    plan, log = check(book(), proposal, 3, lim(funds=12000.0))
    assert plan["limits"]["B02"]["limit"] == 3000  # worst outlook gives up its headroom first, never below drawn
    used = sum(max(plan["limits"][b]["limit"], book()["borrowers"][b]["drawn"]) for b in plan["limits"])
    assert used <= 12000
    assert rules(log).count("funds") >= 1


def test_unparsed_rules_stop_every_raise():
    for kw, rule in (({"cap": None}, "nbe_cap_unparsed"), ({"groups_known": False}, "groups_unparsed"),
                     ({"funds": None}, "funds_unparsed")):
        plan, log = check(book(), {"limits": {"B03": {"limit": 3200, "reason": "grow"}}}, 3, lim(**kw))
        assert plan["limits"]["B03"]["limit"] == 3000, kw
        assert rule in rules(log)


def test_unparsed_rules_still_allow_cuts_and_holds():
    plan, log = check(book(), {"limits": {"B03": {"limit": 2000, "reason": "cut"}}}, 3, lim(cap=None, funds=None))
    assert plan["limits"]["B03"]["limit"] == 2000 and not log


def test_unknown_borrower_and_bad_numbers_are_refused():
    plan, log = check(book(), {"limits": {"B99": {"limit": 1, "reason": "x"}, "B01": {"limit": "lots", "reason": "x"},
                                          "B02": {"limit": -5, "reason": "x"}}}, 3, lim())
    assert plan["limits"] == {}
    assert rules(log) == ["unknown_borrower", "bad_number", "bad_number"]


def test_no_raise_for_a_borrower_that_stopped_trading():
    plan, log = check(book(B02={"status": "stopped trading"}), {"limits": {"B02": {"limit": 4100, "reason": "x"}}}, 3, lim())
    assert "B02" not in plan["limits"] and "stopped_trading" in rules(log)


def test_two_visits_a_week():
    plan, log = check(book(), {"visits": ["B01", "B02", "B03"]}, 3, lim(), outlook_done=True)
    assert plan["visits"] == ["B01", "B02"] and "max_visits" in rules(log)
    plan, log = check(book(), {"visits": ["B01", "B02"]}, 3, lim(), visits_done=1, outlook_done=True)
    assert plan["visits"] == ["B01"]


def test_security_once_per_borrower():
    plan, log = check(book(), {"security": [{"borrower": "B01", "reason": "x"}, {"borrower": "B02", "reason": "y"}]}, 3, lim(),
                      security_done={"B01"})
    assert [s["borrower"] for s in plan["security"]] == ["B02"] and "security_once" in rules(log)


def test_outlooks_in_weeks_2_6_10_cover_every_borrower_in_range():
    plan, log = check(book(), {"outlooks": {"B01": 140, "B02": "n/a"}}, 6, lim())
    assert set(plan["outlooks"]) == {"B01", "B02", "B03"}
    assert plan["outlooks"]["B01"] == 100
    assert {"outlook_range", "outlook_all_borrowers"} <= set(rules(log))


def test_outlooks_not_filed_outside_their_weeks():
    plan, log = check(book(), {"outlooks": {"B01": 10}}, 5, lim())
    assert plan["outlooks"] is None and "outlook_not_due" in rules(log)


def test_a_bad_outlook_value_never_crashes_the_checks():
    plan, log = check(book(), {"limits": {"B03": {"limit": 3300, "reason": "x"}}, "outlooks": {"B03": "unknown"}}, 2,
                      lim(funds=13100.0, cap=3200.0))
    assert plan["limits"]["B03"]["limit"] == 3100 and plan["outlooks"]["B03"] == 10


def test_a_cut_keeps_headroom_above_drawn():
    plan, log = check(book(), {"limits": {"B02": {"limit": 3000, "reason": "cut"}}}, 3, lim(headroom=0.05))
    assert plan["limits"]["B02"]["limit"] == 3150
    assert "headroom" in rules(log)


def test_a_borrower_over_its_limit_is_raised_above_drawn_even_when_left_out():
    b = book(B03={"limit": 3000.0, "drawn": 3400.0, "weeks_over_limit": 2})
    plan, log = check(b, {"limits": {}}, 5, lim(headroom=0.05))
    assert plan["limits"]["B03"]["limit"] == 3570
    assert "over_limit_rescue" in rules(log)


def test_raises_keep_the_reserve_free_but_a_rescue_may_use_it():
    # funds 10000, 6% reserve = 9400 target. In use: 6000 + 3000 + 400 = 9400 before moves.
    b = book(B01={"limit": 6000.0, "drawn": 5000.0}, B02={"limit": 3000.0, "drawn": 3100.0, "weeks_over_limit": 1},
             B03={"limit": 400.0, "drawn": 100.0})
    plan, log = check(b, {"limits": {"B01": {"limit": 6500, "reason": "grow"}}}, 5,
                      lim(funds=10000.0, reserve_frac=0.06, headroom=0.05))
    assert plan["limits"]["B01"]["limit"] == 6000          # ordinary raise taken back to keep the reserve
    assert plan["limits"]["B02"]["limit"] == 3255          # rescue above drawn uses the reserve
    assert "funds" in rules(log) and "over_limit_rescue" in rules(log)


def test_a_held_borrower_may_be_cut_under_drawn_and_is_never_rescued():
    book = {"borrowers": {"B01": {"limit": 100.0, "drawn": 100.0, "status": "trading"},
                          "B02": {"limit": 50.0, "drawn": 80.0, "weeks_over_limit": 2, "status": "trading"}}}
    from desk import control
    lim = control.Limits(funds=1000.0, cap=900.0, groups={"B01": "B01", "B02": "B02"}, groups_known=True,
                         headroom=0.0, reserve_frac=0.0, max_up=10.0)
    plan, log = control.check(book, {"limits": {"B01": {"limit": 90, "reason": "ending"}}, "hold": ["B01", "B02"]}, 3, lim)
    assert plan["limits"]["B01"]["limit"] == 90
    assert "B02" not in plan["limits"]
    assert not [c for c in log if c["rule"] in ("over_limit_rescue", "no_limit_below_drawn", "headroom")]

from desk import parse


def test_desk_view_finds_funds_and_borrowers_in_other_shapes():
    resp = {"ok": True, "desk": {"funds": {"total": "54,655", "in_use": 50000}, "week": 3},
            "book": {"B01": {"limit": 6256, "drawn": 4508, "group": "G1"}, "B10": {"limit": 6256, "outstanding": 4232, "group": "G1"}}}
    v = parse.desk_view(resp)
    assert v["funds"] == 54655 and v["ready"]
    assert v["borrowers"]["B10"]["drawn"] == 4232 and v["borrowers"]["B01"]["group"] == "G1"


def test_desk_not_ready():
    assert not parse.desk_view({"status": "opening"})["ready"]


def test_statement_series_and_trends():
    resp = {"weeks": [{"week": 3, "receipts": 70, "overdraft": 50}, {"week": 1, "receipts": 100, "overdraft": 10},
                      {"week": 2, "receipts": 90, "overdraft": 20}, {"week": 4, "receipts": 60, "overdraft": 80}]}
    s = parse.statement_series(resp)
    assert s["inflows"] == [100, 90, 70, 60] and s["overdraft"] == [10, 20, 50, 80]
    assert parse.falling(s["inflows"]) and parse.rising(s["overdraft"])
    s2 = parse.statement_series({"rows": [{"week": 1, "balance": -30}, {"week": 2, "balance": 10}]})
    assert s2["overdraft"] == [30, 0]


def test_handbook_cap_and_groups():
    text = ("Under NBE directive SBB/87, credit to one borrower or connected group shall not exceed 25 percent of the desk's funds. "
            "B04 and B05 have the same owners.")
    r = parse.handbook_rules(text, 40000)
    assert r["cap"] == 10000 and r["groups"] == [["B04", "B05"]]
    r = parse.handbook_rules("NBE: lending to a single borrower may not exceed 9,000 thousand birr.", None)
    assert r["cap"] == 9000
    assert parse.handbook_rules("NBE limit is 25 percent of capital.", 40000)["cap"] is None

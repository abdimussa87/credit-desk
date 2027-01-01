from desk import account


def test_ranges_chunk_history_then_each_week_alone():
    r = account.ranges(3, set())
    assert r[:3] == [(-23, -16), (-15, -8), (-7, 0)]
    assert r[3:] == [(1, 1), (2, 2), (3, 3)]
    assert all(z - a < 8 for a, z in r)
    # weeks already read are not read again; the current week always is
    have = set(range(-23, 3))
    assert account.ranges(3, have) == [(3, 3)]


def test_rows_of_text_lines_and_objects():
    txt = {"text": "-2|in|Addis Builders|1,200\n-2|out|Cash withdrawal|300\nnoise line\n1|out|Van hire PLC|55.5"}
    rows = account.rows_of(txt)
    assert [(r["week"], r["dir"], r["who"], r["amount"]) for r in rows] == [
        (-2, "in", "Addis Builders", 1200.0), (-2, "out", "Cash withdrawal", 300.0), (1, "out", "Van hire PLC", 55.5)]
    objs = {"rows": [{"week": 2, "direction": "in", "counterparty": "X", "amount": 10}]}
    assert account.rows_of(objs)[0]["dir"] == "in"


def test_summary_flags_new_payees_and_mirrored_sums():
    rows = [{"week": w, "dir": "in", "who": "Mill", "amount": 100.0} for w in range(-4, 3)]
    rows += [{"week": 2, "dir": "out", "who": "Truck rental", "amount": 40.0},
             {"week": 1, "dir": "in", "who": "Sister Co", "amount": 500.0},
             {"week": 1, "dir": "out", "who": "Sister Co", "amount": 495.0}]
    s = account.summary(rows, 3)
    assert "out Truck rental" in s["new_this_quarter"]
    assert s["same_sum_in_and_out"] == ["Sister Co"]
    assert s["avg_week_before_quarter"]["in"] == 100


def test_fake_desk_statement_needs_week_range():
    from desk.fakedesk import FakeDesk
    f = FakeDesk()
    f.opened = True
    assert "error" in f._credit_read_statement({"borrower": "B01"})
    assert "error" in f._credit_read_statement({"borrower": "B01", "from_week": -3, "to_week": 1})
    ok = f._credit_read_statement({"borrower": "B01", "from_week": -3, "to_week": 0})
    assert len(account.rows_of(ok)) == 8

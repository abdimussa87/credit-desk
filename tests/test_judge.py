from desk import judge


def test_parse_json_with_fences_and_prose():
    assert judge.parse_json('Here:\n```json\n{"limits": {}}\n```') == {"limits": {}}
    assert judge.parse_json("no json") is None


def test_bad_model_output_falls_back_to_rules(monkeypatch):
    monkeypatch.delenv("NO_LLM", raising=False)
    rules = {"source": "rules", "limits": {"B01": {"limit": 1, "reason": "r"}}, "outlooks": {"B01": 5}}
    book = {"borrowers": {"B01": {"limit": 1, "drawn": 1}}}
    for text, err in (("not json", ""), ('{"limits": {"B01": {"limit": "x"}}}', ""), ("", "timed out after 60 s")):
        monkeypatch.setattr(judge, "run_claude", lambda *a, t=text, e=err, **k: {"text": t, "error": e, "seconds": 0})
        prop, trace = judge.propose(book, 2, {}, rules, "", {}, True, 60)
        assert prop is rules and trace["fallback"]


def test_model_proposal_kept_and_gaps_filled(monkeypatch):
    monkeypatch.delenv("NO_LLM", raising=False)
    rules = {"source": "rules", "limits": {"B01": {"limit": 1, "reason": "r"}, "B02": {"limit": 2, "reason": "r"}},
             "outlooks": {"B01": 5, "B02": 6}}
    text = '{"limits": {"B01": {"limit": 9, "reason": "m"}}, "security": [], "visit_next": ["B02"], "outlooks": {"B01": 50}}'
    monkeypatch.setattr(judge, "run_claude", lambda *a, **k: {"text": text, "error": "", "seconds": 1})
    prop, trace = judge.propose({"borrowers": {}}, 2, {}, rules, "", {}, True, 60)
    assert prop["limits"]["B01"]["limit"] == 9 and prop["limits"]["B02"]["limit"] == 2
    assert prop["outlooks"] == {"B01": 50, "B02": 6} and prop["visit_next"] == ["B02"]


def test_no_llm_never_calls_the_model(monkeypatch):
    monkeypatch.setenv("NO_LLM", "1")
    monkeypatch.setattr(judge, "run_claude", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    prop, trace = judge.propose({"borrowers": {}}, 2, {}, {"limits": {}}, "", {}, True, 60)
    assert trace["fallback"] == "NO_LLM=1"


def test_outlook_that_is_not_a_number_falls_back(monkeypatch):
    monkeypatch.delenv("NO_LLM", raising=False)
    rules = {"source": "rules", "limits": {}, "outlooks": {"B01": 5}}
    text = '{"limits": {}, "security": [], "visit_next": [], "outlooks": {"B01": "unknown"}}'
    monkeypatch.setattr(judge, "run_claude", lambda *a, **k: {"text": text, "error": "", "seconds": 1})
    prop, trace = judge.propose({"borrowers": {}}, 2, {}, rules, "", {}, True, 60)
    assert prop is rules and "outlooks.B01" in trace["fallback"]


def test_parse_json_ignores_a_stray_closing_brace():
    from desk import judge
    assert judge.parse_json('{"limits": {"B01": {"limit": 5}}}}') == {"limits": {"B01": {"limit": 5}}}
    assert judge.parse_json('here: {"a": 1}\nthanks {x}') == {"a": 1}

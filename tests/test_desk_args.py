from desk.desk import build_args


def s(props, req):
    return {"type": "object", "properties": props, "required": req}


def test_synonyms_types_and_enums():
    schema = s({"borrower_id": {"type": "string"}, "new_limit": {"type": "integer"}, "rationale": {"type": "string"}}, ["borrower_id", "new_limit"])
    args, problems = build_args(schema, {"borrower": "B04", "limit": 5400.4, "reason": "ok"})
    assert args == {"borrower_id": "B04", "new_limit": 5400, "rationale": "ok"} and not problems
    args, _ = build_args(s({"page": {"type": "string", "enum": ["Handbook", "closed_files", "market"]}}, ["page"]), {"page": "closed-files"})
    assert args == {"page": "closed_files"}


def test_probability_scale_and_idempotency_key_only_when_listed():
    schema = s({"borrower": {"type": "string"}, "probability": {"type": "number", "maximum": 1}}, ["borrower", "probability"])
    args, _ = build_args(schema, {"borrower": "B01", "percent": 25, "idempotency_key": "k"})
    assert args == {"borrower": "B01", "probability": 0.25}
    args, _ = build_args(s({"borrower": {"type": "string"}, "idempotency_key": {"type": "string"}}, []), {"borrower": "B01", "idempotency_key": "k"})
    assert args["idempotency_key"] == "k"


def test_missing_required_is_reported():
    args, problems = build_args(s({"borrower": {"type": "string"}, "collateral_type": {"type": "string"}}, ["borrower", "collateral_type"]),
                                {"borrower": "B01"})
    assert any("collateral_type" in p for p in problems)

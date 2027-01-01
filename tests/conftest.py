import os

os.environ["NO_LLM"] = "1"

import pytest


@pytest.fixture(autouse=True)
def _frontdoor_tests_use_the_rules_path(request, monkeypatch):
    """The front-door and relay tests check delivery, restarts and outages, and count one limit write per
    borrower a week: the rules path writes every borrower. The kinds policy has its own tests."""
    if request.node.module.__name__.split(".")[-1] in ("test_frontdoor", "test_relay"):
        from desk import week
        monkeypatch.setattr(week, "POLICY", "llm")

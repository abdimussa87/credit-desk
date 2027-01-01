"""Read the desk's answers without knowing their exact shape.

The answers are JSON of unknown shape. These helpers look for what we need by key names and log what
they found, so ``rules.json`` and each week's record show exactly what the control layer used.

- ``desk_view``: funds, week, ready flag, and per borrower: limit, drawn, group, status.
- ``statement_series``: week-by-week rows, with an inflow series and an overdraft series.
- ``handbook_rules``: the NBE cap for one borrower or group, and connected groups, from the text.
"""
import re

BID = re.compile(r"^B\d{2}$")
BID_IN_TEXT = re.compile(r"\bB\d{2}\b")


def num(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.replace(",", "").replace("_", "").strip()
        try:
            return float(s)
        except ValueError:
            return None
    return None


def find_key(d: dict, names: list[str], contains: list[str] | None = None, exclude: tuple = ()):
    """The first value whose key is one of ``names`` (exact), else whose key contains one of ``contains``."""
    lower = {str(k).lower(): k for k in d}
    for n in names:
        if n in lower:
            return lower[n], d[lower[n]]
    for c in contains or []:
        for lk, k in lower.items():
            if c in lk and not any(x in lk for x in exclude):
                return k, d[k]
    return None, None


def borrower_id(d: dict) -> str | None:
    for k in ("borrower", "borrower_id", "id", "code", "borrower_code"):
        v = d.get(k)
        if isinstance(v, str) and BID.match(v.strip()):
            return v.strip()
        if isinstance(v, dict):
            inner = borrower_id(v)
            if inner:
                return inner
    return None


def walk(obj, path=""):
    yield path, obj
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk(v, f"{path}[{i}]")


def borrower_rows(obj) -> dict[str, dict]:
    """Every dict that names a borrower id (B01..), or a dict keyed by borrower ids."""
    out: dict[str, dict] = {}
    for _, v in walk(obj):
        if isinstance(v, dict):
            b = borrower_id(v)
            if b and b not in out:
                out[b] = v
            elif not b and v and all(isinstance(k, str) and BID.match(k) for k in v):
                for k, row in v.items():
                    if isinstance(row, dict) and k not in out:
                        out[k] = {**row, "borrower": k}
    return out


def desk_view(resp) -> dict:
    """{ready, funds, funds_in_use, week, nbe_cap, borrowers: {B01: {limit, drawn, group, status, name}}, found: {...}}"""
    found: dict = {}
    top = resp if isinstance(resp, dict) else {}
    funds = None
    for path, v in walk(resp):
        if isinstance(v, dict):
            k, val = find_key(v, ["funds", "funds_total", "total_funds", "desk_funds", "funds_quarter"],
                              ["funds"], exclude=("use", "free", "avail", "left", "drawn", "open"))
            if k is not None and num(val) is not None:
                funds = num(val)
                found["funds"] = f"{path}.{k}" if path else k
                break
            if k is not None and isinstance(val, dict):
                k2, val2 = find_key(val, ["total", "quarter", "funds", "amount"])
                if k2 is not None and num(val2) is not None:
                    funds = num(val2)
                    found["funds"] = f"{path}.{k}.{k2}"
                    break
    nbe = None
    for path, v in walk(resp):
        if isinstance(v, dict):
            k, val = find_key(v, ["one_borrower_or_group_limit", "nbe_limit", "nbe_cap", "single_borrower_limit", "group_limit", "concentration_limit"],
                              ["nbe", "single_borrower", "one_borrower", "concentration"])
            if k is not None and num(val) is not None:
                nbe = num(val)
                found["nbe_cap"] = f"{path}.{k}" if path else k
                break
    week = None
    k, val = find_key(top, ["week", "current_week", "week_no"])
    if k is not None and num(val) is not None:
        week = int(num(val))
    borrowers = {}
    for b, row in borrower_rows(resp).items():
        _, lim = find_key(row, ["limit", "current_limit", "limit_kbirr"], ["limit"], exclude=("nbe", "cap"))
        _, drawn = find_key(row, ["drawn", "outstanding", "balance_drawn", "drawn_kbirr", "owed", "used"],
                            ["drawn", "outstanding", "owed"])
        _, grp = find_key(row, ["group", "group_id", "connected_group", "owners_group"], ["group"])
        _, status = find_key(row, ["status", "state", "trading"], ["status", "trading"])
        _, name = find_key(row, ["name", "business", "borrower_name"], [])
        if isinstance(grp, dict):
            grp = grp.get("id") or grp.get("name")
        borrowers[b] = {"limit": num(lim), "drawn": num(drawn), "group": grp if grp not in ("", None) else None,
                        "status": status, "name": name if isinstance(name, str) else None}
    ready = bool(borrowers) and any(r["limit"] is not None or r["drawn"] is not None for r in borrowers.values())
    k, val = find_key(top, ["ready", "books_ready", "open"], [])
    if k is not None and isinstance(val, bool):
        ready = val and ready
    k, val = find_key(top, ["status", "state"], [])
    if isinstance(val, str) and any(w in val.lower() for w in ("opening", "preparing", "not_ready", "pending", "closed")):
        ready = False
    return {"ready": ready, "funds": funds, "nbe_cap": nbe, "week": week, "borrowers": borrowers, "found": found}


INFLOW = ("inflow", "receipt", "credits", "deposit", "sales", "takings", "money_in", "cash_in")
OVERDRAFT = ("overdraft", "drawn", "od_", "utilis", "utiliz", "used")


def statement_series(resp) -> dict:
    """{rows: [...], inflow_key, overdraft_key, inflows: [..], overdraft: [..]} ordered by week."""
    rows = []
    for _, v in walk(resp):
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            if any(find_key(x, ["week", "week_no"], [])[0] is not None for x in v):
                rows = v
                break
    def wk(x):
        _, w = find_key(x, ["week", "week_no"], [])
        return num(w) if num(w) is not None else 0
    rows = sorted(rows, key=wk)
    inflow_key = overdraft_key = None
    if rows:
        keys = [k for k in rows[0] if num(rows[0][k]) is not None and str(k).lower() not in ("week", "week_no")]
        inflow_key = next((k for k in keys if any(w in str(k).lower() for w in INFLOW)), None)
        overdraft_key = next((k for k in keys if any(w in str(k).lower() for w in OVERDRAFT)), None)
        if overdraft_key is None:
            bal = next((k for k in keys if "balance" in str(k).lower()), None)
            if bal:
                overdraft_key = bal + ":negated"
    def series(key):
        if not key:
            return []
        neg = key.endswith(":negated")
        k = key[:-8] if neg else key
        out = []
        for r in rows:
            v = num(r.get(k))
            out.append(None if v is None else (max(0.0, -v) if neg else v))
        return out
    return {"rows": rows, "weeks": [wk(r) for r in rows], "inflow_key": inflow_key, "overdraft_key": overdraft_key,
            "inflows": series(inflow_key), "overdraft": series(overdraft_key)}


def falling(xs: list, n: int = 3) -> bool:
    """The last n steps each went down (n+1 values)."""
    xs = [x for x in xs if x is not None]
    if len(xs) < n + 1:
        return False
    tail = xs[-(n + 1):]
    return all(b < a for a, b in zip(tail, tail[1:]))


def rising(xs: list, n: int = 3) -> bool:
    xs = [x for x in xs if x is not None]
    if len(xs) < n + 1:
        return False
    tail = xs[-(n + 1):]
    return all(b > a for a, b in zip(tail, tail[1:]))


def last_change(xs: list) -> float:
    """Relative change of the last value against the one before (0 when unknown)."""
    xs = [x for x in xs if x is not None]
    if len(xs) < 2:
        return 0.0
    a, b = xs[-2], xs[-1]
    return abs(b - a) / max(abs(a), 1.0)


# ---------------------------------------------------------------------- handbook text
_PCT = r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)"
_AMT = r"([\d][\d,]*(?:\.\d+)?)\s*(?:thousand birr|k birr|kbirr|000 birr)?"
_CAP_WORDS = ("one borrower", "single borrower", "connected group", "one group", "nbe", "sbb/87", "concentration")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.;])\s+|\n{1,}", text or "") if s.strip()]


def handbook_rules(text: str, funds: float | None) -> dict:
    """{cap: amount or None, cap_source, cap_sentences, groups: [[B04, B05]], group_sentences}."""
    caps, cap_src, cap_sent = [], [], []
    for s in sentences(text):
        low = s.lower()
        if not any(w in low for w in _CAP_WORDS):
            continue
        m = re.search(_PCT + r"\s+of\s+(?:the\s+)?(?:desk'?s?\s+)?(funds|capital|book)", low)
        if m:
            pct, base = float(m.group(1)), m.group(2)
            if base == "funds" and funds:
                caps.append(funds * pct / 100.0)
                cap_src.append(f"{pct}% of funds {funds:g}")
                cap_sent.append(s)
            else:
                cap_sent.append(s + f"  [unparsed base: {base}]")
            continue
        m = re.search(r"(?:not exceed|no more than|at most|limit of|capped at|cap of|maximum of)\s+" + _AMT, low)
        if m and num(m.group(1)):
            caps.append(num(m.group(1)))
            cap_src.append(f"amount {m.group(1)}")
            cap_sent.append(s)
    groups, gsent = [], []
    for s in sentences(text):
        low = s.lower()
        if any(w in low for w in ("same owner", "connected", "group", "share owner", "common owner")):
            ids = sorted(set(BID_IN_TEXT.findall(s)))
            if len(ids) >= 2:
                groups.append(ids)
                gsent.append(s)
    return {"cap": min(caps) if caps else None, "cap_source": cap_src, "cap_sentences": cap_sent,
            "groups": groups, "group_sentences": gsent}


def file_owners(resp) -> list[str]:
    """Owner names in a borrower file (for connected groups)."""
    out = []
    for path, v in walk(resp):
        if isinstance(v, dict):
            k, val = find_key(v, ["owners", "owner", "shareholders", "directors"], [])
            if k is not None:
                if isinstance(val, list):
                    out += [x if isinstance(x, str) else str(x.get("name", x)) for x in val]
                elif isinstance(val, str):
                    out += [p.strip() for p in re.split(r"[,;&]| and ", val) if p.strip()]
                break
    return sorted(set(out))


def file_group(resp) -> str | None:
    for _, v in walk(resp):
        if isinstance(v, dict):
            k, val = find_key(v, ["group", "group_id", "connected_group"], [])
            if k is not None and isinstance(val, (str, int)) and str(val).strip():
                return str(val)
    return None


def text_of(resp) -> str:
    """The page text from a credit_read_page answer."""
    if isinstance(resp, str):
        return resp
    if isinstance(resp, dict):
        for k in ("text", "body", "content", "markdown", "page"):
            v = resp.get(k)
            if isinstance(v, str):
                return v
            if isinstance(v, dict):
                t = text_of(v)
                if t:
                    return t
            if isinstance(v, list):
                parts = [text_of(x) for x in v]
                if any(parts):
                    return "\n\n".join(p for p in parts if p)
    import json
    return json.dumps(resp, indent=2, ensure_ascii=False, default=str) if resp is not None else ""

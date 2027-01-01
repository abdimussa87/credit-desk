"""One Sim Hours run of the credit desk: setup, each week's work, and the end of the quarter.

Setup (after ``start_session``): ``tools/list`` (recorded verbatim), ``view``, ``credit_open_desk`` once
(outbox key ``open_desk``), then ``credit_read_desk`` until the books are ready, then the three pages and
every borrower's file. The handbook text, the desk and the files give the funds, the NBE cap and the
connected groups (``rules.json``).

A week (one ``tick``):

1. Read the desk, every file and every statement (4 at a time); record them under ``weeks/Wnn/``.
2. Officer visits: the borrowers the model asked for last week, else the two with the largest change in
   their statement; checked by the control layer (2 a week) and sent. What the officer saw is recorded.
3. Proposal: the rules proposal always; the model's when it answers in time with valid JSON.
4. Control: ``control.check``. The checked plan is stored before the first write, so a restarted
   process writes the same plan.
5. Writes: limit cuts, then holds, then raises; security; outlooks in weeks 2, 6 and 10.
6. Memory: one short note per borrower.

``CD-END``: read the desk and record which borrowers stopped trading (``end.json``).
"""
import dataclasses
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import account, control, judge, kinds, memory, parse, policy
from .desk import SYN, DeskClient, _coerce
from .record import Recorder

log = logging.getLogger("desk.week")

PAGES = ("handbook", "closed-files", "market")
OUTLOOK_WEEKS = (2, 6, 10)
POLICY = os.environ.get("DESK_POLICY") or "kinds"   # "kinds": the policy by kind of borrower; "llm": the model proposes limits


def week_budget_s(week: int) -> float:
    base = float(os.environ.get("DESK_WEEK_BUDGET_S") or 90)
    return base  # the tick is answered after the work, inside Sim Hours' 120 s deadline


class Groups:
    """Union-find over borrower ids."""

    def __init__(self, ids):
        self.p = {b: b for b in ids}

    def find(self, b):
        self.p.setdefault(b, b)
        while self.p[b] != b:
            self.p[b] = self.p[self.p[b]]
            b = self.p[b]
        return b

    def join(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)

    def mapping(self) -> dict:
        return {b: self.find(b) for b in self.p}

    def lists(self) -> list[list[str]]:
        out: dict[str, list] = {}
        for b in sorted(self.p):
            out.setdefault(self.find(b), []).append(b)
        return [v for v in out.values() if len(v) > 1]


class DeskRun:
    def __init__(self, fd, run_id: str):
        self.fd, self.store, self.run_id = fd, fd.store, run_id
        row = self.store.session(run_id)
        self.args = row["args"]
        self.rec = Recorder(fd.runs_dir, run_id)
        self.desk = DeskClient(self.store, run_id, self.args.get("world") or {}, self.rec,
                               transport=fd.world_transport, faults=fd.faults)
        if row["stopped"]:
            self.desk.stopped = True
        self.queue = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"desk-{run_id[:8]}")
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ setup
    @property
    def facts(self) -> dict:
        return self.store.session(self.run_id)["facts"]

    @property
    def ready(self) -> bool:
        return self.store.val("select setup_state from sessions where run_id=?", self.run_id) == "done"

    def setup(self, poll_s: float | None = None, max_wait_s: float = 300.0) -> bool:
        with self.lock:
            if self.ready:
                return True
            if self.desk.client is None:
                self.store.set_setup(self.run_id, "failed", {"error": "no usable world door"})
                return False
            poll_s = poll_s if poll_s is not None else self.fd.poll_s
            self.store.set_setup(self.run_id, "working")
            self.desk.discover()
            if "view" in self.desk.tools:
                st, r = self.desk.read("view")
                self.rec.put_json("view.json", r)
            st, r = self.desk.write("setup", "open_desk", "credit_open_desk", {})
            self.rec.append("decisions.jsonl", {"week": 0, "action": "open_desk", "status": st, "result": r})
            view, t0 = None, time.monotonic()
            while time.monotonic() - t0 < max_wait_s and not self.desk.is_stopped():
                st, r = self.desk.read("credit_read_desk")
                view = parse.desk_view(r) if st == "ok" else None
                if view and view["ready"]:
                    self.rec.put_json("desk_at_open.json", r)
                    break
                time.sleep(poll_s)
            if not view or not view["ready"]:
                self.store.set_setup(self.run_id, "failed", {"error": "books not ready"})
                return False
            pages = {}
            for page in PAGES:
                st, r = self.desk.read("credit_read_page", {"page": page})
                pages[page] = parse.text_of(r) if st == "ok" else ""
                self.rec.put_json(f"pages/{page}.json", r)
                self.rec.put_text(f"pages/{page}.txt", pages[page])
            files = self._read_each("credit_read_file", sorted(view["borrowers"]))
            facts = self._rules(view, pages.get("handbook", ""), files)
            facts["pages_read"] = {k: len(v) for k, v in pages.items()}
            self.store.set_setup(self.run_id, "done", facts)
            return True

    def _all_visits(self) -> dict:
        """Every visit text of the run so far, by borrower (files on disk survive a restart)."""
        out: dict[str, list] = {}
        for p in sorted(self.rec.dir.glob("weeks/W*/visits.json")):
            try:
                for b, t in json.loads(p.read_text()).items():
                    out.setdefault(b, []).append(str(t))
            except ValueError:
                pass
        return out

    def _kinds(self, book: dict, week: int, extra_visits: dict | None = None) -> dict:
        visits = self._all_visits()
        for b, t in (extra_visits or {}).items():
            visits.setdefault(b, []).append(str(t))
        names = {str(r.get("name")) for r in book["borrowers"].values()}
        return {b: kinds.guess(b, r, week, " ".join(visits.get(b, [])), names) for b, r in book["borrowers"].items()}

    def _first_kinds(self, week: int) -> dict:
        """The kinds as read in week 1, and new_line as judged in week 3: {"W01": {...}, "W03": {...}}."""
        out = {}
        for w in (1, 3):
            p = self.rec.dir / f"weeks/W{w:02d}/kinds.json"
            if w < week and p.exists():
                try:
                    out[f"W{w:02d}"] = json.loads(p.read_text()).get("kinds") or {}
                except ValueError:
                    pass
        return out

    def _kind_visits(self, book: dict, week: int, view: dict) -> list[str]:
        """Week 1 the coffee exporters (is the buyer's advance paid?), week 2 the contractors waiting on a
        payer, then the borrowers whose story is still open."""
        ks = self._kinds(book, week)
        live = [b for b, r in book["borrowers"].items() if not policy.stopped(r)]
        visited = set(self._all_visits())
        order = ("coffee_advance", "coffee_no_advance", "agency_paying", "agency_unpaid", "new_line", "hub")
        # first the borrowers whose kind a visit settles and that nobody has seen yet, in that order
        out = [b for kd in order for b in sorted(live) if ks[b]["kind"] == kd and b not in visited]
        if len(out) < 2:
            rest = sorted(live, key=lambda b: (-(book["borrowers"][b].get("suppliers_waiting") or 0), b))
            out += [b for b in rest if b not in out]
        return out[:2]

    def _kinds_proposal(self, book: dict, week: int, view: dict, lim, facts: dict, security_done: set, seen: dict):
        ks = kinds.settle(self._kinds(book, week, seen), self._first_kinds(week), week)
        hist: dict[str, list] = {}
        for w in range(1, week):
            p = self.rec.dir / f"weeks/W{w:02d}/desk.json"
            if p.exists():
                try:
                    v = parse.desk_view(json.loads(p.read_text()))
                    for b, r in v["borrowers"].items():
                        hist.setdefault(b, []).append(float(r.get("drawn") or 0.0))
                except ValueError:
                    pass
        opening = {}
        p = self.rec.dir / "desk_at_open.json"
        if p.exists():
            opening = {b: float(r.get("limit") or 0.0) for b, r in parse.desk_view(json.loads(p.read_text()))["borrowers"].items()}
        lots = 0
        for w in range(1, week):
            pl = self.store.plan(self.run_id, w) or {}
            lots += any("coffee_advance: raised" in str(i.get("reason")) for i in (pl.get("limits") or {}).values())
        harsh = self.harsh_recent(week)
        ended = set()
        for w in range(1, week):
            pl = self.store.plan(self.run_id, w) or {}
            ended |= {b for b, i in (pl.get("limits") or {}).items() if "ending" in str(i.get("reason"))}
        prop = kinds.plan(book, ks, week, lim.funds, lim.cap, lim.groups, hist, opening, lots, security_done, harsh, ended)
        prop["visit_next"] = []
        prop["notes"] = {b: f"{k['kind']}{' failing' if k.get('failing') else ''}: {k['why']}" for b, k in ks.items()}
        self.rec.put_json(f"{self.rec.week_dir(week)}/kinds.json", {"kinds": ks, "need": prop.get("need")})
        log.info("run %s W%02d kinds: %s", self.run_id, week,
                 {b: k["kind"] + ("!" if k.get("failing") else "") for b, k in sorted(ks.items())})
        return prop, {"policy": "kinds"}

    def _read_accounts(self, ids: list[str], week: int) -> dict:
        """Each borrower's account rows, read in the week ranges the desk accepts and kept across restarts."""
        acc = account.Accounts(self.rec)
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {b: ex.submit(acc.refresh, self.desk, b, week) for b in ids}
            out = {}
            for b, f in futs.items():
                try:
                    data, problems = f.result()
                except Exception as e:  # a failed read must not stop the week
                    data, problems = acc.load(b), [f"read failed: {e}"]
                out[b] = {**data, "problems": problems}
                if problems:
                    log.warning("run %s %s statement problems: %s", self.run_id, b, problems[:2])
            return out

    def _read_each(self, tool: str, ids: list[str]) -> dict:
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {b: ex.submit(self.desk.read, tool, {"borrower": b}) for b in ids}
            out = {}
            for b, f in futs.items():
                st, r = f.result()
                out[b] = r if st == "ok" else {"error": r, "status": st}
            return out

    def _rules(self, view: dict, handbook: str, files: dict) -> dict:
        """Funds, NBE cap and groups from the desk, the handbook and the files, with where each came from."""
        hb = parse.handbook_rules(handbook, view["funds"])
        caps = [c for c in (view.get("nbe_cap"), hb["cap"]) if c is not None]
        g = Groups(view["borrowers"])
        sources = []
        for ids in hb["groups"]:
            for x in ids[1:]:
                g.join(ids[0], x)
            sources.append(f"handbook: {ids}")
        by_group: dict[str, list] = {}
        for b, row in view["borrowers"].items():
            if row.get("group") is not None:
                by_group.setdefault(str(row["group"]), []).append(b)
        fowners: dict[str, list] = {}
        for b, f in files.items():
            fg = parse.file_group(f)
            if fg:
                by_group.setdefault("file:" + fg, []).append(b)
            for o in parse.file_owners(f):
                fowners.setdefault(o.lower(), []).append(b)
        for key, ids in list(by_group.items()) + [("owner:" + k, v) for k, v in fowners.items()]:
            if len(ids) > 1:
                for x in ids[1:]:
                    g.join(ids[0], x)
                sources.append(f"{key}: {sorted(ids)}")
        n = len(view["borrowers"]) or 1
        owners_cover = len({b for v in fowners.values() for b in v}) / n
        groups_known = bool(hb["group_sentences"] or any(k for k in by_group) or owners_cover >= 0.8)
        facts = {"funds": view["funds"], "cap": min(caps) if caps else None, "cap_sources": hb["cap_source"] +
                 ([f"desk {view['found'].get('nbe_cap')}={view['nbe_cap']:g}"] if view.get("nbe_cap") is not None else []),
                 "cap_sentences": hb["cap_sentences"], "groups": g.mapping(), "group_list": g.lists(),
                 "groups_known": groups_known, "group_sources": sources, "group_sentences": hb["group_sentences"],
                 "found": view["found"]}
        self.rec.put_json("rules.json", facts)
        log.info("run %s rules: funds %s, cap %s, groups %s (known %s)", self.run_id, facts["funds"], facts["cap"],
                 facts["group_list"], groups_known)
        return facts

    # ------------------------------------------------------------------ helpers
    def ensure_tools(self):
        """A restarted process has not seen tools/list yet: every argument is built from it."""
        if not self.desk.tools:
            self.desk.discover()

    def superseded(self, week: int) -> bool:
        rows = self.store.all("select week, event_id from events where run_id=?", self.run_id)
        return any((r["week"] is not None and r["week"] > week) or "END" in str(r["event_id"]).upper() for r in rows)

    def limits(self, facts: dict, view: dict) -> control.Limits:
        funds = view["funds"] if view["funds"] is not None else facts.get("funds")
        caps = [c for c in (facts.get("cap"), view.get("nbe_cap")) if c is not None]
        groups = dict(facts.get("groups") or {})
        for b in view["borrowers"]:
            groups.setdefault(b, b)
        return control.Limits(funds=funds, cap=min(caps) if caps else None, groups=groups,
                              groups_known=bool(facts.get("groups_known")))

    # ------------------------------------------------------------------ a week
    def work_week(self, ev: dict) -> str:
        week = int(ev["week"])
        eid = ev["event_id"]
        t0 = time.monotonic()
        deadline = t0 + week_budget_s(week)
        wd = self.rec.week_dir(week)
        if not self.ready and not self.setup(max_wait_s=min(120.0, week_budget_s(week) / 2)):
            raise RuntimeError("setup not done: the desk was not ready; the tick stays open")
        self.ensure_tools()
        facts = self.facts
        st, desk_resp = self.desk.read("credit_read_desk")
        if st == "stopped":
            return "stopped"
        view = parse.desk_view(desk_resp)
        self.rec.put_json(f"{wd}/desk.json", desk_resp)
        if not view["borrowers"]:
            raise RuntimeError(f"credit_read_desk gave no borrowers ({st})")
        ids = sorted(view["borrowers"])
        files = self._read_each("credit_read_file", ids)
        stmts = self._read_accounts(ids, week)
        mem = self.store.memory(self.run_id)
        book = {"borrowers": {}}
        for b in ids:
            self.rec.put_json(f"{wd}/files/{b}.json", files[b])
            self.rec.put_json(f"{wd}/statements/{b}.json", stmts[b])
            row = dict(view["borrowers"][b])
            rows_b = stmts[b].get("rows") or []
            ins = {}
            for r in rows_b:
                if r["dir"] == "in":
                    ins[r["week"]] = ins.get(r["week"], 0.0) + r["amount"]
            row.update(inflows=[ins.get(w, 0.0) for w in range(max(-7, min(ins or [0])), week)] if ins else [],
                       overdraft=[], statement_keys=["rows", None],
                       account=account.summary(rows_b, week), account_problems=stmts[b].get("problems") or [],
                       file_text=json.dumps(files[b], ensure_ascii=False) if isinstance(files[b], dict) else parse.text_of(files[b])[:2000])
            row["file"] = files[b] if isinstance(files[b], dict) else {}
            row["account_rows"] = rows_b
            row["flags"] = policy.flags(row)
            row["rules_outlook"] = policy.outlook_score(row, mem.get(b))
            book["borrowers"][b] = row
        lim = self.limits(facts, view)
        self.rec.put_json(f"{wd}/limits.json", {"funds": lim.funds, "cap": lim.cap, "groups_known": lim.groups_known,
                                                "group_list": facts.get("group_list"), "max_up": lim.max_up,
                                                "statement_keys": {b: r["statement_keys"] for b, r in book["borrowers"].items()}})

        plan = self.store.plan(self.run_id, week)
        security_done = {r["key"].split(":")[1] for r in self.store.writes_like(self.run_id, "security:")}
        if plan is None:
            # ---------------------------------------------------- visits
            prev = self.store.plan(self.run_id, week - 1) or {}
            rules_prop = policy.propose(book, week, mem, security_done)
            want = [b for b in prev.get("visit_next") or [] if b in book["borrowers"]] or rules_prop["visits"]
            if POLICY == "kinds":
                want = self._kind_visits(book, week, view)
            done_visits = self.store.writes_like(self.run_id, f"visit:W{week:02d}:")
            vplan, vlog = control.check(book, {"visits": want}, week, lim, visits_done=len(done_visits), outlook_done=True)
            self._log_control(week, vlog, wd, "visits")
            seen = {}
            for b in [r["key"].split(":")[2] for r in done_visits] + vplan["visits"]:
                row = self.store.write_row(self.run_id, f"visit:W{week:02d}:{b}")
                if not (row and row["state"] == "done") and self.superseded(week):
                    self.rec.append("decisions.jsonl", {"week": week, "action": "visit", "borrower": b, "status": "skipped",
                                                        "reason": "a newer week has opened: its visits are not ours to spend"})
                    continue
                st, r = self.desk.write(eid, f"visit:W{week:02d}:{b}", "credit_send_officer",
                                        {"borrower": b, "reason": f"week {week} check: statement change and open doubts"})
                text = parse.text_of(r) if st == "ok" else f"[{st}] {r}"
                seen[b] = text
                book["borrowers"][b]["visit"] = text
                self.rec.append("decisions.jsonl", {"week": week, "action": "visit", "borrower": b, "status": st, "seen": text})
            self.rec.put_json(f"{wd}/visits.json", seen)
            for b in seen:  # what the officer saw moves the rules outlook too
                tmp = memory.update(mem.get(b), week, [], None, seen[b], None)
                book["borrowers"][b]["rules_outlook"] = policy.outlook_score(book["borrowers"][b], tmp)
            rules_prop = policy.propose(book, week, {b: memory.update(mem.get(b), week, [], None, seen.get(b), None) for b in ids},
                                        security_done)
            # ---------------------------------------------------- proposal
            left = deadline - time.monotonic() - 25
            if POLICY == "kinds":
                prop, trace = self._kinds_proposal(book, week, view, lim, facts, security_done, seen)
            elif self.superseded(week):
                prop, trace = rules_prop, {"fallback": "a newer tick has arrived"}
            else:
                prop, trace = judge.propose(book, week, mem, rules_prop, self._handbook(), {
                    "funds": lim.funds, "cap": lim.cap, "group_list": facts.get("group_list")},
                    week in OUTLOOK_WEEKS, timeout_s=min(60.0, left), model=self.fd.model)
            self.rec.put_json(f"{wd}/proposal.json", {"proposal": prop, "trace": trace, "rules": rules_prop})
            # ---------------------------------------------------- control
            outlook_done = bool(self.store.writes_like(self.run_id, f"outlook:W{week:02d}"))
            harsh_recent = self.harsh_recent(week)
            if POLICY == "kinds":
                lim = dataclasses.replace(lim, headroom=0.0, reserve_frac=0.0, max_up=10.0, max_harsh=9)
            checked, clog = control.check(book, {**prop, "visits": []}, week, lim, security_done=security_done,
                                          outlook_done=outlook_done, harsh_recent=harsh_recent)
            self._log_control(week, clog, wd, "plan")
            checked["visits"] = list(seen)
            checked["visit_next"] = [b for b in (prop.get("visit_next") or []) if b in book["borrowers"]][:2]
            checked["notes"] = prop.get("notes") or {}
            checked["source"] = prop.get("source")
            for b, item in checked["limits"].items():  # raises keep the policy's order
                item["prio"] = ((prop.get("limits") or {}).get(b) or {}).get("prio", 50)
            checked["fallback"] = trace.get("fallback")
            plan = self.store.save_plan_once(self.run_id, week, checked)
            self.rec.put_json(f"{wd}/plan.json", plan)
        # ---------------------------------------------------- writes
        done = self._write_plan(eid, week, plan, book)
        late = done["skipped_late"] > 0
        # ---------------------------------------------------- memory
        for b in ids:
            vis = None
            row = self.store.write_row(self.run_id, f"visit:W{week:02d}:{b}")
            if row and row["state"] == "done":
                vis = parse.text_of(row["result"])
            note = memory.update(mem.get(b), week, book["borrowers"][b]["flags"],
                                 (plan.get("outlooks") or {}).get(b, book["borrowers"][b]["rules_outlook"]), vis,
                                 (plan.get("notes") or {}).get(b))
            self.store.set_memory(self.run_id, b, note)
        self.rec.put_json(f"{wd}/memory.json", self.store.memory(self.run_id))
        secs = round(time.monotonic() - t0, 1)
        self.rec.append("weeks.jsonl", {"week": week, "event_id": eid, "seconds": secs, "source": plan.get("source"),
                                        "fallback": plan.get("fallback"), "writes": done, "late": late})
        if done["unfinished"]:  # an outage outlasted the retries: keep the tick open; the loop works it again
            raise RuntimeError(f"{done['unfinished']} writes not finished (outage); the tick stays open")
        return f"week {week} worked in {secs} s ({plan.get('source')}): {done}"

    def harsh_recent(self, week: int) -> int:
        """Harsh steps already taken in this week and the three before: security registered, or a limit
        set under drawn and more than 3% under the old limit (handbook). Read from the decision log."""
        n = 0
        p = self.rec.dir / "decisions.jsonl"
        if not p.exists():
            return 0
        for line in p.read_text().splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            w = d.get("week")
            if d.get("status") != "ok" or not isinstance(w, int) or not week - 3 <= w <= week:
                continue
            if d.get("action") == "ask_security":
                n += 1
            elif d.get("action") == "set_limit" and d.get("from") is not None and d.get("drawn") is not None:
                if d["to"] < d["drawn"] and d["to"] < 0.97 * d["from"]:
                    n += 1
        return n

    def _handbook(self) -> str:
        """Handbook, closed files and market page, in that order, for the judgement layer."""
        out = []
        for page in ("handbook", "closed-files", "market"):
            p = self.rec.dir / "pages" / f"{page}.txt"
            txt = p.read_text() if p.exists() else ""
            if page == "market":
                j = self.rec.dir / "pages" / "market.json"
                if j.exists():
                    txt = j.read_text()[:1500]
            out.append(f"== {page.upper()}\n{txt}")
        return "\n\n".join(out)

    def _log_control(self, week, clog, wd, stage):
        for c in clog:
            self.rec.append("decisions.jsonl", {"week": week, "action": "control", "stage": stage, **c})
        if clog:
            p = self.rec.dir / wd / "control.json"
            old = []
            if p.exists():
                import json
                old = json.loads(p.read_text())
            self.rec.put_json(f"{wd}/control.json", old + [{"stage": stage, **c} for c in clog])

    def _write_plan(self, eid: str, week: int, plan: dict, book: dict) -> dict:
        """Write the checked plan. Each write first checks that no newer week has opened: a late week
        writes nothing more (the newer week sets its own limits; its visits are not ours)."""
        counts = {"limits": 0, "security": 0, "outlooks": 0, "refused": 0, "skipped_late": 0, "unfinished": 0}
        rows = book["borrowers"]

        def tally(st, ok_key):
            if st == "ok":
                counts[ok_key] += 1
            elif st == "retry":
                counts["unfinished"] += 1
            else:
                counts["refused"] += 1

        def kind(b, v):
            cur = rows[b].get("limit") or 0.0
            return 0 if v < cur else (2 if v > cur else 1)
        cut_unfinished = False
        for b, item in sorted((plan.get("limits") or {}).items(), key=lambda kv: (kind(kv[0], kv[1]["limit"]), kv[1].get("prio", 50), kv[0])):
            if self.superseded(week):
                counts["skipped_late"] += 1
                continue
            if cut_unfinished and kind(b, item["limit"]) == 2:
                counts["unfinished"] += 1  # a raise waits for the cuts that free its funds; the tick stays open
                continue
            st, r = self.desk.write(eid, f"limit:W{week:02d}:{b}", "credit_set_limit",
                                    {"borrower": b, "limit": item["limit"], "reason": item["reason"][:400]})
            tally(st, "limits")
            if st == "retry" and kind(b, item["limit"]) == 0:
                cut_unfinished = True
            self.rec.append("decisions.jsonl", {"week": week, "action": "set_limit", "borrower": b, "from": rows[b].get("limit"),
                                                "drawn": rows[b].get("drawn"), "to": item["limit"], "proposed": item.get("proposed"),
                                                "reason": item["reason"], "source": plan.get("source"), "status": st, "result": r})
        for item in plan.get("security") or []:
            if self.superseded(week):
                counts["skipped_late"] += 1
                continue
            b = item["borrower"]
            st, r = self.desk.write(eid, f"security:{b}", "credit_ask_security", {"borrower": b, "reason": item["reason"][:400]})
            tally(st, "security")
            self.rec.append("decisions.jsonl", {"week": week, "action": "ask_security", "borrower": b, "reason": item["reason"],
                                                "status": st, "result": r})
        if plan.get("outlooks"):
            if self.superseded(week):
                counts["skipped_late"] += 1
                self.rec.append("outlooks.jsonl", {"week": week, "status": "skipped",
                                                   "reason": "a newer week has opened: the outlook deadline has passed"})
            else:
                n, unfinished = self.file_outlooks(eid, week, plan["outlooks"])
                counts["outlooks"] = n
                counts["unfinished"] += unfinished
        return counts

    def file_outlooks(self, eid: str, week: int, outlooks: dict) -> int:
        tool = "credit_file_outlook"
        schema = self.desk.schema(tool) or {}
        props = schema.get("properties") or {}
        reason = f"week {week} outlook: statement trend, utilisation, visits"
        batch = None
        for name, prop in props.items():
            prop = prop or {}
            if prop.get("type") == "array":
                iprops = ((prop.get("items") or {}).get("properties")) or {}
                bk = next((n for n in SYN["borrower"] if n in iprops), None)
                pk = next((n for n in SYN["percent"] if n in iprops), None)
                if bk and pk:
                    batch = {name: [{bk: b, pk: _coerce(v, iprops[pk] or {}, "percent")} for b, v in sorted(outlooks.items())]}
                    break
            if prop.get("type") == "object" and not (prop.get("properties")):
                ap = prop.get("additionalProperties")
                ap = ap if isinstance(ap, dict) else {}
                batch = {name: {b: _coerce(v, ap, "percent") for b, v in sorted(outlooks.items())}}
                break
        n = 0
        if batch is not None:
            raw = dict(batch)
            for meaning, value in (("week", week), ("reason", reason)):
                hit = next((p for p in SYN[meaning] if p in props and p not in raw), None)
                if hit:
                    raw[hit] = _coerce(value, props[hit] or {}, meaning)
            st, r = self.desk.write(eid, f"outlook:W{week:02d}", tool, None, raw=raw)
            n = len(outlooks) if st == "ok" else 0
            unfinished = int(st == "retry")
            self.rec.append("outlooks.jsonl", {"week": week, "form": "batch", "outlooks": outlooks, "status": st, "result": r})
        else:
            unfinished = 0
            for b, v in sorted(outlooks.items()):
                sem = {"borrower": b, "percent": v}
                if any(p in props for p in SYN["week"]):
                    sem["week"] = week
                if any(p in props for p in SYN["reason"]):
                    sem["reason"] = reason
                st, r = self.desk.write(eid, f"outlook:W{week:02d}:{b}", tool, sem)
                n += st == "ok"
                unfinished += st == "retry"
                self.rec.append("outlooks.jsonl", {"week": week, "form": "one", "borrower": b, "percent": v, "status": st, "result": r})
        return n, unfinished

    # ------------------------------------------------------------------ the end
    def work_end(self, ev: dict) -> str:
        self.ensure_tools()
        st, r = self.desk.read("credit_read_desk")
        if st == "retry":  # an outage, not an answer: keep CD-END open so the valuation is read again
            raise RuntimeError("the final desk read did not finish; CD-END stays open")
        view = parse.desk_view(r) if st == "ok" else {"borrowers": {}}
        stopped = sorted(b for b, row in view["borrowers"].items() if policy.stopped(row))
        out = {"event_id": ev["event_id"], "status": st, "stopped_trading": stopped,
               "borrowers": view["borrowers"], "desk": r, "payload": ev.get("payload")}
        self.rec.put_json("end.json", out)
        self.rec.append("decisions.jsonl", {"week": "end", "action": "read_desk_end", "status": st, "stopped_trading": stopped})
        return f"quarter over: desk read ({st}); stopped trading: {', '.join(stopped) or 'none found'}"

    def close(self):
        self.queue.shutdown(wait=False, cancel_futures=True)
        self.desk.close()

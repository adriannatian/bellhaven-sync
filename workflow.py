"""Local decision ledger. Only approve() can invoke mutations."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from match import billing, digest, reconcile
from source import parse_location, public_page


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def agrees(row, change):
    return all(row.get(k) == v for k, v in change.items())


class Review:
    def __init__(self, path, api, load_site, mode, refresh_page=True):
        self.path, self.api, self.load_site = path, api, load_site
        self.mode, self.refresh_page = mode, refresh_page
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS scan(id INTEGER PRIMARY KEY, stamp TEXT, locations TEXT, accounts TEXT, items TEXT);
            CREATE TABLE IF NOT EXISTS decisions(key TEXT PRIMARY KEY, stamp TEXT, state TEXT, item TEXT, reason TEXT, new_id TEXT);
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def scan(self):
        sites = self.load_site()
        accounts = self.api.all()
        items = reconcile(sites, accounts)
        with self.db() as db:
            db.execute(
                "INSERT INTO scan(stamp,locations,accounts,items) VALUES(?,?,?,?)",
                (now(), dump(sites), dump(accounts), dump(items)),
            )
        return self.view()

    def view(self):
        with self.db() as db:
            scan = db.execute("SELECT * FROM scan ORDER BY id DESC LIMIT 1").fetchone()
            history = [dict(r) for r in db.execute("SELECT * FROM decisions ORDER BY rowid DESC")]
        if not scan:
            raise ValueError("Run a scan first")
        for r in history:
            r["item"] = json.loads(r["item"])
        decided = {r["key"] for r in history}
        open_jobs = [r for r in history if r["state"] in ("Sending", "Created")]
        blocked = {r["item"]["site"]["url"] for r in open_jobs if r["item"]["site"]}
        locked_ids = {r["item"]["before"]["id"] for r in open_jobs if r["item"]["before"]}
        items = json.loads(scan["items"])
        locations = json.loads(scan["locations"])
        queue = [
            x
            for x in items
            if x["key"] not in decided
            and x["change"]
            and (not x["before"] or x["before"]["id"] not in locked_ids)
            and (not x["site"] or x["site"]["url"] not in blocked)
        ]
        return dict(
            mode=self.mode,
            stamp=scan["stamp"],
            count=len(locations),
            directory=sum(s["source"] == "Directory" for s in locations),
            homepage=sum(s["source"] == "Home announcement" for s in locations),
            accounts=len(json.loads(scan["accounts"])),
            queue=queue,
            history=history,
            holds=[x for x in items if x["kind"] == "Hold"],
            matches=[x for x in items if x["kind"] == "Match"],
        )

    def record(self, item, state, reason="", created=None):
        with self.db() as db:
            db.execute(
                "INSERT INTO decisions VALUES(?,?,?,?,?,?)",
                (item["key"], now(), state, dump(item), reason, created),
            )

    def advance(self, key, state, created=None):
        with self.db() as db:
            db.execute(
                "UPDATE decisions SET state=?,stamp=?,new_id=coalesce(?,new_id) WHERE key=?",
                (state, now(), created, key),
            )

    def check_site(self, x):
        if not self.refresh_page:
            return
        if x["site"]:
            latest = parse_location(public_page(x["site"]["url"]), x["site"]["url"])
            if not agrees(x["site"], latest):
                raise RuntimeError("Website evidence changed. Rescan.")
        else:
            latest = self.load_site()
            with self.db() as db:
                old = json.loads(
                    db.execute("SELECT locations FROM scan ORDER BY id DESC LIMIT 1").fetchone()[0]
                )
            if digest(latest) != digest(old):
                raise RuntimeError("Census changed. Rescan.")

    def decide(self, key, decision, reason=""):
        if self.mode not in ("Live", "Demo", "Practice"):
            raise PermissionError("Read-only mode")
        x = next((i for i in self.view()["queue"] if i["key"] == key), None)
        if not x:
            raise ValueError("Closed or stale proposal. Refresh the queue.")
        if decision == "reject":
            self.record(x, "Rejected", reason)
            return
        if decision != "approve":
            raise ValueError("Invalid action")
        self.approve(x, reason)

    def approve(self, x, reason):
        self.check_site(x)
        accounts = self.api.all()
        with self.db() as db:
            sites = json.loads(
                db.execute("SELECT locations FROM scan ORDER BY id DESC LIMIT 1").fetchone()[0]
            )
        if x["key"] not in {p["key"] for p in reconcile(sites, accounts) if p["change"]}:
            raise ValueError("The evidence changed since review. Rescan.")
        before, change, key = x["before"], x["change"], x["key"]
        if before:
            current = self.api.get(before["id"])
            if current != before:
                raise ValueError("Account changed. Rescan.")
            if "parent_id" in change and billing(current) != x["kind"]:
                raise ValueError("Billing precondition changed.")
        # Unique reservation is committed before network I/O. No automatic POST retry.
        self.record(x, "Sending", reason)
        if x["kind"] in ("Create", "CHOW"):
            new_id = self.api.create(change)
            if not new_id or any(a["id"] == new_id for a in accounts):
                raise RuntimeError("No fresh account ID. Check CRM before recovery.")
            self.advance(key, "Created", new_id)
            self.finish_creation(x, new_id)
        else:
            self.api.patch(before["id"], change)
            if not agrees(self.api.get(before["id"]), change):
                raise RuntimeError("Read-back mismatch. Inspect the CRM.")
            self.advance(key, "Approved")

    def finish_creation(self, x, new_id):
        if x["before"] and x["before"]["id"] == new_id:
            raise ValueError("A CHOW cannot link an account to itself")
        if not agrees(self.api.get(new_id), x["change"]):
            raise ValueError("New record differs. Inspect CRM before continuing.")
        if x["kind"] == "CHOW":
            before = x["before"]
            current = self.api.get(before["id"])
            if current == before and billing(current) == "CHOW":
                self.api.patch(before["id"], {"chow_current_account": new_id})
            if self.api.get(before["id"]) != dict(before, chow_current_account=new_id):
                raise ValueError("Verify the historical record. Do not create another account.")
        self.advance(x["key"], "Approved", new_id)

    def recover(self, key):
        """Explicit recovery by the reviewer. Never issues a second POST."""
        if self.mode not in ("Live", "Demo", "Practice"):
            raise PermissionError("Read-only mode")
        entry = next(
            (
                r
                for r in self.view()["history"]
                if r["key"] == key and r["state"] in ("Sending", "Created")
            ),
            None,
        )
        if entry is None:
            raise ValueError("No incomplete action")
        a = entry["item"]
        rows = self.api.all()
        if a["kind"] in ("Create", "CHOW"):
            new_id = entry["new_id"]
            if not new_id:
                possibles = [r for r in rows if agrees(r, a["change"])]
                if len(possibles) != 1:
                    raise ValueError(
                        "Cannot confirm exactly one created account. Inspect the sandbox manually."
                    )
                new_id = possibles[0]["id"]
                self.advance(key, "Created", new_id)
            self.check_site(a)
            self.finish_creation(a, new_id)
        else:
            if not agrees(self.api.get(a["before"]["id"]), a["change"]):
                raise ValueError("Patch outcome unconfirmed. Verify the account before retrying.")
            self.advance(key, "Approved")

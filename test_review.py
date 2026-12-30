"""Run with python -m unittest -v. All fixtures are synthetic and network-free."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from bs4 import BeautifulSoup

from app import build
from crm import CRM, money
from demo import MemoryCRM, account, fixtures, site
from match import billing, street
from source import ROOT, census
from workflow import Review


class SourceTest(unittest.TestCase):
    def pages(self):
        page = """<h1>Example</h1><dl><dt>Address</dt><dd>90 Main St<br>Lake View, OH 44001</dd>
        <dt>Care Offerings</dt><dd><span class="badge">Assisted Living</span>
        <span class="badge">Memory Support</span></dd></dl>"""
        return {
            ROOT + "/": 'We serve 3 communities <a href="/communities/c">New</a>',
            ROOT
            + "/communities": 'Page 1 of 2 · 2 communities listed <a href="/communities/a">A</a><a href="/communities?page=2">Next</a>',
            ROOT
            + "/communities?page=2": 'Page 2 of 2 · 2 communities listed <a href="/communities/b">B</a>',
            **{ROOT + "/communities/" + k: page.replace("Example", "Example " + k) for k in "abc"},
        }

    def test_home_and_pagination(self):
        pages = self.pages()
        rows = census(lambda url: BeautifulSoup(pages[url], "html.parser"))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[2]["source"], "Home announcement")
        self.assertEqual(rows[1]["city"], "Lake View")
        self.assertEqual(rows[1]["care"], ["Assisted Living", "Memory Support"])

    def test_incomplete_blocks_scan(self):
        pages = self.pages()
        pages[ROOT + "/communities?page=2"] = "Page 2 of 2 · 2 communities listed"
        with self.assertRaises(ValueError):
            census(lambda url: BeautifulSoup(pages[url], "html.parser"))

    def test_pages_and_schema(self):
        api = CRM("example")
        api.request = Mock(
            side_effect=[{"data": [{"id": 1}], "total": 2}, {"data": [{"id": 2}], "total": 2}]
        )
        self.assertEqual(len(api.pages("accounts")), 2)
        self.assertEqual(api.request.call_args.kwargs["params"]["page"], 2)
        a = account(site())
        a["billing_street"] = a.pop("street")
        a["billing_postal_code"] = a.pop("zip")
        api.discover([a])
        self.assertEqual(api.encode({"zip": "00123"}), {"billing_postal_code": "00123"})
        self.assertEqual(api.normalize(a)["street"], "10 West Court")
        self.assertEqual(money("$12,300.00"), "12300")

    def test_ignoring_page_numbers(self):
        api = CRM("example")
        api.request = Mock(return_value={"items": [{"id": "1"}]})
        with self.assertRaises(ValueError):
            api.pages("accounts")

    def test_no_write_via_read_client(self):
        with self.assertRaises(PermissionError):
            CRM("example").request("accounts", "POST")

    def test_street_abbreviations(self):
        self.assertEqual(street("1250 Northwest Franklin Street"), street("1250 NW Franklin St."))
        self.assertEqual(street("3313 Wilmington Pk"), street("3313 Wilmington Pike"))
        self.assertNotEqual(street("1 Ridge Road"), street("11 Ridge Rd"))

    def test_billing_truth_table(self):
        for rev, ar, action in [
            (0, 0, "Reparent"),
            (0, 15, "Reparent"),
            (2, 0, "Reparent"),
            (1, 1, "CHOW"),
            (None, 1, "Unknown"),
        ]:
            self.assertEqual(billing({"lifetime_revenue": rev, "outstanding_ar": ar}), action)


class TestReview(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.sites, rows = fixtures()
        self.api = MemoryCRM(rows)
        self.db = Path(self.temp.name) / "decision.sqlite"
        self.rev = Review(self.db, self.api, lambda: self.sites, "Demo", False)
        self.start = self.rev.scan()

    def get(self, kind):
        return next(x for x in self.start["queue"] if x["kind"] == kind)

    def test_scan_read_only(self):
        self.assertEqual(len(self.start["queue"]), 6)
        self.assertEqual(len(self.start["holds"]), 1)
        self.assertEqual(self.api.events, [])

    def test_reject_is_durable(self):
        k = self.get("Duplicate")["key"]
        self.rev.decide(k, "reject")
        again = Review(self.db, self.api, lambda: self.sites, "Demo", False)
        self.assertNotIn(k, [i["key"] for i in again.scan()["queue"]])
        self.assertFalse(self.api.events)
        with self.assertRaises(ValueError):
            again.decide(k, "approve")

    def test_chow_history_unchanged(self):
        old = self.api.get("A2")
        self.rev.decide(self.get("CHOW")["key"], "approve")
        created = self.api.events[0][1]
        self.assertEqual(self.api.get(created)["parent_id"], "BH")
        self.assertEqual(self.api.get("A2"), dict(old, chow_current_account=created))
        self.assertEqual([x[0] for x in self.api.events], ["POST", "PATCH"])

    def test_direct_move(self):
        self.rev.decide(self.get("Reparent")["key"], "approve")
        self.assertEqual(self.api.events, [("PATCH", "A1", {"parent_id": "BH"})])

    def test_changed_ar(self):
        self.api.rows["A1"]["outstanding_ar"] = "400"
        with self.assertRaises(ValueError):
            self.rev.decide(self.get("Reparent")["key"], "approve")
        self.assertFalse(self.api.events)
        self.assertEqual(sum(x["kind"] == "CHOW" for x in self.rev.scan()["queue"]), 2)

    def test_duplicate_link(self):
        self.rev.decide(self.get("Duplicate")["key"], "approve")
        self.assertEqual(self.api.get("A5")["duplicate_of_account"], "A4")
        self.assertEqual(self.api.get("A5")["status"], "Inactive")
        self.assertEqual(self.api.get("A4")["status"], "Active")

    def test_interrupted_chow(self):
        key = self.get("CHOW")["key"]
        patch = self.api.patch
        self.api.patch = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            self.rev.decide(key, "approve")
        self.api.patch = patch
        self.rev.scan()
        self.rev.recover(key)
        self.assertEqual(sum(e[0] == "POST" for e in self.api.events), 1)
        self.assertEqual(self.rev.view()["history"][0]["state"], "Approved")

    def test_lost_create_response(self):
        key = self.get("Create")["key"]
        create = self.api.create

        def lost(change):
            create(change)
            raise TimeoutError()

        self.api.create = lost
        with self.assertRaises(TimeoutError):
            self.rev.decide(key, "approve")
        self.rev.recover(key)
        self.assertEqual(len(self.api.events), 1)

    def test_old_evidence_blocked(self):
        x = self.get("Create")
        self.api.rows["outside"] = account(x["site"], "outside")
        with self.assertRaises(ValueError):
            self.rev.decide(x["key"], "approve")
        self.assertFalse(self.api.events)

    def test_unlisted_note_preserved(self):
        x = self.get("Unlisted")
        self.rev.decide(x["key"], "approve")
        self.assertTrue(self.api.get("A8")["note"].startswith("Verify mail routing."))
        self.assertEqual(self.api.get("A8")["parent_id"], "BH")

    def test_end_to_end_idempotency(self):
        for item in self.start["queue"]:
            self.rev.decide(item["key"], "approve")
        self.assertEqual(self.rev.scan()["queue"], [])
        self.assertEqual(len(self.rev.view()["holds"]), 1)

    def test_pobox_and_same_name_conflict(self):
        self.api.rows["A9"]["street"] = "PO Box 7"
        self.assertTrue(any(i["before"]["id"] == "A9" for i in self.rev.scan()["matches"]))
        self.api.rows["A9"].update(
            city="Elsewhere", state="CO", zip="80005", parent_id="P", phone="111"
        )
        self.assertTrue(
            any(
                i["kind"] == "Create" and i["site"]["city"] == "Baytown"
                for i in self.rev.scan()["queue"]
            )
        )

    def test_no_arbitrary_tie_breaker(self):
        self.assertEqual(len(self.start["holds"][0]["related"]), 2)
        with self.assertRaises(ValueError):
            self.rev.decide(self.start["holds"][0]["key"], "approve")

    def test_http_and_origin(self):
        client = build(self.rev, 8787).test_client()
        base = "http://127.0.0.1:8787"
        res = client.get("/", base_url=base)
        token = BeautifulSoup(res.data, "html.parser").select_one("meta[name=review]")["content"]
        args = {"base_url": base, "json": {"action": "approve", "key": self.get("Reparent")["key"]}}
        self.assertEqual(client.post("/action", **args).status_code, 403)
        self.assertEqual(client.get("/state", base_url=base).status_code, 200)
        headers = {"Origin": base, "X-Review": token}
        self.rev.mode = "Read only"
        self.assertEqual(client.post("/action", headers=headers, **args).status_code, 409)
        self.assertFalse(self.api.events)
        self.rev.mode = "Demo"
        self.assertEqual(client.post("/action", headers=headers, **args).status_code, 200)
        self.assertEqual(client.post("/action", headers=headers, **args).status_code, 409)
        self.assertEqual(len(self.api.events), 1)


if __name__ == "__main__":
    unittest.main()

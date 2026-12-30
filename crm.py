"""Sandbox adapter. Discover field spelling from real rows. Never retry a mutation."""

from collections import defaultdict
from decimal import Decimal
from urllib.parse import quote

import requests

from source import ROOT, reader

API = ROOT + "/api/v1/"
ALIASES = {
    "id": ["id", "account_id", "Id"],
    "name": ["name", "account_name", "Name"],
    "street": ["billing_street", "street", "billing_address", "address", "BillingStreet"],
    "city": ["billing_city", "city", "BillingCity"],
    "state": ["billing_state", "state", "BillingState"],
    "zip": [
        "billing_zip",
        "billing_postal_code",
        "zip",
        "postal_code",
        "zip_code",
        "BillingPostalCode",
    ],
    "parent_id": ["parent_id", "parent_account_id", "ParentId"],
    "status": ["status", "Status"],
    "care_type": ["care_type", "care_level", "type_of_care", "care_offering", "facility_type"],
    "phone": ["phone", "phone_number", "Phone"],
    "note": ["note", "notes"],
    "lifetime_revenue": ["lifetime_revenue"],
    "outstanding_ar": ["outstanding_ar"],
    "chow_current_account": ["chow_current_account"],
    "duplicate_of_account": ["duplicate_of_account"],
}


def single(data):
    for key in ("account", "data", "record", "result"):
        if isinstance(data.get(key), dict):
            return single(data[key])
    return data


def unpack(data, resource):
    if isinstance(data, list):
        return data, None
    meta = data.get("pagination") or data.get("meta") or data
    total = next(
        (
            int(meta[k])
            for k in ("total", "total_count", "total_records")
            if meta.get(k) is not None
        ),
        None,
    )
    for k in (resource, "items", "records", "results", "data", "rows"):
        if isinstance(data.get(k), list):
            return data[k], total
        if isinstance(data.get(k), dict):
            rows, inner_total = unpack(data[k], resource)
            return rows, total if total is not None else inner_total
    raise ValueError("Unrecognized list response. Keys: " + ", ".join(data.keys()))


def money(value):
    if value is None or str(value).strip() == "":
        return None
    x = Decimal(str(value).replace("$", "").replace(",", ""))
    if not x.is_finite() or x < 0:
        raise ValueError("Verify unexpected billing amount")
    return format(x.normalize(), "f")


class CRM:
    def __init__(self, token, writable=False):
        if not token or any(c.isspace() for c in token):
            raise ValueError("Missing or invalid token")
        self._headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        self.writable = writable
        self.session = reader()
        self.fields = {}
        self.admins = defaultdict(list)

    def request(self, path, method="GET", **kwargs):
        if method != "GET" and not self.writable:
            raise PermissionError("Read-only session")
        if not path.startswith(("accounts", "contacts")):
            raise ValueError("Unexpected API route")
        call = self.session.request if method == "GET" else requests.request
        r = call(
            method,
            API + path,
            headers=self._headers,
            timeout=(6, 20),
            allow_redirects=False,
            **kwargs,
        )
        if not 200 <= r.status_code < 300:
            raise RuntimeError(
                f"{method} {path} returned HTTP {r.status_code}. Verify account and API schema."
            )
        return {} if r.status_code == 204 else r.json()

    def pages(self, resource):
        out, seen, expected = [], set(), None
        for page in range(1, 101):
            data = self.request(resource, params={"page": page, "page_size": 50})
            if isinstance(data, dict) and data.get("page", page) != page:
                raise ValueError("Unexpected CRM page")
            batch, total = unpack(data, resource)
            if total is not None:
                if expected is not None and total != expected:
                    raise RuntimeError("Collection changed during pagination")
                expected = total
            if not batch:
                break
            for row in batch:
                key = row.get("id") or row.get(resource[:-1] + "_id") or str(sorted(row.items()))
                if key in seen:
                    raise ValueError("Overlapping pages. Rescan before writing.")
                seen.add(key)
                out.append(row)
            if expected is not None and len(out) >= expected:
                break
        else:
            raise ValueError("Pagination exceeded safe limit")
        if expected is not None and len(out) != expected:
            raise ValueError("Partial CRM response")
        return out

    def discover(self, rows):
        keys = set().union(*(r.keys() for r in rows))
        self.fields = {
            k: next((s for s in names if s in keys), None) for k, names in ALIASES.items()
        }
        missing = [k for k, v in self.fields.items() if not v]
        if missing:
            raise ValueError(
                f"Check API mapping for {missing}. Received field names: {sorted(keys)}"
            )

    def normalize(self, row):
        # An omitted field is different from a documented empty string.
        if any(field not in row for field in self.fields.values()):
            raise ValueError("Incomplete CRM row. Check the account detail schema.")
        a = {k: row.get(v) for k, v in self.fields.items()}
        if not a["id"] or not a["name"] or not a["status"]:
            raise ValueError("Incomplete account")
        for k in ("parent_id", "chow_current_account", "duplicate_of_account"):
            a[k] = a[k] or None
        for k in ("street", "city", "state", "zip", "phone", "note", "care_type"):
            a[k] = str(a[k] or "").strip()
        for k in ("lifetime_revenue", "outstanding_ar"):
            a[k] = money(a[k])
        a["admins"] = sorted(set(self.admins[a["id"]]))
        return a

    def raw(self, aid):
        return single(self.request("accounts/" + quote(str(aid), safe="")))

    def all(self):
        rows = self.pages("accounts")
        if not rows:
            raise ValueError("Empty account collection")
        try:
            self.discover(rows)
            if any(not set(self.fields.values()).issubset(r) for r in rows):
                raise ValueError("Some summary rows lack fields")
        except ValueError:
            rows = [self.raw(r.get("id") or r["account_id"]) for r in rows]
            self.discover(rows)
        self.admins.clear()
        for c in self.pages("contacts"):
            name = (
                c.get("name")
                or c.get("full_name")
                or ((c.get("first_name") or "") + " " + (c.get("last_name") or "")).strip()
            )
            if (
                name
                and "administrator" in str(c.get("title") or c.get("role") or "").lower()
                and c.get("status") != "Inactive"
                and c.get("is_active", True) is True
            ):
                self.admins[c.get("account_id")].append(name)
        return [self.normalize(r) for r in rows]

    def get(self, aid):
        a = self.normalize(self.raw(aid))
        if a["id"] != aid:
            raise ValueError("Wrong record returned")
        return a

    def encode(self, update):
        writable = {
            "name", "street", "city", "state", "zip", "parent_id", "status", "care_type",
            "phone", "note", "chow_current_account", "duplicate_of_account",
        }
        if not update or set(update) - writable:
            raise ValueError("Unexpected write fields")
        return {self.fields[k]: v for k, v in update.items()}

    def create(self, values):
        raw = single(self.request("accounts", "POST", json=self.encode(values)))
        return raw.get(self.fields["id"]) or raw["id"]

    def patch(self, aid, values):
        self.request("accounts/" + quote(str(aid), safe=""), "PATCH", json=self.encode(values))

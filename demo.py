"""Synthetic, offline fixtures. No network or user data."""

import json
from copy import deepcopy

from match import new_values
from source import ROOT


def site(city="Westfield", number=10, **extra):
    row = dict(
        name="Bellhaven of " + city,
        city=city,
        state="OH",
        zip="44001",
        street=f"{number} West Court",
        phone="(555) 010-%04d" % number,
        care=["Assisted Living"],
        admin="Lee Reed",
        url=ROOT + "/communities/demo-" + city.lower(),
        source="Demo",
    )
    return dict(row, **extra)


def account(loc, key="A1", **extra):
    row = dict(
        id=key,
        **new_values(loc, "BH"),
        admins=[loc["admin"]],
        lifetime_revenue="0",
        outstanding_ar="0",
        duplicate_of_account=None,
        chow_current_account=None,
        note="",
    )
    row.setdefault("city", "")
    return dict(row, **extra)


def fixtures():
    sites = [
        site(c, i + 1)
        for i, c in enumerate(
            ["Westfield", "Greenlake", "Mapleton", "Roseview", "Summit", "Oakcrest", "Baytown"]
        )
    ]
    sites[2].update(
        street="214 Maple Grove Road", zip="44805",
        phone="(419) 555-0142", admin="Naomi Davis"
    )
    rows = [
        account(
            site("Headquarters", 0),
            "BH",
            name="Bellhaven Senior Living (Parent Account)",
            parent_id=None,
            street="",
            city="",
            phone="",
        ),
        account(sites[0], "A1", parent_id=None, lifetime_revenue="12000"),
        account(sites[1], "A2", parent_id="OLD", lifetime_revenue="49000", outstanding_ar="850"),
        account(sites[2], "A3", name="Mapleton Village", street="214 Maple Grove Rd"),
        account(sites[3], "A4"),
        account(sites[3], "A5", phone="", admins=[]),
        account(sites[5], "A6", name="Oakcrest A", parent_id=None, phone="", admins=[]),
        account(sites[5], "A7", name="Oakcrest B", parent_id="OLD", phone="", admins=[]),
        account(site("Retreat", 26), "A8", note="Verify mail routing."),
        account(sites[6], "A9"),
    ]
    # Start the walkthrough with a simple name correction.
    return [sites[2], *sites[:2], *sites[3:]], rows


class MemoryCRM:
    def __init__(self, rows, save=None):
        self.rows = {a["id"]: deepcopy(a) for a in rows}
        self.events = []
        self.save = save

    def flush(self):
        if self.save:
            tmp = self.save.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.all()), encoding="utf-8")
            tmp.replace(self.save)

    def all(self):
        return deepcopy(list(self.rows.values()))

    def get(self, aid):
        return deepcopy(self.rows[aid])

    def create(self, values):
        aid = "NEW-" + str(len(self.rows) + 1)
        self.rows[aid] = account(site(), aid, **dict(values, admins=[]))
        self.events.append(("POST", aid, values))
        self.flush()
        return aid

    def patch(self, aid, values):
        self.rows[aid].update(values)
        self.events.append(("PATCH", aid, values))
        self.flush()

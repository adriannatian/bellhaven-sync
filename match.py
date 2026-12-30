"""Pure business rules. Unknown evidence blocks a risky action."""

import hashlib
import json
import re
from collections import Counter
from decimal import Decimal

from source import CARE

STREET = dict(
    zip(
        "street avenue road drive lane boulevard west east north south northwest northeast southwest southeast pk court circle highway parkway place".split(),
        "st ave rd dr ln blvd w e n s nw ne sw se pike ct cir hwy pkwy pl".split(),
    )
)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def words(s):
    return " ".join(re.findall("[a-z0-9]+", str(s or "").lower()))


def street(s):
    return " ".join(STREET.get(w, w) for w in words(s).split())


def phone(s):
    return re.sub(r"\D", "", str(s or ""))[-10:]


def name(s):
    return words(s).removesuffix(" parent account")


def new_values(loc, parent):
    values = {k: loc[k] for k in ("name", "street", "city", "state", "zip", "phone") if loc.get(k)}
    values.update(parent_id=parent, status="Active", care_type=CARE[loc["care"][0]])
    return values


def billing(a):
    rev, ar = a.get("lifetime_revenue"), a.get("outstanding_ar")
    if rev is None or ar is None:
        return "Unknown"
    return "CHOW" if Decimal(str(rev)) > 0 and Decimal(str(ar)) > 0 else "Reparent"


def compare(loc, a):
    flags = {
        "city": words(a["city"]) == words(loc["city"]),
        "state": words(a["state"]) == words(loc["state"]),
        "ZIP": a["zip"][:5] == loc["zip"][:5],
        "street": street(a["street"]) == street(loc["street"]),
        "name": name(a["name"]) == name(loc["name"]),
        "phone": len(phone(loc["phone"])) == 10 and phone(a["phone"]) == phone(loc["phone"]),
        "administrator": bool(loc["admin"])
        and words(loc["admin"]) in [words(n) for n in a["admins"]],
        "care": a["care_type"] in [CARE[x] for x in loc["care"]],
    }
    return flags


def candidates(loc, accounts):
    strong, weak, other = [], [], []
    for a in accounts:
        f = compare(loc, a)
        same = f["state"] and f["city"]
        anchor = same and (
            (f["street"] and (f["ZIP"] or f["name"] or f["phone"]))
            or (f["name"] and f["phone"] and f["ZIP"])
        )
        if a["duplicate_of_account"] or a["chow_current_account"]:
            continue
        if anchor and a["status"] == "Active":
            strong.append((a, f))
        elif (
            anchor
            or (same and (f["name"] or f["phone"] or f["street"]))
            or (f["phone"] and f["state"])
        ):
            weak.append(a)
        elif f["name"] or same:
            other.append(a)
    return strong, weak, other


def rank(pair, parent):
    a, f = pair
    # Rank on identity evidence. Care and a former brand cannot break a tie.
    return 5 * f["name"] + 4 * f["phone"] + 3 * f["administrator"] + 2 * (a["parent_id"] == parent)


def reconcile(locations, accounts):
    parents = [
        a
        for a in accounts
        if name(a["name"]) == "bellhaven senior living"
        and not a["parent_id"]
        and a["status"] == "Active"
    ]
    if len(parents) != 1 or not locations:
        raise ValueError("Need one active Bellhaven parent and a complete census")
    parent = parents[0]["id"]
    facilities = sorted([a for a in accounts if a["id"] != parent], key=lambda a: a["id"])
    names = {a["id"]: a["name"] for a in accounts}
    if len(names) != len(accounts):
        raise ValueError("Non-unique account IDs")
    result, claims = [], []
    for loc in locations:
        matches, weak, other = candidates(loc, facilities)
        matches.sort(key=lambda pair: -rank(pair, parent))
        claims.append((loc, matches, weak, other))
    counts = Counter(a["id"] for _, ms, _, _ in claims for a, _ in ms)
    counts.update(a["id"] for _, _, weak, _ in claims for a in weak)
    used = set(counts)

    def add(kind, loc, a, change, why, confidence="High", related=None):
        related = related or []
        item = dict(
            kind=kind,
            site=loc,
            before=a,
            change=change,
            reason=why,
            confidence=confidence,
            related=related,
            parent=parent,
        )
        # A location moving from a homepage notice into the directory is not
        # new identity evidence. Keep previous rejections in that case.
        identity = {k: v for k, v in loc.items() if k != "source"} if loc else None
        item["key"] = digest([kind, identity, a, change, parent, related])
        item["signals"] = compare(loc, a) if loc and a else {}
        item["labels"] = {
            x["id"]: names.get(x["parent_id"], "Unassigned") for x in ([a] if a else []) + related
        }
        result.append(item)

    for loc, choices, weak, other in claims:
        group = [a for a, _ in choices]
        if weak or any(counts[c["id"]] > 1 for c in group):
            used.update(c["id"] for c in weak)
            add(
                "Hold",
                loc,
                None,
                {},
                "Weak, inactive or overlapping identity. Confirm with operations before linking.",
                "Low",
                group + weak,
            )
            continue
        if not choices:
            msg = "No credible account in the full CRM."
            if other:
                msg += " Similar records below have conflicting geography or street and no corroborating phone."
            add(
                "Create",
                loc,
                None,
                new_values(loc, parent),
                msg,
                "Medium" if other else "High",
                other,
            )
            continue
        a, f = choices[0]
        if (
            len(group) > 1
            and (
                rank(choices[0], parent) - rank(choices[1], parent) < 3
                or not (f["name"] or f["phone"] or f["administrator"])
            )
        ) or not (
            f["name"]
            or f["phone"]
            or f["administrator"]
            or (a["parent_id"] == parent and f["care"])
        ):
            add(
                "Hold",
                loc,
                None,
                {},
                "The address does not identify one survivor. Check ownership records or contact the site. Do not create another account.",
                "Low",
                group,
            )
            continue
        delta = {}
        if loc["name"] != a["name"]:
            delta["name"] = loc["name"]
        if not f["ZIP"] and f["street"] and f["name"] and f["phone"]:
            delta["zip"] = loc["zip"]
        confidence = "High" if f["name"] or f["administrator"] or f["phone"] else "Medium"
        if a["parent_id"] != parent:
            action = billing(a)
            if action == "Unknown":
                add(
                    "Hold",
                    loc,
                    a,
                    {},
                    "Missing billing values. Verify before changing ownership.",
                    "Low",
                )
                continue
            if action == "CHOW":
                add(
                    "CHOW",
                    loc,
                    a,
                    new_values(loc, parent),
                    "This account has revenue history and open receivables. Create a new account, then point the old account to the new ID.",
                    confidence,
                )
                continue
            delta["parent_id"] = parent
            add(
                "Reparent",
                loc,
                a,
                delta,
                "Lifetime revenue or outstanding AR is zero. Update the parent on the existing account.",
                confidence,
            )
        elif delta:
            add(
                "Correct",
                loc,
                a,
                delta,
                "Update the fields shown below to match the community page.",
                confidence,
            )
        else:
            caution = (
                "Keep the billing address. A mailing address can differ from the facility."
                if not f["street"]
                else "No ownership or identity change."
            )
            add("Match", loc, a, {}, caution, confidence)
        for losing, lf in choices[1:]:
            previous = name(names.get(losing["parent_id"]))
            legacy = previous in (
                "cedar trail communities",
                "harborview care group",
            )
            clean = all(
                losing.get(k) is not None and Decimal(str(losing[k])) == 0
                for k in ("lifetime_revenue", "outstanding_ar")
            )
            safe = (
                a["parent_id"] == parent
                and f["name"]
                and clean
                and lf["street"]
                and lf["ZIP"]
                and lf["care"]
                and (lf["name"] or legacy)
                and not lf["phone"]
                and not lf["administrator"]
            )
            if safe:
                why = "Same address, ZIP and care. The survivor matches the published name and Bellhaven parent. "
                why += (
                    ("Only select Cedar Trail sites joined. Check this specific transfer before retiring the account."
                     if previous == "cedar trail communities" else
                     "Harborview joined Bellhaven in 2025. Check for a separate operation at the same site.")
                    if legacy
                    else "The contact evidence favors the surviving account."
                )
                add(
                    "Duplicate",
                    loc,
                    losing,
                    {"duplicate_of_account": a["id"], "status": "Inactive"},
                    why,
                    "Medium" if legacy else "High",
                    [a],
                )
            else:
                add(
                    "Hold",
                    loc,
                    losing,
                    {},
                    "Possible co-location or billing history. Investigate before retiring this record.",
                    "Low",
                    [a],
                )

    for a in facilities:
        if (
            a["parent_id"] != parent
            or a["id"] in used
            or a["duplicate_of_account"]
            or a["chow_current_account"]
            or a["status"] != "Active"
        ):
            continue
        peer = [
            b
            for b in facilities
            if b["id"] != a["id"]
            and b["status"] == "Active"
            and a["street"]
            and street(b["street"]) == street(a["street"])
            and b["zip"] == a["zip"]
            and b["state"] == a["state"]
            and words(b["city"]) == words(a["city"])
        ]
        note = "Absent from Bellhaven directory and homepage. Verify ownership before moving or closing."
        if peer:
            note += " Same address as " + ", ".join(x["name"] for x in peer) + "."
        add(
            "Unlisted",
            None,
            a,
            {"status": "Needs Review", "note": (a["note"] + "\n" + note).strip()},
            note + " Keep the parent and all billing history.",
            "Medium",
            peer,
        )
    return result

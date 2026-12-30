"""Read a complete, validated public census. No CRM credentials here."""

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup
from requests import Session
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = "https://analyst-assessment-production.up.railway.app"
CARE = {
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
    "Memory Support": "Memory Care",
    "Assisted Living": "Assisted Living",
    "Independent Living": "Independent Living",
    "Skilled Nursing": "Skilled Nursing",
}


def reader():
    s = Session()
    retries = Retry(
        total=3,
        backoff_factor=0.6,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods={"GET"},
    )
    s.mount("https://", HTTPAdapter(max_retries=retries))
    return s


def public_page(url):
    if not url.startswith(ROOT + "/"):
        raise ValueError("Unexpected public origin")
    with reader() as session:
        r = session.get(url, timeout=(6, 20), allow_redirects=False)
    if r.status_code != 200:
        raise ValueError(f"Source HTTP {r.status_code}: {url}")
    return BeautifulSoup(r.content, "html.parser", from_encoding="utf-8")


def parse_location(doc, url):
    fields = {
        dt.get_text(" ", strip=True).lower().strip(":"): dt.find_next_sibling("dd")
        for dt in doc.select("dt")
    }
    if not (fields.get("address") and fields.get("care offerings") and doc.select_one("h1")):
        raise ValueError(f"Missing detail fields: {url}")
    parts = list(fields["address"].stripped_strings)
    if len(parts) < 2:
        raise ValueError(f"Incomplete address: {url}")
    address = " ".join(parts[:-1])
    address = address.rstrip(", ")
    geo = re.fullmatch(r"(.+?),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)", parts[-1])
    care = [n.get_text(" ", strip=True) for n in fields["care offerings"].select(".badge")]
    name = doc.select_one("h1").get_text(" ", strip=True)
    if not (geo and address and name and care and all(c in CARE for c in care)):
        raise ValueError(f"Incomplete or unfamiliar page: {url}")

    def optional(key):
        return fields[key].get_text(" ", strip=True) if fields.get(key) else ""

    return dict(
        name=name,
        street=address,
        city=geo[1],
        state=geo[2],
        zip=geo[3],
        care=care,
        phone=optional("phone"),
        admin=optional("administrator"),
        url=url,
    )


def census(fetch=public_page):
    home = fetch(ROOT + "/")
    expected = re.search(r"\bserve\s+(\d+)\s+communities", home.get_text(" ", strip=True), re.I)
    pending, pages, directory, urls = [ROOT + "/communities"], set(), set(), set()
    totals = set()

    def detail_urls(doc):
        return {
            target
            for a in doc.select("a[href]")
            if re.fullmatch(
                re.escape(ROOT) + r"/communities/[\w-]+",
                target := urljoin(ROOT, a["href"]).split("?")[0].split("#")[0].rstrip("/"),
            )
        }

    urls.update(detail_urls(home))
    while pending:
        u = pending.pop()
        page = int(parse_qs(urlsplit(u).query).get("page", ["1"])[0])
        if page in pages:
            continue
        if len(pages) > 100:
            raise ValueError("Directory pagination overflow")
        doc = fetch(u)
        summary = re.search(
            r"Page\s+(\d+)\s+of\s+(\d+)\D+?(\d+)\s+communities listed",
            doc.get_text(" ", strip=True),
            re.I,
        )
        if not summary or int(summary[1]) != page:
            raise ValueError("Directory pagination changed")
        totals.add((int(summary[2]), int(summary[3])))
        pages.add(page)
        directory.update(detail_urls(doc))
        for a in doc.select("a[href]"):
            target = urljoin(u, a["href"])
            if target.startswith(ROOT + "/communities?") and "page" in parse_qs(
                urlsplit(target).query
            ):
                pending.append(target)
    urls |= directory
    if (
        totals != {(len(pages), len(directory))}
        or pages != set(range(1, len(pages) + 1))
        or not expected
        or not directory
        or int(expected[1]) != len(urls)
    ):
        raise ValueError(
            "Coverage check failed. No new decisions. Inspect homepage and directory counts."
        )
    def detail(u):
        row = parse_location(fetch(u), u)
        row["source"] = "Directory" if u in directory else "Home announcement"
        return row

    # Cap concurrency, preserve stable ordering, fail the entire run on a bad page.
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(detail, sorted(urls)))

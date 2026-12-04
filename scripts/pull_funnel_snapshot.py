#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["google-api-python-client>=2.140", "google-auth>=2.30", "google-auth-httplib2>=0.2"]
# ///
"""
Weekly people funnel → marketing/seo-tracking/funnel-snapshots.jsonl (one row per run, append-only).

  uv run scripts/pull_funnel_snapshot.py            # append a row
  uv run scripts/pull_funnel_snapshot.py --print    # print the row, write nothing

Google Analytics over the 28 days ending yesterday, with bot traffic left out and people counted as people:

  flagged_countries    a country with 20+ sessions of which under 5% engaged; everything below excludes them
  people_sessions      sessions: search by engine (medium "organic"), direct, everything else
  template_page_views  views of pages under /templates/, total and per page
  gumroad_clickers     the click_gumroad_outbound event: people and clicks overall, per free / paid / other
                       link (free or paid is read from content/templates/*/index.md) and per link
  clicks_from_posts    the same event on pages under /posts/, per post
  sales                paid_full_price and unique_people from the newest row of gumroad-snapshots.jsonl,
                       and sales_per_template_view_pct

A person who uses two links is one person, so every "people" figure that spans several links or pages comes
from its own report with no link or page dimension. Nothing personal is read or written: Google returns
counts, and a link's query string is dropped before it reaches the row.

Token: ~/kdesk-analytics/google-token.json (setup_seo_oauth.py), read-only Analytics scope. It is refreshed
in memory and the file is left alone. The pure functions take rows that were already fetched, so
tests/test_pull_funnel_snapshot.py feeds canned rows and never reaches Google.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]
OUT = REPO / "marketing/seo-tracking/funnel-snapshots.jsonl"
GUMROAD = REPO / "marketing/seo-tracking/gumroad-snapshots.jsonl"
TEMPLATE_PAGES = REPO / "content/templates"
TOKEN = pathlib.Path.home() / "kdesk-analytics/google-token.json"
SCOPES = ["https://www.googleapis.com/auth/analytics.readonly"]
PROPERTY = "properties/528583005"
PULLED_BY = "scripts/pull_funnel_snapshot.py"

WINDOW_DAYS = 28
FLAG_MIN_SESSIONS = 20                     # fewer than this is too little traffic to call a country bots
FLAG_ENGAGED_UNDER_PCT = 5                 # flagged when engaged sessions / sessions is under this
TEMPLATES_PREFIX = "/templates/"
POSTS_PREFIX = "/posts/"
CLICK_EVENT = "click_gumroad_outbound"     # fired by layouts/partials/extend_head.html
PEOPLE = ["totalUsers", "eventCount"]      # people, clicks
KINDS = ("free", "paid", "other")
_FRONT_MATTER = re.compile(r"---\n(.*?)\n---[ \t]*(?:\n|$)", re.S)
_FIELD = re.compile(r"^(price|buy_url|free_url):[ \t]*(.*?)[ \t]*$", re.M)     # top-level keys only
_SLUG = re.compile(r"gumroad\.com/l/([^/?#\s]+)", re.I)                         # the product permalink


# ---------- pure helpers (tests/test_pull_funnel_snapshot.py) ----------
def window_for(today: dt.date) -> tuple[str, str]:
    """The 28 days ending yesterday, as (start, end) ISO dates."""
    end = today - dt.timedelta(days=1)
    return (end - dt.timedelta(days=WINDOW_DAYS - 1)).isoformat(), end.isoformat()


def flatten(response: dict) -> list[dict]:
    """A runReport response as flat rows: {header name: value}, metrics as integers."""
    dims = [h["name"] for h in response.get("dimensionHeaders", [])]
    mets = [h["name"] for h in response.get("metricHeaders", [])]
    rows = response.get("rows", [])
    if response.get("rowCount", len(rows)) > len(rows):   # a cut-short report would be summed as if whole
        raise ValueError(f"Google Analytics returned {len(rows)} of {response['rowCount']} rows")
    return [{**dict(zip(dims, (v["value"] for v in r.get("dimensionValues", [])))),
             **dict(zip(mets, (int(v["value"]) for v in r.get("metricValues", []))))} for r in rows]


def flag_countries(rows: list[dict]) -> list[dict]:
    """Countries whose traffic is bots: at least 20 sessions and under 5% of them engaged. Biggest first."""
    flagged = [{"country": r["country"], "sessions": r["sessions"], "engaged_sessions": r["engagedSessions"]}
               for r in rows
               if r["sessions"] >= FLAG_MIN_SESSIONS and r["engagedSessions"] * 100 < FLAG_ENGAGED_UNDER_PCT * r["sessions"]]
    return sorted(flagged, key=lambda f: -f["sessions"])


def report_body(window: tuple[str, str], dimensions: list[str], metrics: list[str], where: dict | None = None) -> dict:
    """The runReport request for one cut of the window. `where` is a Data API FilterExpression."""
    body = {"dateRanges": [{"startDate": window[0], "endDate": window[1]}],
            "dimensions": [{"name": d} for d in dimensions],
            "metrics": [{"name": m} for m in metrics],
            "limit": 100000}
    if where:
        body["dimensionFilter"] = where
    return body


def people_sessions(rows: list[dict]) -> dict:
    """Sessions by where they came from. `rows` are sessionSource x sessionMedium, flagged countries already out."""
    search = {"total": 0, "bing": 0, "google": 0, "other": 0}
    out = {"total": 0, "search": search, "direct": 0, "other": 0}
    for r in rows:
        n = r["sessions"]; out["total"] += n
        if r["sessionMedium"] == "organic":
            search["total"] += n
            search[r["sessionSource"] if r["sessionSource"] in ("bing", "google") else "other"] += n
        elif r["sessionMedium"] == "(none)":
            out["direct"] += n
        else:
            out["other"] += n
    return out


def template_page_views(rows: list[dict]) -> dict:
    """Views of pages under /templates/, total and per page (busiest first). `rows` are pagePath x screenPageViews."""
    pages = sorted(((r["pagePath"], r["screenPageViews"]) for r in rows if r["pagePath"].startswith(TEMPLATES_PREFIX)),
                   key=lambda p: (-p[1], p[0]))
    return {"total": sum(n for _, n in pages), "by_page": dict(pages)}


def _slug(url: str | None) -> str | None:
    """The Gumroad product a link points at, however the link was written (host, scheme, query, case)."""
    m = _SLUG.search(url or "")
    return m.group(1).lower() if m else None


def _price(raw: str | None) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0   # a missing price is a free listing


def link_catalog(pages) -> dict[str, str]:
    """{product: "free" | "paid"} from the front matter of content/templates/*/index.md (each page's text).

    A free_url is free; a buy_url is paid only when its page's price is above 0. Free wins a disagreement.
    Front matter is read with two regular expressions because the test environment has no YAML parser.
    """
    free, paid = set(), set()
    for text in pages:
        block = _FRONT_MATTER.match(text)
        fields = {k: v.strip("\"'") for k, v in _FIELD.findall(block.group(1))} if block else {}
        free.add(_slug(fields.get("free_url")))
        (paid if _price(fields.get("price")) > 0 else free).add(_slug(fields.get("buy_url")))
    return {**{s: "paid" for s in paid if s}, **{s: "free" for s in free if s}}


def link_kind(url: str, catalog: dict[str, str]) -> str:
    """free | paid | other for one clicked Gumroad link."""
    return catalog.get(_slug(url), "other")


def links_by_kind(link_rows: list[dict], catalog: dict[str, str]) -> dict[str, list[str]]:
    """{kind: [linkUrl exactly as Google reported it]} for the kinds that were clicked — never an empty list."""
    out: dict[str, list[str]] = {}
    for r in link_rows:
        out.setdefault(link_kind(r["linkUrl"], catalog), []).append(r["linkUrl"])
    return out


def _total(rows: list[dict]) -> tuple[int, int]:
    """(people, clicks) from a report with no dimensions; when nothing matched there is no row at all."""
    return (rows[0]["totalUsers"], rows[0]["eventCount"]) if rows else (0, 0)


def gumroad_clickers(overall: list[dict], link_rows: list[dict], kind_rows: dict[str, list[dict]],
                     catalog: dict[str, str]) -> dict:
    """People and clicks on outbound Gumroad links: overall, per kind (free / paid / other) and per link.

    People cannot be added up across links (one person can use several), so `overall` and each entry of
    `kind_rows` come from their own report with no link dimension; only clicks are summed here.
    """
    people, clicks = _total(overall)
    by_link: dict[str, dict] = {}
    for r in link_rows:
        link = re.split(r"[?#]", r["linkUrl"], maxsplit=1)[0].rstrip("/")   # a query string could carry anything
        entry = by_link.setdefault(link, {"link": link, "kind": link_kind(link, catalog), "people": 0, "clicks": 0})
        entry["people"] += r["totalUsers"]; entry["clicks"] += r["eventCount"]
    out = {"people": people, "clicks": clicks}
    for kind in KINDS:
        links = [e for e in by_link.values() if e["kind"] == kind]
        out[kind] = {"people": _total(kind_rows[kind])[0] if links else 0, "clicks": sum(e["clicks"] for e in links)}
    out["by_link"] = sorted(by_link.values(), key=lambda e: (-e["clicks"], e["link"]))
    return out


def clicks_from_posts(overall: list[dict], post_rows: list[dict]) -> dict:
    """Gumroad clicks made on pages under /posts/. People come from `overall` (a report with no page dimension)."""
    posts = sorted(({"post": r["pagePath"], "people": r["totalUsers"], "clicks": r["eventCount"]}
                    for r in post_rows if r["pagePath"].startswith(POSTS_PREFIX)),
                   key=lambda p: (-p["clicks"], p["post"]))
    return {"people": _total(overall)[0], "clicks": sum(p["clicks"] for p in posts), "by_post": posts}


def sales(gumroad_row: dict | None, template_views: int) -> dict:
    """Full-price sales carried from the newest Gumroad snapshot row, and sales per template-page view."""
    last_28d = (gumroad_row or {}).get("last_28d", {})
    paid = last_28d.get("paid_full_price")
    return {"paid_full_price": paid, "unique_people": last_28d.get("unique_people"),
            "gumroad_pulled_at": (gumroad_row or {}).get("pulled_at"),
            "sales_per_template_view_pct": round(paid / template_views * 100, 1) if paid is not None and template_views else None}


def last_row(path: pathlib.Path) -> dict | None:
    """The newest row of an append-only JSONL file, or None when there is none."""
    lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path.exists() else []
    return json.loads(lines[-1]) if lines else None


def _is(field: str, value: str, match: str = "EXACT") -> dict:
    return {"filter": {"fieldName": field, "stringFilter": {"matchType": match, "value": value}}}


def _one_of(field: str, values: list[str]) -> dict:
    return {"filter": {"fieldName": field, "inListFilter": {"values": values}}}


def _every(*conditions: dict | None) -> dict | None:
    """All of the given filter expressions. A None is dropped, and a single condition is sent bare."""
    kept = [c for c in conditions if c]
    return {"andGroup": {"expressions": kept}} if len(kept) > 1 else (kept[0] if kept else None)


def collect(run, window: tuple[str, str], pages, gumroad_row: dict | None, pulled_at: str) -> dict:
    """The whole snapshot row.

    `run(dimensions, metrics, where)` returns one report's flat rows; main() passes Google Analytics, the
    tests pass canned rows. The first report finds the flagged countries in unfiltered traffic; every later
    report asks Google to leave them out, because people (totalUsers) can only be de-duplicated by Google.
    """
    flagged = flag_countries(run(["country"], ["sessions", "engagedSessions"], None))
    # Google rejects an empty list, so with nothing flagged there is no country condition at all.
    people_only = {"notExpression": _one_of("country", [f["country"] for f in flagged])} if flagged else None
    click = _is("eventName", CLICK_EVENT)
    on_a_post = _is("pagePath", POSTS_PREFIX, "BEGINS_WITH")
    catalog = link_catalog(pages)

    sessions = people_sessions(run(["sessionSource", "sessionMedium"], ["sessions"], people_only))
    views = template_page_views(run(["pagePath"], ["screenPageViews"],
                                    _every(people_only, _is("pagePath", TEMPLATES_PREFIX, "BEGINS_WITH"))))
    overall = run([], PEOPLE, _every(people_only, click))
    link_rows = run(["linkUrl"], PEOPLE, _every(people_only, click))
    kind_rows = {kind: run([], PEOPLE, _every(people_only, click, _one_of("linkUrl", links)))
                 for kind, links in links_by_kind(link_rows, catalog).items()}
    posts = clicks_from_posts(run([], PEOPLE, _every(people_only, click, on_a_post)),
                              run(["pagePath"], PEOPLE, _every(people_only, click, on_a_post)))
    return {"pulled_at": pulled_at, "window_start": window[0], "window_end": window[1],
            "flagged_countries": flagged,
            "people_sessions": sessions,
            "template_page_views": views,
            "gumroad_clickers": gumroad_clickers(overall, link_rows, kind_rows, catalog),
            "clicks_from_posts": posts,
            "sales": sales(gumroad_row, views["total"]),
            "pulled_by": PULLED_BY}


def summary(row: dict) -> str:
    """One line for the weekly job's log."""
    sessions, clickers, pct = row["people_sessions"], row["gumroad_clickers"], row["sales"]["sales_per_template_view_pct"]
    bots = ", ".join(f"{f['country']} {f['sessions']}" for f in row["flagged_countries"]) or "none"
    return (f"Funnel {row['window_start']}..{row['window_end']}: {sessions['total']} people sessions"
            f" (search {sessions['search']['total']}: bing {sessions['search']['bing']}, google {sessions['search']['google']})"
            f" · {row['template_page_views']['total']} template-page views"
            f" · {clickers['people']} people made {clickers['clicks']} clicks to Gumroad ({clickers['paid']['people']} on paid links)"
            f" · sales per view {'n/a' if pct is None else f'{pct}%'} · bots left out: {bots}")


# ---------- API ----------
def _creds():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    if not TOKEN.exists():
        sys.exit(f"No token at {TOKEN}. Run scripts/setup_seo_oauth.py once to mint it.")
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if not creds.valid:
        creds.refresh(Request())   # in memory only: writing it back would narrow the shared file to this scope
    return creds


def pull() -> dict:
    from googleapiclient.discovery import build
    pages = [p.read_text(encoding="utf-8") for p in sorted(TEMPLATE_PAGES.glob("*/index.md"))]
    if not pages:
        sys.exit(f"No template pages under {TEMPLATE_PAGES}: cannot tell free links from paid.")
    ga = build("analyticsdata", "v1beta", credentials=_creds(), cache_discovery=False)
    window = window_for(dt.date.today())

    def run(dimensions, metrics, where=None):
        body = report_body(window, dimensions, metrics, where)
        return flatten(ga.properties().runReport(property=PROPERTY, body=body).execute())

    return collect(run, window, pages, last_row(GUMROAD), dt.datetime.now().astimezone().isoformat(timespec="seconds"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Append the weekly people-funnel row (Google Analytics, bots excluded).")
    parser.add_argument("--print", dest="print_only", action="store_true", help="print the row and write nothing")
    args = parser.parse_args(argv)
    row = pull()
    if args.print_only:
        print(json.dumps(row, indent=2))
        return 0
    with OUT.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    print(f"{summary(row)} → appended {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

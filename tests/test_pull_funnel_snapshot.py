"""Pure parts of scripts/pull_funnel_snapshot.py (weekly row for marketing/seo-tracking/funnel-snapshots.jsonl).

Every test feeds canned rows; nothing here reaches Google.
"""
import datetime as dt
import json

import pytest

import pull_funnel_snapshot as pf


def test_window_is_the_28_days_ending_yesterday():
    assert pf.window_for(dt.date(2026, 12, 3)) == ("2026-11-05", "2026-12-02")


# ---------- Google Analytics response -> flat rows ----------
# Shapes copied from real runReport responses for property 528583005 (2026-12-03).
COUNTRY_RESPONSE = {
    "dimensionHeaders": [{"name": "country"}],
    "metricHeaders": [{"name": "sessions", "type": "TYPE_INTEGER"}, {"name": "engagedSessions", "type": "TYPE_INTEGER"}],
    "rows": [
        {"dimensionValues": [{"value": "United States"}], "metricValues": [{"value": "276"}, {"value": "115"}]},
        {"dimensionValues": [{"value": "Singapore"}], "metricValues": [{"value": "139"}, {"value": "1"}]},
    ],
    "rowCount": 2,
    "metadata": {"currencyCode": "USD", "timeZone": "America/Los_Angeles"},
    "kind": "analyticsData#runReport",
}


def test_flatten_names_each_value_by_its_header_and_makes_metrics_integers():
    assert pf.flatten(COUNTRY_RESPONSE) == [
        {"country": "United States", "sessions": 276, "engagedSessions": 115},
        {"country": "Singapore", "sessions": 139, "engagedSessions": 1},
    ]


def test_flatten_reads_a_report_with_no_dimensions():
    response = {"metricHeaders": [{"name": "totalUsers", "type": "TYPE_INTEGER"}, {"name": "eventCount", "type": "TYPE_INTEGER"}],
                "rows": [{"metricValues": [{"value": "20"}, {"value": "34"}]}], "rowCount": 1,
                "metadata": {"currencyCode": "USD", "timeZone": "America/Los_Angeles"}, "kind": "analyticsData#runReport"}
    assert pf.flatten(response) == [{"totalUsers": 20, "eventCount": 34}]


def test_flatten_returns_no_rows_for_a_report_that_matched_nothing():
    # Google omits rows, rowCount and even the headers when nothing matched.
    assert pf.flatten({"metadata": {"currencyCode": "USD", "timeZone": "America/Los_Angeles"},
                       "kind": "analyticsData#runReport"}) == []


def test_flatten_refuses_a_report_google_cut_short():
    cut_short = dict(COUNTRY_RESPONSE, rowCount=52)   # 52 rows exist, 2 came back
    with pytest.raises(ValueError, match="2 of 52"):
        pf.flatten(cut_short)


# ---------- flagged countries ----------
def country(name, sessions, engaged):
    return {"country": name, "sessions": sessions, "engagedSessions": engaged}


def test_flags_the_countries_whose_traffic_never_engages_and_records_their_sessions():
    rows = [country("United States", 276, 115), country("Singapore", 139, 1), country("China", 63, 0),
            country("Hong Kong", 10, 5), country("(not set)", 6, 0)]
    assert pf.flag_countries(rows) == [
        {"country": "Singapore", "sessions": 139, "engaged_sessions": 1},
        {"country": "China", "sessions": 63, "engaged_sessions": 0},
    ]


@pytest.mark.parametrize("sessions, engaged, flagged", [
    (20, 0, True),      # the smallest country that can be judged
    (19, 0, False),     # under 20 sessions is too few to call a bot, however dead
    (20, 1, False),     # exactly 5% engaged is not "under 5%"
    (100, 4, True),
    (100, 5, False),
    (0, 0, False),      # no division by zero on an empty row
])
def test_flag_needs_20_sessions_and_under_5_percent_engaged(sessions, engaged, flagged):
    assert bool(pf.flag_countries([country("X", sessions, engaged)])) is flagged


def test_flagged_countries_are_listed_biggest_first():
    rows = [country("A", 30, 0), country("B", 90, 0), country("C", 60, 0)]
    assert [f["country"] for f in pf.flag_countries(rows)] == ["B", "C", "A"]


# ---------- the request sent to Google Analytics ----------
WINDOW = ("2026-11-05", "2026-12-02")


def test_report_body_asks_for_the_window_and_far_more_rows_than_the_default_ten():
    assert pf.report_body(WINDOW, ["country"], ["sessions", "engagedSessions"]) == {
        "dateRanges": [{"startDate": "2026-11-05", "endDate": "2026-12-02"}],
        "dimensions": [{"name": "country"}],
        "metrics": [{"name": "sessions"}, {"name": "engagedSessions"}],
        "limit": 100000,
    }


def test_report_body_carries_a_filter_only_when_given_one():
    where = {"filter": {"fieldName": "eventName", "stringFilter": {"matchType": "EXACT", "value": "click_gumroad_outbound"}}}
    assert pf.report_body(WINDOW, [], ["totalUsers"], where)["dimensionFilter"] == where
    assert "dimensionFilter" not in pf.report_body(WINDOW, [], ["totalUsers"])


# ---------- people sessions ----------
def visit(source, medium, sessions):
    return {"sessionSource": source, "sessionMedium": medium, "sessions": sessions}


# The real rows for 2026-11-05..2026-12-02 with Singapore and China excluded.
SESSION_ROWS = [visit("bing", "organic", 162), visit("(direct)", "(none)", 154), visit("google", "organic", 88),
                visit("yahoo", "organic", 7), visit("linkedin.com", "referral", 3), visit("(not set)", "(not set)", 1),
                visit("duckduckgo", "organic", 1), visit("kdeskconsulting.com", "referral", 1),
                visit("perplexity.ai", "ai-assistant", 1)]


def test_people_sessions_split_into_search_by_engine_direct_and_everything_else():
    assert pf.people_sessions(SESSION_ROWS) == {
        "total": 418,
        "search": {"total": 258, "bing": 162, "google": 88, "other": 8},   # other = yahoo 7 + duckduckgo 1
        "direct": 154,
        "other": 6,                                                         # referrals 4, ai-assistant 1, (not set) 1
    }


def test_only_the_organic_medium_counts_as_search():
    rows = [visit("bing", "cpc", 4), visit("cn.bing.com", "referral", 1), visit("google", "organic", 2)]
    assert pf.people_sessions(rows) == {"total": 7, "search": {"total": 2, "bing": 0, "google": 2, "other": 0},
                                        "direct": 0, "other": 5}


def test_people_sessions_with_no_traffic_is_all_zeros():
    assert pf.people_sessions([]) == {"total": 0, "search": {"total": 0, "bing": 0, "google": 0, "other": 0},
                                      "direct": 0, "other": 0}


# ---------- template-page views ----------
def views(path, n):
    return {"pagePath": path, "screenPageViews": n}


TEMPLATE_ROWS = [views("/templates/asc842/", 33), views("/templates/month-end-close/", 37), views("/templates/", 29),
                 views("/templates/fixed-assets/", 22), views("/templates/asc606/", 1), views("/templates/saas-metrics/", 1)]


def test_template_page_views_total_and_per_page_busiest_first():
    got = pf.template_page_views(TEMPLATE_ROWS)
    assert got["total"] == 123
    assert list(got["by_page"].items()) == [
        ("/templates/month-end-close/", 37), ("/templates/asc842/", 33), ("/templates/", 29),
        ("/templates/fixed-assets/", 22), ("/templates/asc606/", 1), ("/templates/saas-metrics/", 1)]


def test_views_of_other_pages_are_not_template_page_views():
    rows = [views("/templates/asc842/", 3), views("/posts/asc-842-journal-entries/", 90), views("/", 40)]
    assert pf.template_page_views(rows) == {"total": 3, "by_page": {"/templates/asc842/": 3}}


# ---------- free or paid, from the site's own front matter ----------
def page(front_matter: str, body: str = "Body copy.\n") -> str:
    return f"---\ntitle: \"A template\"\n{front_matter}tags: [\"x\"]\n---\n\n{body}"


ASC842 = page('price: 249\nbuy_url: "https://kdeskaccounting.gumroad.com/l/phxigq"\n'
              'free_url: "https://kdeskaccounting.gumroad.com/l/gljxc"\n')
MONTH_END = page('price: 0\nbuy_url: "https://kdeskaccounting.gumroad.com/l/month-end-close-checklist"\n'
                 'free_url: "https://kdeskaccounting.gumroad.com/l/month-end-close-checklist"\n')
RSU = page('price: 149\nbuy_url: "https://kdeskaccounting.gumroad.com/l/dqqhk"\nfree_url: "/rsu-tax-calculator/"\n')
NO_PRICE = page('buy_url: "https://kdeskaccounting.gumroad.com/l/unpriced"\n')
CATALOG_PAGES = [ASC842, MONTH_END, RSU, NO_PRICE]


@pytest.mark.parametrize("link, kind", [
    ("https://kdeskaccounting.gumroad.com/l/gljxc", "free"),                       # a free_url
    ("https://kdeskaccounting.gumroad.com/l/phxigq", "paid"),                      # a buy_url priced above 0
    ("https://kdeskaccounting.gumroad.com/l/month-end-close-checklist", "free"),   # a buy_url priced 0
    ("https://kdeskaccounting.gumroad.com/l/unpriced", "free"),                    # a buy_url with no price
    ("https://kdeskaccounting.gumroad.com/l/dqqhk", "paid"),                       # its free_url is not a Gumroad link
    ("https://kdeskaccounting.gumroad.com/l/not-on-the-site", "other"),
    ("https://kdeskaccounting.gumroad.com/", "other"),                             # the storefront, no product
    ("(not set)", "other"),
])
def test_link_kind_follows_the_front_matter(link, kind):
    assert pf.link_kind(link, pf.link_catalog(CATALOG_PAGES)) == kind


@pytest.mark.parametrize("variant", [
    "https://kdeskaccounting.gumroad.com/l/phxigq?wanted=true",
    "https://kdeskaccounting.gumroad.com/l/phxigq/",
    "http://kdeskaccounting.gumroad.com/l/phxigq#buy",
    "https://gumroad.com/l/phxigq",
    "https://KDeskAccounting.gumroad.com/l/PHXIGQ",
])
def test_a_link_is_recognised_however_the_page_wrote_it(variant):
    assert pf.link_kind(variant, pf.link_catalog(CATALOG_PAGES)) == "paid"


def test_a_free_url_stays_free_even_where_another_page_sells_the_same_link():
    sells_it = page('price: 49\nbuy_url: "https://kdeskaccounting.gumroad.com/l/gljxc"\n')
    for pages in ([ASC842, sells_it], [sells_it, ASC842]):
        assert pf.link_kind("https://kdeskaccounting.gumroad.com/l/gljxc", pf.link_catalog(pages)) == "free"


@pytest.mark.parametrize("price_line, kind", [("price: 79\n", "paid"), ('price: "79"\n', "paid"), ("price: 0.00\n", "free"),
                                              ("price:\n", "free")])
def test_price_decides_whether_a_buy_url_is_paid(price_line, kind):
    catalog = pf.link_catalog([page(price_line + 'buy_url: "https://kdeskaccounting.gumroad.com/l/x"\n')])
    assert pf.link_kind("https://kdeskaccounting.gumroad.com/l/x", catalog) == kind


def test_only_the_front_matter_is_read_not_the_body():
    free_page = page('price: 0\nbuy_url: "https://kdeskaccounting.gumroad.com/l/freebie"\n',
                     body='price: 999\nbuy_url: "https://kdeskaccounting.gumroad.com/l/in-the-body"\n')
    catalog = pf.link_catalog([free_page])
    assert pf.link_kind("https://kdeskaccounting.gumroad.com/l/freebie", catalog) == "free"
    assert pf.link_kind("https://kdeskaccounting.gumroad.com/l/in-the-body", catalog) == "other"


# ---------- Gumroad clickers ----------
G = "https://kdeskaccounting.gumroad.com/l/"


def clicked(link, people, clicks):
    return {"linkUrl": link, "totalUsers": people, "eventCount": clicks}


def total(people, clicks):
    return [{"totalUsers": people, "eventCount": clicks}]


# Catalog and rows as they really were for 2026-11-05..2026-12-02.
CATALOG = {"month-end-close-checklist": "free", "gljxc": "free", "fixed-asset-rollforward-free": "free",
           "phxigq": "paid", "fixed-asset-rollforward": "paid", "saas-controller-bundle": "paid"}
LINK_ROWS = [clicked(G + "month-end-close-checklist", 9, 14), clicked(G + "gljxc", 7, 10), clicked(G + "phxigq", 3, 5),
             clicked(G + "fixed-asset-rollforward", 2, 2), clicked(G + "saas-controller-bundle", 2, 2),
             clicked(G + "fixed-asset-rollforward-free", 1, 1)]
KIND_ROWS = {"free": total(17, 25), "paid": total(7, 9)}


def test_overall_people_come_from_the_query_without_the_link_dimension():
    got = pf.gumroad_clickers(total(20, 34), LINK_ROWS, KIND_ROWS, CATALOG)
    assert (got["people"], got["clicks"]) == (20, 34)   # the per-link people add up to 24: four people used two links


def test_free_paid_and_other_each_report_people_and_clicks():
    got = pf.gumroad_clickers(total(20, 34), LINK_ROWS, KIND_ROWS, CATALOG)
    assert got["free"] == {"people": 17, "clicks": 25}
    assert got["paid"] == {"people": 7, "clicks": 9}
    assert got["other"] == {"people": 0, "clicks": 0}


def test_each_link_is_listed_with_its_kind_most_clicked_first():
    got = pf.gumroad_clickers(total(20, 34), LINK_ROWS, KIND_ROWS, CATALOG)
    assert got["by_link"] == [
        {"link": G + "month-end-close-checklist", "kind": "free", "people": 9, "clicks": 14},
        {"link": G + "gljxc", "kind": "free", "people": 7, "clicks": 10},
        {"link": G + "phxigq", "kind": "paid", "people": 3, "clicks": 5},
        {"link": G + "fixed-asset-rollforward", "kind": "paid", "people": 2, "clicks": 2},
        {"link": G + "saas-controller-bundle", "kind": "paid", "people": 2, "clicks": 2},
        {"link": G + "fixed-asset-rollforward-free", "kind": "free", "people": 1, "clicks": 1},
    ]


def test_one_person_using_two_free_links_is_one_free_person():
    links = [clicked(G + "gljxc", 1, 2), clicked(G + "month-end-close-checklist", 1, 1)]
    got = pf.gumroad_clickers(total(1, 3), links, {"free": total(1, 3)}, CATALOG)
    assert got["free"] == {"people": 1, "clicks": 3}


def test_a_link_the_site_does_not_list_counts_as_other():
    links = [clicked("https://kdeskaccounting.gumroad.com/", 2, 3), clicked(G + "gljxc", 1, 1)]
    got = pf.gumroad_clickers(total(3, 4), links, {"other": total(2, 3), "free": total(1, 1)}, CATALOG)
    assert got["other"] == {"people": 2, "clicks": 3}
    assert got["free"] == {"people": 1, "clicks": 1}


def test_no_clicks_at_all_is_zeros_not_an_error():
    assert pf.gumroad_clickers([], [], {}, CATALOG) == {
        "people": 0, "clicks": 0, "free": {"people": 0, "clicks": 0}, "paid": {"people": 0, "clicks": 0},
        "other": {"people": 0, "clicks": 0}, "by_link": []}


def test_a_query_string_never_reaches_the_row_and_its_clicks_join_the_bare_link():
    links = [clicked(G + "gljxc", 2, 3), clicked(G + "gljxc?email=reader@example.com&wanted=true", 1, 1)]
    got = pf.gumroad_clickers(total(3, 4), links, {"free": total(3, 4)}, CATALOG)
    # People here is an upper bound: two spellings of one link cannot be de-duplicated without another query.
    assert got["by_link"] == [{"link": G + "gljxc", "kind": "free", "people": 3, "clicks": 4}]
    assert "@" not in json.dumps(got) and "email" not in json.dumps(got)


def test_links_by_kind_lists_the_links_as_google_reported_them_and_only_kinds_that_were_clicked():
    # These lists become the filter of each kind's own people query; Google refuses an empty list.
    assert pf.links_by_kind(LINK_ROWS, CATALOG) == {
        "free": [G + "month-end-close-checklist", G + "gljxc", G + "fixed-asset-rollforward-free"],
        "paid": [G + "phxigq", G + "fixed-asset-rollforward", G + "saas-controller-bundle"],
    }


# ---------- Gumroad clicks made from posts ----------
def from_page(path, people, clicks):
    return {"pagePath": path, "totalUsers": people, "eventCount": clicks}


POST_ROWS = [from_page("/posts/asc-842-lease-accounting-guide/", 1, 1),
             from_page("/posts/asc-842-amortization-schedule-excel/", 1, 3),
             from_page("/posts/right-of-use-asset-calculation-asc-842/", 1, 1)]


def test_clicks_from_posts_total_and_per_post_most_clicked_first():
    # Two people made these five clicks; the per-post people add up to three because one of them used two posts.
    assert pf.clicks_from_posts(total(2, 5), POST_ROWS) == {
        "people": 2, "clicks": 5,
        "by_post": [
            {"post": "/posts/asc-842-amortization-schedule-excel/", "people": 1, "clicks": 3},
            {"post": "/posts/asc-842-lease-accounting-guide/", "people": 1, "clicks": 1},
            {"post": "/posts/right-of-use-asset-calculation-asc-842/", "people": 1, "clicks": 1},
        ]}


def test_clicks_made_on_other_pages_are_not_clicks_from_posts():
    rows = [from_page("/templates/asc842/", 5, 8), from_page("/", 3, 5), from_page("/posts/a/", 1, 2)]
    assert pf.clicks_from_posts(total(1, 2), rows) == {
        "people": 1, "clicks": 2, "by_post": [{"post": "/posts/a/", "people": 1, "clicks": 2}]}


def test_no_clicks_from_posts_is_zeros():
    assert pf.clicks_from_posts([], []) == {"people": 0, "clicks": 0, "by_post": []}


# ---------- sales, carried from the Gumroad snapshot ----------
GUMROAD_ROW = {"pulled_at": "2026-11-30T08:15-08:00", "source": "Gumroad API v2", "products_listed": 10,
               "all_time": {"download_events": 60, "unique_people": 40, "paid_full_price": 1},
               "last_28d": {"download_events": 15, "unique_people": 12, "paid_transactions": 2, "paid_full_price": 1,
                            "revenue_usd": 249.99},
               "last_7d": {"download_events": 3, "unique_people": 3, "paid_full_price": 0}}


def test_sales_carries_the_28_day_figures_and_when_gumroad_was_read():
    assert pf.sales(GUMROAD_ROW, 121) == {"paid_full_price": 1, "unique_people": 12,
                                          "gumroad_pulled_at": "2026-11-30T08:15-08:00",
                                          "sales_per_template_view_pct": 0.8}       # 1 / 121 = 0.826%


@pytest.mark.parametrize("paid, views, pct", [(3, 123, 2.4), (0, 123, 0.0), (1, 8, 12.5), (2, 0, None)])
def test_sales_per_template_view_is_a_percentage_to_one_decimal_or_null_without_views(paid, views, pct):
    row = {"pulled_at": "2026-11-30T08:15-08:00", "last_28d": {"paid_full_price": paid, "unique_people": 9}}
    assert pf.sales(row, views)["sales_per_template_view_pct"] == pct


def test_sales_without_a_gumroad_snapshot_is_all_null_rather_than_zero():
    assert pf.sales(None, 121) == {"paid_full_price": None, "unique_people": None, "gumroad_pulled_at": None,
                                   "sales_per_template_view_pct": None}


def test_last_row_reads_the_newest_line_of_an_append_only_file(tmp_path):
    path = tmp_path / "gumroad-snapshots.jsonl"
    path.write_text('{"pulled_at": "2026-11-23"}\n{"pulled_at": "2026-11-30"}\n\n', encoding="utf-8")
    assert pf.last_row(path) == {"pulled_at": "2026-11-30"}


def test_last_row_of_a_missing_or_empty_file_is_none(tmp_path):
    (tmp_path / "empty.jsonl").write_text("\n", encoding="utf-8")
    assert pf.last_row(tmp_path / "empty.jsonl") is None
    assert pf.last_row(tmp_path / "never-written.jsonl") is None


# ---------- the whole row, from reports answered out of canned rows ----------
PEOPLE = ["totalUsers", "eventCount"]
NOT_BOTS = {"notExpression": {"filter": {"fieldName": "country", "inListFilter": {"values": ["Singapore", "China"]}}}}
CLICK = {"filter": {"fieldName": "eventName", "stringFilter": {"matchType": "EXACT", "value": "click_gumroad_outbound"}}}


def begins(prefix):
    return {"filter": {"fieldName": "pagePath", "stringFilter": {"matchType": "BEGINS_WITH", "value": prefix}}}


def these(links):
    return {"filter": {"fieldName": "linkUrl", "inListFilter": {"values": links}}}


def every(*expressions):
    return {"andGroup": {"expressions": list(expressions)}}


class Reports:
    """Stands in for Google Analytics: answers exactly the reports listed, and refuses any other."""

    def __init__(self, answers):
        self.answers = {self.key(*request): rows for request, rows in answers}
        self.asked = []

    @staticmethod
    def key(dimensions, metrics, where):
        return tuple(dimensions), tuple(metrics), json.dumps(where, sort_keys=True)

    def __call__(self, dimensions, metrics, where=None):
        self.asked.append((dimensions, metrics, where))
        key = self.key(dimensions, metrics, where)
        assert key in self.answers, f"unexpected report: {dimensions} {metrics} where {json.dumps(where)}"
        return self.answers[key]


COUNTRY_ROWS = [country("United States", 276, 115), country("Singapore", 139, 1), country("China", 63, 0),
                country("Hong Kong", 10, 5)]
FREE_LINKS = [G + "month-end-close-checklist", G + "gljxc", G + "fixed-asset-rollforward-free"]
PAID_LINKS = [G + "phxigq", G + "fixed-asset-rollforward", G + "saas-controller-bundle"]
SITE_PAGES = [ASC842, MONTH_END,
              page(f'price: 79\nbuy_url: "{G}fixed-asset-rollforward"\nfree_url: "{G}fixed-asset-rollforward-free"\n'),
              page(f'price: 599\nbuy_url: "{G}saas-controller-bundle"\nfree_url: "/templates/"\n')]


def real_reports():
    """Every report the script runs, answered with the real figures for 2026-11-05..2026-12-02."""
    return Reports([
        ((["country"], ["sessions", "engagedSessions"], None), COUNTRY_ROWS),
        ((["sessionSource", "sessionMedium"], ["sessions"], NOT_BOTS), SESSION_ROWS),
        ((["pagePath"], ["screenPageViews"], every(NOT_BOTS, begins("/templates/"))), TEMPLATE_ROWS),
        (([], PEOPLE, every(NOT_BOTS, CLICK)), total(20, 34)),
        ((["linkUrl"], PEOPLE, every(NOT_BOTS, CLICK)), LINK_ROWS),
        (([], PEOPLE, every(NOT_BOTS, CLICK, these(FREE_LINKS))), total(17, 25)),
        (([], PEOPLE, every(NOT_BOTS, CLICK, these(PAID_LINKS))), total(7, 9)),
        (([], PEOPLE, every(NOT_BOTS, CLICK, begins("/posts/"))), total(2, 5)),
        ((["pagePath"], PEOPLE, every(NOT_BOTS, CLICK, begins("/posts/"))), POST_ROWS),
    ])


def test_collect_builds_the_whole_row():
    row = pf.collect(real_reports(), WINDOW, SITE_PAGES, GUMROAD_ROW, pulled_at="2026-12-03T19:00:00-08:00")
    assert row == {
        "pulled_at": "2026-12-03T19:00:00-08:00",
        "window_start": "2026-11-05",
        "window_end": "2026-12-02",
        "flagged_countries": [{"country": "Singapore", "sessions": 139, "engaged_sessions": 1},
                              {"country": "China", "sessions": 63, "engaged_sessions": 0}],
        "people_sessions": {"total": 418, "search": {"total": 258, "bing": 162, "google": 88, "other": 8},
                            "direct": 154, "other": 6},
        "template_page_views": {"total": 123, "by_page": {
            "/templates/month-end-close/": 37, "/templates/asc842/": 33, "/templates/": 29,
            "/templates/fixed-assets/": 22, "/templates/asc606/": 1, "/templates/saas-metrics/": 1}},
        "gumroad_clickers": {
            "people": 20, "clicks": 34,
            "free": {"people": 17, "clicks": 25}, "paid": {"people": 7, "clicks": 9}, "other": {"people": 0, "clicks": 0},
            "by_link": [
                {"link": G + "month-end-close-checklist", "kind": "free", "people": 9, "clicks": 14},
                {"link": G + "gljxc", "kind": "free", "people": 7, "clicks": 10},
                {"link": G + "phxigq", "kind": "paid", "people": 3, "clicks": 5},
                {"link": G + "fixed-asset-rollforward", "kind": "paid", "people": 2, "clicks": 2},
                {"link": G + "saas-controller-bundle", "kind": "paid", "people": 2, "clicks": 2},
                {"link": G + "fixed-asset-rollforward-free", "kind": "free", "people": 1, "clicks": 1}]},
        "clicks_from_posts": {"people": 2, "clicks": 5, "by_post": [
            {"post": "/posts/asc-842-amortization-schedule-excel/", "people": 1, "clicks": 3},
            {"post": "/posts/asc-842-lease-accounting-guide/", "people": 1, "clicks": 1},
            {"post": "/posts/right-of-use-asset-calculation-asc-842/", "people": 1, "clicks": 1}]},
        "sales": {"paid_full_price": 1, "unique_people": 12, "gumroad_pulled_at": "2026-11-30T08:15-08:00",
                  "sales_per_template_view_pct": 0.8},
        "pulled_by": "scripts/pull_funnel_snapshot.py",
    }


def test_every_count_after_the_country_report_leaves_the_flagged_countries_out():
    reports = real_reports()
    pf.collect(reports, WINDOW, SITE_PAGES, GUMROAD_ROW, pulled_at="2026-12-03T19:00:00-08:00")
    (_, _, first_where), *later = reports.asked
    assert first_where is None                      # the bots can only be found in unfiltered traffic
    assert len(later) == 8
    for _, _, where in later:
        assert where == NOT_BOTS or where["andGroup"]["expressions"][0] == NOT_BOTS


def test_with_no_country_flagged_no_report_filters_on_country():
    asked = []

    def run(dimensions, metrics, where=None):
        asked.append(where)
        return {("country",): [country("United States", 276, 115), country("Hong Kong", 10, 5)],
                ("sessionSource", "sessionMedium"): [visit("bing", "organic", 5)],
                ("pagePath",): [], ("linkUrl",): [], (): []}[tuple(dimensions)]

    row = pf.collect(run, WINDOW, SITE_PAGES, GUMROAD_ROW, pulled_at="2026-12-03T19:00:00-08:00")
    assert row["flagged_countries"] == [] and row["people_sessions"]["total"] == 5
    assert "country" not in json.dumps(asked)       # Google rejects an empty country list, so none is sent
    assert asked[1] is None                         # sessions: nothing to filter at all
    assert asked[2] == begins("/templates/")        # one condition is sent bare, not as a group of one


# ---------- writing the row ----------
@pytest.fixture
def pulled(tmp_path, monkeypatch):
    """main() with Google Analytics replaced by the canned row, writing under tmp_path."""
    row = pf.collect(real_reports(), WINDOW, SITE_PAGES, GUMROAD_ROW, pulled_at="2026-12-03T19:00:00-08:00")
    out = tmp_path / "funnel-snapshots.jsonl"
    monkeypatch.setattr(pf, "OUT", out)
    monkeypatch.setattr(pf, "pull", lambda: row)
    return row, out


def test_print_shows_the_row_and_writes_nothing(pulled, capsys):
    row, out = pulled
    assert pf.main(["--print"]) == 0
    assert json.loads(capsys.readouterr().out) == row
    assert not out.exists()


def test_a_plain_run_appends_one_row_and_keeps_the_earlier_ones(pulled, capsys):
    row, out = pulled
    out.write_text('{"pulled_at": "2026-11-30T08:15:00-08:00"}\n', encoding="utf-8")
    assert pf.main([]) == 0
    lines = out.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [{"pulled_at": "2026-11-30T08:15:00-08:00"}, row]


def test_a_plain_run_reports_one_line_the_weekly_job_can_grep_for(pulled, capsys):
    pf.main([])
    said = capsys.readouterr().out.splitlines()
    assert len(said) == 1 and said[0].startswith("Funnel ")
    for figure in ("418 people sessions", "123 template-page views", "20 people", "34 clicks", "funnel-snapshots.jsonl"):
        assert figure in said[0], figure


def test_the_sites_real_template_pages_yield_both_free_and_paid_products():
    # Guards the front-matter reader against the pages it actually reads: if their format moved on and
    # nothing parsed, every click would quietly be filed under "other".
    pages = [p.read_text(encoding="utf-8") for p in sorted(pf.TEMPLATE_PAGES.glob("*/index.md"))]
    kinds = set(pf.link_catalog(pages).values())
    assert pages and kinds == {"free", "paid"}

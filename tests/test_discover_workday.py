import json
import pytest
from jobfinder.discover import workday

ROBOTS = """User-agent: *
Allow: /External_Career_Site/
Disallow: /refreshFacet/
Sitemap: https://salesforce.wd12.myworkdayjobs.com/External_Career_Site/siteMap.xml
Sitemap: https://salesforce.wd12.myworkdayjobs.com/Futureforce/siteMap.xml
"""

PAYLOAD = {
    "total": 2,
    "jobPostings": [
        {"title": "Software Engineer", "externalPath": "/job/IN-Bengaluru/SWE_REF1",
         "locationsText": "IN - Bengaluru, India", "postedOn": "Posted Today",
         "bulletFields": ["REF1"]},
        {"title": "Senior Software Engineer", "externalPath": "/job/x/Sr_REF2",
         "locationsText": "Bangalore", "postedOn": "Posted 2 Days Ago",
         "bulletFields": ["REF2"]},
    ],
}


@pytest.mark.parametrize("response", [None, "invalid", "{}", '{"jobPostings":[{"bulletFields":1,"title":"Bad"}]}'])
def test_configured_board_preserves_first_page_on_later_failure(monkeypatch, response):
    def post(url, body):
        if json.loads(body)["offset"]:
            if response is not None:
                return response
            raise TimeoutError()
        return json.dumps(dict(PAYLOAD, total=25))
    monkeypatch.setattr(workday, "_post", post)
    monkeypatch.setattr(workday, "PAGE_DELAY", 0)
    with pytest.raises(workday.SearchError) as error:
        workday.jobs("example", "wd3", "Careers", "Example", configured_board=True)
    assert [p.title for p in error.value.postings] == ["Software Engineer", "Senior Software Engineer"]


def test_tenant_sites_reads_sitemap_lines(monkeypatch):
    monkeypatch.setattr(workday, "fetch", lambda url, **kw: ROBOTS)
    assert workday.tenant_sites("salesforce", "wd12") == [
        "External_Career_Site", "Futureforce"]


def test_jobs_builds_absolute_urls_and_resolves_relative_dates(monkeypatch):
    monkeypatch.setattr(workday, "_post",
                        lambda url, body: json.dumps(PAYLOAD))
    out = workday.jobs("salesforce", "wd12", "External_Career_Site",
                       "Salesforce", today="2026-09-27")
    assert len(out) == 2
    assert out[0].url == ("https://salesforce.wd12.myworkdayjobs.com"
                          "/External_Career_Site/job/IN-Bengaluru/SWE_REF1")
    assert out[0].posted_at == "2026-09-27"          # "Posted Today"
    assert out[1].posted_at == "2026-09-25"          # "Posted 2 Days Ago"
    assert out[0].source == "workday:salesforce"


def test_422_is_a_miss_not_an_error(monkeypatch):
    def boom(url, body):
        raise workday.TenantMiss(422)
    monkeypatch.setattr(workday, "_post", boom)
    assert workday.jobs("nope", "wd5", "Nope", "Nope") == []
    with pytest.raises(workday.SearchError, match="HTTP 422"):
        workday.jobs("visa", "wd5", "Visa", "Visa", configured_board=True)


def test_empty_payload_is_no_data_not_a_silent_success(monkeypatch):
    # Review Focus #4: an ATS answering 200 with nothing must not read as a
    # healthy empty board, because that silently shrinks coverage.
    monkeypatch.setattr(workday, "_post", lambda url, body: json.dumps({}))
    with pytest.raises(workday.BoardError):
        workday.jobs("visa", "wd5", "Visa", "Visa")


# ---------------------------------------------------------------------------
# Additional coverage for behaviours Task 1 Step 3 specifies but the plan's own
# tests do not exercise. Each one is a stated requirement, not a new one.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("relative,expected", [
    ("Posted Today", "2026-09-27"),
    ("Posted Yesterday", "2026-09-26"),
    ("Posted 2 Days Ago", "2026-09-25"),
    ("Posted 30+ Days Ago", "2026-08-28"),
    ("Posted 1 Day Ago", "2026-09-26"),
    ("", ""),
    ("Reposted last quarter", ""),
])
def test_resolve_posted_covers_every_documented_form(relative, expected):
    assert workday._resolve_posted(relative, "2026-09-27") == expected


def test_tenant_sites_on_a_shard_that_holds_no_tenant_is_empty_not_an_error(
        monkeypatch):
    # The shard sweep is nine misses to one hit by design, so a failure to
    # reach a shard must not abort the sweep.
    def boom(url, **kw):
        raise RuntimeError("HTTP 404")
    monkeypatch.setattr(workday, "fetch", boom)
    assert workday.tenant_sites("salesforce", "wd1") == []


def test_a_present_but_empty_job_list_is_a_genuine_empty_board(monkeypatch):
    # The distinction that matters: no `jobPostings` key at all is an error
    # (above), but the key present and empty with total 0 is a real answer.
    monkeypatch.setattr(workday, "_post",
                        lambda url, body: json.dumps({"total": 0,
                                                      "jobPostings": []}))
    assert workday.jobs("visa", "wd5", "Visa", "Visa") == []


class _Response:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


@pytest.mark.parametrize("status", [422, 406])
def test_post_maps_a_bad_tenant_status_to_a_miss(status, monkeypatch):
    # Workday answers 422 for an unknown tenant or site, and 406 where wildcard
    # DNS catches the name. Neither is 404 and neither is a failure. The plan's
    # own tests patch _post, so without this nothing checks the real mapping.
    import requests
    monkeypatch.setattr(requests, "post", lambda url, **kw: _Response(status))
    with pytest.raises(workday.TenantMiss) as exc:
        workday._post("https://nope.wd5.myworkdayjobs.com/x", "{}")
    assert exc.value.status == status


@pytest.mark.parametrize("status", [401, 403, 500, 503])
def test_post_maps_any_other_http_error_to_a_board_error(status, monkeypatch):
    import requests
    monkeypatch.setattr(requests, "post", lambda url, **kw: _Response(status))
    with pytest.raises(workday.BoardError):
        workday._post("https://visa.wd5.myworkdayjobs.com/x", "{}")


def test_post_sends_a_json_body_with_the_configured_user_agent(monkeypatch):
    import requests
    from jobfinder import config
    seen = {}

    def fake_post(url, **kw):
        seen.update(kw)
        return _Response(200, '{"total": 0, "jobPostings": []}')

    monkeypatch.setattr(requests, "post", fake_post)
    workday._post("https://visa.wd5.myworkdayjobs.com/x", '{"appliedFacets": {}}')
    assert seen["headers"]["Content-Type"] == "application/json"
    assert seen["headers"]["User-Agent"] == config.USER_AGENT
    assert seen["data"] == b'{"appliedFacets": {}}'


def test_jobs_posts_the_verified_path_and_body_shape(monkeypatch):
    seen = {}

    def fake_post(url, body):
        seen["url"] = url
        seen["body"] = json.loads(body)
        return json.dumps(PAYLOAD)

    monkeypatch.setattr(workday, "_post", fake_post)
    workday.jobs("visa", "wd5", "Visa", "Visa", "Bangalore engineer",
                 today="2026-09-27")
    assert seen["url"] == ("https://visa.wd5.myworkdayjobs.com"
                           "/wday/cxs/visa/Visa/jobs")
    assert seen["body"] == {"appliedFacets": {}, "limit": 20, "offset": 0,
                            "searchText": "Bangalore engineer"}


def test_the_list_payload_carries_no_description(monkeypatch):
    # Not an oversight: Workday's list endpoint returns none, so the eligibility
    # gate must see an empty qualifications block and route to human review
    # rather than read an invented one.
    monkeypatch.setattr(workday, "_post", lambda url, body: json.dumps(PAYLOAD))
    out = workday.jobs("visa", "wd5", "Visa", "Visa", today="2026-09-27")
    assert [j.description for j in out] == ["", ""]
    assert out[1].location == "Bangalore"


def test_workday_id_only_placeholders_count_for_pagination_but_not_as_jobs(monkeypatch):
    listing = {"title": "SWE", "externalPath": "/job/Bangalore/SWE_1"}
    placeholder = {"bulletFields": ["12345"]}
    responses = iter([{"total": 21, "jobPostings": [placeholder] * 20},
                      {"total": 0, "jobPostings": [listing]}])
    monkeypatch.setattr(workday.time, "sleep", lambda _: None)
    monkeypatch.setattr(workday, "_post", lambda *_: json.dumps(next(responses)))
    [job] = workday.jobs("philips", "wd3", "jobs-and-careers", "Philips")
    assert job.url.endswith("/job/Bangalore/SWE_1")
    responses = iter([{"total": 1, "jobPostings": [placeholder]}])
    with pytest.raises(workday.BoardError, match="only placeholders"):
        workday.jobs("philips", "wd3", "jobs-and-careers", "Philips")


def test_pagination_walks_offsets_until_total_is_reached(monkeypatch):
    pages, calls = [], []

    def page(n):
        return {"total": 25, "jobPostings": [
            {"title": f"SWE {i}", "externalPath": f"/job/{i}",
             "locationsText": "Bengaluru", "postedOn": "Posted Today"}
            for i in range(n)]}

    pages.extend([json.dumps(page(20)), json.dumps(page(5))])

    def fake_post(url, body):
        calls.append(json.loads(body)["offset"])
        return pages[len(calls) - 1]

    monkeypatch.setattr(workday, "_post", fake_post)
    monkeypatch.setattr(workday.time, "sleep", lambda s: None)
    out = workday.jobs("salesforce", "wd12", "External_Career_Site", "Salesforce",
                       today="2026-09-27")
    assert calls == [0, 20]
    assert len(out) == 25


def test_pagination_has_a_hard_stop(monkeypatch):
    # A board that never satisfies its own `total` must not loop forever
    # against a third party.
    calls = []

    def fake_post(url, body):
        calls.append(json.loads(body)["offset"])
        return json.dumps({"total": 10000, "jobPostings": [
            {"title": "SWE", "externalPath": "/job/x",
             "locationsText": "Bengaluru", "postedOn": "Posted Today"}] * 20})

    monkeypatch.setattr(workday, "_post", fake_post)
    monkeypatch.setattr(workday.time, "sleep", lambda s: None)
    workday.jobs("salesforce", "wd12", "External_Career_Site", "Salesforce")
    assert max(calls) <= workday.MAX_OFFSET
    assert len(calls) == 11          # offsets 0..200 inclusive, then stop


def test_a_miss_partway_through_pagination_keeps_the_earlier_pages(monkeypatch):
    calls = []

    def fake_post(url, body):
        calls.append(json.loads(body)["offset"])
        if len(calls) > 1:
            raise workday.TenantMiss(422)
        return json.dumps({"total": 40, "jobPostings": [
            {"title": "SWE", "externalPath": "/job/x",
             "locationsText": "Bengaluru", "postedOn": "Posted Today"}] * 20})

    monkeypatch.setattr(workday, "_post", fake_post)
    monkeypatch.setattr(workday.time, "sleep", lambda s: None)
    assert len(workday.jobs("visa", "wd5", "Visa", "Visa")) == 20


def test_seeds_carry_the_five_verified_tenants():
    assert ("visa", "wd5", "Visa", "Visa") in workday.SEEDS
    assert ("salesforce", "wd12", "External_Career_Site",
            "Salesforce") in workday.SEEDS
    assert len(workday.SEEDS) == 5
    for tenant, shard, site, company in workday.SEEDS:
        assert shard in workday.SHARDS
        assert tenant and site and company


class TestTotalIsOnlyReportedOnTheFirstPage:
    """Measured live against Salesforce, searchText "Bangalore":
        offset 0 -> total 88     offset 20/40/60 -> total 0
    Re-reading `total` per page made every Workday search stop at 40 - five
    different tenant searches all returned exactly 40."""

    @staticmethod
    def _pages(real_total, page_size=20):
        """Workday's real shape: total on page one, 0 on every page after."""
        def fake_post(url, body):
            offset = json.loads(body)["offset"]
            remaining = max(0, real_total - offset)
            page = [{"title": f"Software Engineer {offset + i}",
                     "externalPath": f"/job/IN-Bengaluru/SWE_{offset + i}",
                     "locationsText": "IN - Bengaluru, India",
                     "postedOn": "Posted Today",
                     "bulletFields": [f"REF{offset + i}"]}
                    for i in range(min(page_size, remaining))]
            return json.dumps({"total": real_total if offset == 0 else 0,
                               "jobPostings": page})
        return fake_post

    def test_every_page_is_read_when_later_pages_report_zero(self,
                                                              monkeypatch):
        monkeypatch.setattr(workday, "_post", self._pages(88))
        monkeypatch.setattr(workday.time, "sleep", lambda s: None)
        out = workday.jobs("salesforce", "wd12", "External_Career_Site",
                           "Salesforce", "Bangalore")
        assert len(out) == 88

    def test_it_stops_at_the_first_page_total(self, monkeypatch):
        """No extra request once the first page's total is reached."""
        calls = []
        inner = self._pages(30)

        def counting(url, body):
            calls.append(json.loads(body)["offset"])
            return inner(url, body)

        monkeypatch.setattr(workday, "_post", counting)
        monkeypatch.setattr(workday.time, "sleep", lambda s: None)
        assert len(workday.jobs("visa", "wd5", "Visa", "Visa", "x")) == 30
        assert calls == [0, 20]

    def test_the_hard_stop_still_bounds_a_huge_board(self, monkeypatch):
        """A board that never runs out still ends - the stop is on offset."""
        monkeypatch.setattr(workday, "_post", self._pages(10_000))
        monkeypatch.setattr(workday.time, "sleep", lambda s: None)
        out = workday.jobs("big", "wd1", "Site", "Big", "x")
        assert len(out) <= workday.MAX_OFFSET + workday.PAGE_LIMIT

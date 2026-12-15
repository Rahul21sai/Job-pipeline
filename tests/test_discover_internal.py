import json
import pytest
from jobfinder import config
from jobfinder.discover import internal_boards as ib

AMAZON = {"hits": 1, "jobs": [{
    "title": "Software Development Engineer", "location": "IN, KA, Bengaluru",
    "job_path": "/en/jobs/3001/sde", "posted_date": "September 18, 2026",
    "basic_qualifications": "1+ years of non-internship professional software "
                            "development experience",
    "preferred_qualifications": "", "description": "Build things."}]}

# A trimmed real response from POST https://jobs.apple.com/api/v1/search,
# captured 2026-09-28. Trimmed how: 2 of 20 records kept, `jobSummary` cut to
# one sentence, and the `talentLimitDetails` / `talentRolesInfoById` siblings of
# `searchResults` dropped. Everything else is verbatim from the wire — in
# particular the `res` envelope, which is what broke this adapter, and the
# `postingDate` / `postDateInGMT` / `reqId` fields.
#
# The previous fixture here put `searchResults` at the top level, which is where
# the research notes said it lived. It matched the adapter, so it passed, while
# the live call raised BoardError on every run.
APPLE = {"res": {
    "searchResults": [
        {
            "id": "200686019-0321",
            "jobSummary": "People at Apple don't just build products - they "
                          "craft the kind of experience that has revolutionised "
                          "entire industries.",
            "locations": [{
                "postLocationId": "postLocation-BGS",
                "city": "",
                "stateProvince": "",
                "countryName": "India",
                "metro": "",
                "region": "",
                "name": "Bengaluru",
                "countryID": "iso-country-IND",
                "level": 5,
            }],
            "positionId": "200686019",
            "postingDate": "27 Sept 2026",
            "postingTitle": "Senior Cloud Software Engineer, Find My",
            "localeInfo": {"languageCode": "en_US", "dateFormat": "MMM D, YYYY",
                           "defaultLocaleCode": "en-in"},
            "postDateInGMT": "2026-09-27T07:21:07.801Z",
            "transformedPostingTitle": "senior-cloud-software-engineer-find-my",
            "reqId": "200686019-0321",
            "managedPipelineRole": False,
            "standardWeeklyHours": 40,
            "team": {"teamName": "Machine Learning and AI",
                     "teamID": "teamsAndSubTeams-MLAI", "teamCode": "MLAI"},
            "type": "PIPE",
            "homeOffice": False,
            "jobPositionId": "PIPE-200686019",
            "isMultiLocation": False,
            "postExternal": True,
        },
        {
            "id": "PIPE-200314122",
            "jobSummary": "As a Technical Specialist, you offer technical "
                          "support and skilled troubleshooting for all "
                          "customers.",
            "locations": [{
                "postLocationId": "postLocation-INDC",
                "city": "",
                "stateProvince": "",
                "countryName": "India",
                "metro": "",
                "region": "",
                "name": "India",
                "countryID": "iso-country-IND",
                "level": 1,
            }],
            "positionId": "200314122",
            "postingDate": "27 Sept 2026",
            "postingTitle": "IN-Technical Specialist",
            "postDateInGMT": "2026-09-27T20:00:36.200389163Z",
            "transformedPostingTitle": "in-technical-specialist",
            "reqId": "PIPE-200314122",
            "managedPipelineRole": True,
            "type": "PIPE",
            "isMultiLocation": False,
            "postExternal": True,
        },
    ],
    "totalRecords": 160,
}}

ATLASSIAN = [
    {"title": "Backend Software Engineer II", "locations": "Bengaluru, India",
     "apply_url": "https://atlassian.com/apply/1", "id": "1"},
    {"title": "Backend Software Engineer II", "locations": "Sydney, Australia",
     "apply_url": "https://atlassian.com/apply/2", "id": "2"},
]

AMD = {"totalCount": 1, "jobs": [{"data": {
    "title": "Software Development Engineer", "city": "Bangalore",
    "state": "Karnataka", "country": "India", "req_id": "AMD1",
    "apply_url": "https://careers.amd.com/job/AMD1",
    "description": "Firmware work."}}]}


def _stub_apple(monkeypatch, payload=APPLE):
    """Replace the POST seam, returning what the adapter sent."""
    sent = {}

    def fake_post(url, body, headers=None):
        sent["url"] = url
        sent["body"] = json.loads(body)
        sent["headers"] = headers or {}
        return payload if isinstance(payload, str) else json.dumps(payload)

    monkeypatch.setattr(ib, "_post", fake_post)
    return sent


def test_amazon_keeps_qualifications_in_description(monkeypatch):
    monkeypatch.setattr(ib, "fetch", lambda url, **kw: json.dumps(AMAZON))
    out = ib.amazon("software development engineer")
    assert len(out) == 1
    # The eligibility gate reads the qualifications block, so it must survive.
    assert "1+ years" in out[0].description
    assert out[0].url == "https://www.amazon.jobs/en/jobs/3001/sde"
    assert out[0].source == "amazon"


# ---------------------------------------------------------------------------
# Apple. Two separate live failures, both invisible to a hand-written fixture.
# ---------------------------------------------------------------------------

def test_apple_reads_search_results_from_the_res_envelope(monkeypatch):
    # THE bug. Apple now wraps the whole result in a top-level `res` object, so
    # `payload["searchResults"]` is absent and the adapter raised BoardError on
    # a healthy 200 carrying 160 India records.
    _stub_apple(monkeypatch)
    out = ib.apple("software engineer")
    assert len(out) == 2
    assert out[0].title == "Senior Cloud Software Engineer, Find My"
    assert out[0].source == "apple"
    assert out[0].company == "Apple"
    assert out[0].url == "https://jobs.apple.com/en-in/details/200686019"


def test_apple_still_reads_a_top_level_search_results(monkeypatch):
    # Apple moved this key once already; both scopes are accepted so a revert
    # does not need a code change.
    _stub_apple(monkeypatch, {"searchResults": APPLE["res"]["searchResults"],
                              "totalRecords": 160})
    assert len(ib.apple("software engineer")) == 2


def test_apple_location_filter_uses_the_key_apple_still_honours(monkeypatch):
    # `postingpostLocation` is silently ignored: a request carrying it comes
    # back with the unfiltered worldwide total (5,462) and Saudi and Japanese
    # requisitions on page 1. Both spellings answer HTTP 200, so nothing but the
    # returned location names shows which one the server used.
    sent = _stub_apple(monkeypatch)
    ib.apple("software engineer")
    assert sent["body"]["filters"] == {"locations": ["postLocation-INDC"]}
    assert "postingpostLocation" not in sent["body"]["filters"]


def test_apple_request_body_always_carries_format_key(monkeypatch):
    sent = _stub_apple(monkeypatch)
    ib.apple("software engineer")
    # Omitting `format` makes Apple return 0 results with HTTP 200 - a silent
    # empty success that looks like "no jobs in India". Still true as of
    # 2026-09-28: 160 records with it, totalRecords 0 without.
    assert "format" in sent["body"] and sent["body"]["format"]
    assert sent["body"]["format"]["longDate"] == "MMMM D, YYYY"


def test_apple_sends_the_referer(monkeypatch):
    sent = _stub_apple(monkeypatch)
    ib.apple("software engineer")
    assert sent["url"] == "https://jobs.apple.com/api/v1/search"
    assert sent["headers"]["Referer"] == "https://jobs.apple.com/en-in/search"


def test_post_merges_the_configured_user_agent(monkeypatch):
    # The User-Agent, Accept and Content-Type are added by `_post`, which is the
    # seam every other Apple test replaces - so this one goes a layer lower and
    # stubs `requests.post` instead, leaving the real `_post` in place.
    captured = {}

    class _Response:
        text = "{}"

        def raise_for_status(self):
            return None

    def fake_requests_post(url, data=None, timeout=None, headers=None):
        captured.update(headers or {})
        return _Response()

    monkeypatch.setattr("requests.post", fake_requests_post)
    ib._post("https://example.invalid", "{}", headers={"Referer": "x"})
    assert captured["User-Agent"] == config.USER_AGENT
    assert captured["Accept"] == "application/json"
    assert captured["Content-Type"] == "application/json"
    # A caller-supplied header must survive the merge, not be overwritten by it.
    assert captured["Referer"] == "x"


def test_apple_posting_date_is_iso(monkeypatch):
    # `postDateInGMT` is preferred over `postingDate` ("27 Sept 2026"), because
    # the latter is rendered through the `format` block and would change shape
    # if that block were ever tuned.
    _stub_apple(monkeypatch)
    out = ib.apple("software engineer")
    assert [job.posted_at for job in out] == ["2026-09-27", "2026-09-27"]


def test_apple_posting_date_falls_back_to_the_rendered_date(monkeypatch):
    results = [dict(APPLE["res"]["searchResults"][0])]
    results[0].pop("postDateInGMT")
    _stub_apple(monkeypatch, {"res": {"searchResults": results}})
    assert ib.apple("software engineer")[0].posted_at == "2026-09-27"


def test_apple_req_id_prefers_req_id_over_position_id(monkeypatch):
    # "200686019-0321" is what a referrer gets asked for; "200686019" is just
    # the URL segment.
    _stub_apple(monkeypatch)
    out = ib.apple("software engineer")
    assert [job.req_id for job in out] == ["200686019-0321", "PIPE-200314122"]


def test_apple_location_joins_city_and_country(monkeypatch):
    # Live entries split the two, and only country-level entries have them
    # equal - so a city posting must not reach the India filter as a bare
    # "Bengaluru", and a country posting must not become "India, India".
    _stub_apple(monkeypatch)
    out = ib.apple("software engineer")
    assert [job.location for job in out] == ["Bengaluru, India", "India"]


def test_apple_missing_search_results_raises(monkeypatch):
    # Review Focus #4 for Apple, which the parametrized case below cannot cover
    # because Apple goes through `_post`, not `fetch`. Step 3 requires *every*
    # fetcher to raise when its expected key is absent, and Apple is the one
    # board where a 200 with no results is a known silent failure.
    _stub_apple(monkeypatch, "{}")
    with pytest.raises(ib.BoardError):
        ib.apple("software engineer")


def test_apple_res_envelope_without_search_results_raises(monkeypatch):
    # The envelope arriving without the array is the same hazard as no
    # envelope: it must not read as "Apple has no India roles".
    _stub_apple(monkeypatch, {"res": {"totalRecords": 0}})
    with pytest.raises(ib.BoardError):
        ib.apple("software engineer")


def test_apple_empty_search_results_is_a_genuine_no_match(monkeypatch):
    # With `format` always sent, the only way to reach an empty array is a
    # query that matched nothing - measured against a nonsense query, which
    # returns totalRecords 0. That is a real zero, not a broken request.
    _stub_apple(monkeypatch, {"res": {"searchResults": [], "totalRecords": 0}})
    assert ib.apple("zzqqxxnonexistentrole9999") == []


# ---------------------------------------------------------------------------
# The other two boards.
# ---------------------------------------------------------------------------

def test_atlassian_current_portal_shape_keeps_review_links_and_role_text(monkeypatch):
    url = "https://careers-apac-atlassian.icims.com/jobs/11/example/job"
    row = {"id": 11, "title": "Engineer", "locations": ["Bengaluru", "Remote - India"],
           "type": "Full-Time", "applyUrl": url + "?mode=apply",
           "portalJobPost": {"portalUrl": url, "updatedDate": "2026-12-11 02:13 AM"},
           "overview": "<p>Team</p>", "responsibilities": "<b>Build</b>",
           "qualifications": "<p>One year</p>"}
    monkeypatch.setattr(ib, "_json", lambda _: [row])
    [listing] = ib.atlassian()
    assert listing.url == url and listing.board_posting_id == "11"
    assert listing.description == "Team\n\nBuild\n\nOne year"
    assert listing.posted_at == ""
    assert listing.employment_type == "Full-Time"
    del row["portalJobPost"]
    assert ib.atlassian()[0].url == row["applyUrl"]
    del row["applyUrl"]
    with pytest.raises(ib.BoardError, match="no posting"):
        ib.atlassian()


def test_atlassian_filters_to_india(monkeypatch):
    monkeypatch.setattr(ib, "fetch", lambda url, **kw: json.dumps(ATLASSIAN))
    out = ib.atlassian()
    assert [j.location for j in out] == ["Bengaluru, India"]


def test_atlassian_catalog_keeps_full_response_in_one_request(monkeypatch):
    requested = []

    def fetch(url, **options):
        requested.append(url)
        return json.dumps(ATLASSIAN)

    monkeypatch.setattr(ib, "fetch", fetch)
    listings = ib.atlassian(include_catalog=True)
    assert requested == [ib.ATLASSIAN_URL]
    assert [(j.location, j.catalog_only) for j in listings] == [
        ("Bengaluru, India", False), ("Sydney, Australia", True)]


def test_amd_unwraps_nested_data_key(monkeypatch):
    monkeypatch.setattr(ib, "fetch", lambda url, **kw: json.dumps(AMD))
    monkeypatch.setattr(ib.time, "sleep", lambda s: None)
    out = ib.amd("software engineer")
    assert out[0].title == "Software Development Engineer"
    assert "Bangalore" in out[0].location


@pytest.mark.parametrize("fn,payload", [
    (ib.amazon, {}), (ib.atlassian, {}), (ib.amd, {}),
])
def test_missing_expected_key_raises_rather_than_returning_empty(
        fn, payload, monkeypatch):
    # Review Focus #4.
    monkeypatch.setattr(ib, "fetch", lambda url, **kw: json.dumps(payload))
    monkeypatch.setattr(ib.time, "sleep", lambda s: None)
    with pytest.raises(ib.BoardError):
        fn() if fn is ib.atlassian else fn("engineer")

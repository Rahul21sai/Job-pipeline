import json
import pytest
from jobfinder.discover import oracle_hcm

# A trimmed real response from
# jpmc.fa.oraclecloud.com/.../recruitingCEJobRequisitions, captured 2026-09-28.
# Trimmed how: the eight facet blocks (categoriesFacet, locationsFacet, ...,
# ~21 KB of the 23 KB) and the ~30 always-null envelope scalars were dropped,
# and 2 of 100 requisitions kept. Every key and value below is verbatim from the
# wire, including the field name that broke this adapter: descriptions arrive as
# `ShortDescriptionStr`, not `ShortDescription`.
#
# The previous fixture here was hand-written from the resource documentation. It
# asserted the shape the adapter already produced, so it passed while the live
# endpoint returned nothing — see test_expand_is_requested below for why.
PAYLOAD = {"items": [{
    "SearchId": 1,
    "Keyword": "software engineer",
    "Limit": 100,
    "Offset": 0,
    "SortBy": "POSTING_DATES_DESC",
    "SiteNumber": "CX_1001",
    "TotalJobsCount": 1663,
    "Facets": "LOCATIONS;WORK_LOCATIONS;CATEGORIES",
    "requisitionList": [
        {
            "Id": "210789226",
            "Title": "Lead Software Engineer - Java",
            "PostedDate": "2026-09-27",
            "PostingEndDate": None,
            "Language": "US",
            "PrimaryLocationCountry": "IN",
            "JobFamily": "Software Engineering",
            "JobFunction": "Technology",
            "ShortDescriptionStr": "Carry out critical tech solutions across "
                                   "multiple technical areas as an integral "
                                   "part of an agile team",
            "ExternalQualificationsStr": None,
            "ExternalResponsibilitiesStr": None,
            "PrimaryLocation": "Bengaluru, Karnataka, India",
            "WorkplaceType": "",
            "secondaryLocations": [],
        },
        {
            "Id": "210743443",
            "Title": "Director of Software Engineering - Data & Wealth "
                     "Management",
            "PostedDate": "2026-09-26",
            "PostingEndDate": None,
            "Language": "US",
            "PrimaryLocationCountry": "IN",
            "JobFamily": "Software Engineering",
            "JobFunction": "Technology",
            "ShortDescriptionStr": "Drive innovation and solution delivery "
                                   "while leading a technical area and serving "
                                   "as a primary decision maker for your teams",
            "ExternalQualificationsStr": None,
            "ExternalResponsibilitiesStr": None,
            "PrimaryLocation": "Bengaluru, Karnataka, India",
            "WorkplaceType": "",
            "secondaryLocations": [{
                "RequisitionLocationId": 300087668429065,
                "GeographyNodeId": 100302248438091,
                "GeographyId": 300000081151360,
                "Name": "Mumbai, Maharashtra, India",
                "CountryCode": "IN",
                "Latitude": 18.94017,
                "Longitude": 72.83483,
            }],
        },
    ],
}]}


def _stub(monkeypatch, payload=PAYLOAD):
    """Point the adapter's one fetch seam at a canned body, returning the URL
    it asked for."""
    seen = {}

    def capture(url, **kw):
        seen["url"] = url
        return json.dumps(payload)

    monkeypatch.setattr(oracle_hcm, "fetch", capture)
    return seen


def test_jobs_maps_requisition_list(monkeypatch):
    _stub(monkeypatch)
    out = oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001",
                          "JPMorgan Chase")
    assert len(out) == 2
    assert out[0].title == "Lead Software Engineer - Java"
    assert "Bengaluru" in out[0].location
    assert out[0].source == "oracle:jpmc"
    assert out[0].company == "JPMorgan Chase"
    assert "210789226" in out[0].url


def test_missing_items_raises_rather_than_returning_empty(monkeypatch):
    _stub(monkeypatch, {})
    with pytest.raises(oracle_hcm.BoardError):
        oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001", "JPMorgan Chase")


# ---------------------------------------------------------------------------
# The live regression: the request, not the parsing.
# ---------------------------------------------------------------------------

def test_expand_is_requested(monkeypatch):
    # THE bug. `requisitionList` is a child collection, and Fusion REST omits
    # child collections that `expand` does not name. Without this parameter the
    # endpoint returns HTTP 200, the facet blocks and TotalJobsCount=1663, and
    # no `requisitionList` key at all — which this adapter correctly reports as
    # a BoardError, so the board read as dead while being perfectly healthy.
    seen = _stub(monkeypatch)
    oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001", "JPMorgan Chase")
    assert "expand=requisitionList.secondaryLocations" in seen["url"]
    # Before `finder`, as in the request the candidate-experience page sends.
    assert seen["url"].index("expand=") < seen["url"].index("finder=")


def test_finder_string_is_built_literally_and_in_order(monkeypatch):
    # The finder has its own grammar - semicolon after the finder name, commas
    # between its arguments - and it is order-sensitive. urlencode would
    # percent-encode the delimiters and the request would fail. facetsList
    # nests a semicolon-delimited value inside that comma-delimited list, so
    # neither delimiter can be escaped without breaking the other.
    seen = _stub(monkeypatch)
    oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001", "JPMorgan Chase",
                    "software engineer")
    assert ("finder=findReqs;siteNumber=CX_1001,"
            "facetsList=LOCATIONS;WORK_LOCATIONS;CATEGORIES,"
            "limit=20,sortBy=POSTING_DATES_DESC,keyword=software%20engineer"
            in seen["url"])
    assert seen["url"].startswith(
        "https://jpmc.fa.oraclecloud.com/hcmRestApi/resources/latest"
        "/recruitingCEJobRequisitions?onlyData=true&")


def test_keyword_element_is_omitted_when_there_is_no_keyword(monkeypatch):
    seen = _stub(monkeypatch)
    oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001", "JPMorgan Chase")
    assert "keyword=" not in seen["url"]


# ---------------------------------------------------------------------------
# Field mapping against the real field names.
# ---------------------------------------------------------------------------

def test_job_url_is_the_candidate_experience_path(monkeypatch):
    _stub(monkeypatch)
    out = oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001",
                          "JPMorgan Chase")
    assert out[0].url == ("https://jpmc.fa.oraclecloud.com/hcmUI"
                          "/CandidateExperience/en/sites/CX_1001/job/210789226")
    assert out[0].posted_at == "2026-09-27"


def test_description_comes_from_the_str_suffixed_field(monkeypatch):
    # The live payload has no `ShortDescription` key at all, only
    # `ShortDescriptionStr`. Reading the documented name returned an empty
    # description for every JPMorgan and Amex requisition, which the scorer and
    # the eligibility gate both read.
    _stub(monkeypatch)
    out = oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001",
                          "JPMorgan Chase")
    assert out[0].description.startswith("Carry out critical tech solutions")


def test_description_falls_back_to_the_unsuffixed_field(monkeypatch):
    # Documented spelling, kept as a fallback for tenants that serve it.
    _stub(monkeypatch, {"items": [{"requisitionList": [
        {"Id": "1", "Title": "SDE",
         "Description": "<p>Build <b>things</b>.</p>"}]}]})
    out = oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001", "JPM")
    assert "Build things." in out[0].description


def test_qualifications_are_appended_to_the_description(monkeypatch):
    # Null on every sampled JPMorgan requisition, but the eligibility gate
    # parses years-of-experience out of `description`, so if Oracle ever
    # populates it the text must not be dropped.
    _stub(monkeypatch, {"items": [{"requisitionList": [{
        "Id": "1", "Title": "SDE",
        "ShortDescriptionStr": "Join the team.",
        "ExternalQualificationsStr": "3+ years of Java.",
    }]}]})
    out = oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001", "JPM")
    assert "Join the team." in out[0].description
    assert "3+ years of Java." in out[0].description


def test_req_id_carries_the_oracle_requisition_number(monkeypatch):
    # Referral ranking scores an exact requisition match highest, so leaving
    # this empty forces it to guess from the apply URL's last path segment.
    _stub(monkeypatch)
    out = oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001",
                          "JPMorgan Chase")
    assert [job.req_id for job in out] == ["210789226", "210743443"]


def test_location_falls_back_to_secondary_locations(monkeypatch):
    # secondaryLocations entries are objects keyed `Name`, verbatim from the
    # wire. Reached only when PrimaryLocation is absent, which is why the
    # `.secondaryLocations` half of the expand parameter is there.
    payload = {"items": [{"requisitionList": [
        {"Title": "SDE", "Id": "1",
         "secondaryLocations": [
             {"RequisitionLocationId": 300087668429065,
              "Name": "Bengaluru, Karnataka, India", "CountryCode": "IN"},
             {"RequisitionLocationId": 300087668429066,
              "Name": "Mumbai, Maharashtra, India", "CountryCode": "IN"}]}]}]}
    _stub(monkeypatch, payload)
    out = oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001",
                          "JPMorgan Chase")
    assert "Bengaluru, Karnataka, India" in out[0].location
    assert "Mumbai, Maharashtra, India" in out[0].location


def test_primary_location_wins_over_secondary(monkeypatch):
    _stub(monkeypatch)
    out = oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001",
                          "JPMorgan Chase")
    # Record 2 has both; the secondary city must not be appended.
    assert out[1].location == "Bengaluru, Karnataka, India"


# ---------------------------------------------------------------------------
# Review Focus #4: a 200 carrying nothing must never read as an empty board.
# ---------------------------------------------------------------------------

def test_missing_requisition_list_raises_rather_than_returning_empty(
        monkeypatch):
    # This is the exact live shape when `expand` is missing: a healthy envelope
    # with a healthy count and no requisition list.
    _stub(monkeypatch, {"items": [{"TotalJobsCount": 1663,
                                   "SiteNumber": "CX_1001"}]})
    with pytest.raises(oracle_hcm.BoardError) as excinfo:
        oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001", "JPMorgan Chase")
    # The count belongs in the message: a non-zero count with no list is what
    # points at the request rather than at the board.
    assert "1663" in str(excinfo.value)
    assert "expand" in str(excinfo.value)


def test_an_empty_requisition_list_is_a_genuine_no_match(monkeypatch):
    _stub(monkeypatch, {"items": [{"TotalJobsCount": 0,
                                   "requisitionList": []}]})
    assert oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001", "JPM",
                           "nonexistent") == []


def test_non_json_body_raises(monkeypatch):
    monkeypatch.setattr(oracle_hcm, "fetch",
                        lambda url, **kw: "<html>maintenance</html>")
    with pytest.raises(oracle_hcm.BoardError):
        oracle_hcm.jobs("jpmc.fa.oraclecloud.com", "CX_1001", "JPM")


def test_seeds_carry_both_verified_hosts():
    assert oracle_hcm.SEEDS == [
        ("jpmc.fa.oraclecloud.com", "CX_1001", "JPMorgan Chase"),
        ("egug.fa.us2.oraclecloud.com", "CX_1", "American Express"),
    ]

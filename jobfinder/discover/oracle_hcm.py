"""Oracle Recruiting Cloud (Fusion HCM) candidate-experience REST adapter.

Reaches JPMorgan Chase (1,666 open requisitions) and American Express, neither
of which publishes a Greenhouse/Lever/Ashby board.

Three unobvious things:

1. **`expand=requisitionList...` is mandatory.** `requisitionList` is a child
   collection, and Fusion REST does not serialise child collections unless they
   are named in `expand`. Omit it and the endpoint answers a perfectly healthy
   HTTP 200 carrying the facet blocks and `TotalJobsCount: 1663` — and no
   requisitions at all. That is exactly how this adapter shipped, passed its
   unit tests against a hand-written payload, and returned zero live jobs.
2. **The `finder` parameter is a string with its own internal grammar** — a
   semicolon after the finder name, commas between its arguments — and it is
   order-sensitive. It is built literally here rather than through
   `urlencode`, which would percent-encode the delimiters into a 400. Only the
   keyword *value* is quoted, so a multi-word keyword cannot break the URL
   while the delimiters stay literal. `facetsList` makes this worse: its own
   value is *semicolon*-delimited and sits inside the comma-delimited argument
   list, so the two delimiters are nested.
3. **The host is usually not the vanity domain.**
   `careers.americanexpress.com` 302s to `egug.fa.us2.oraclecloud.com`, so the
   host is recorded per company rather than derived from the company name.

Only the first page is requested, and `sortBy=POSTING_DATES_DESC` makes that the
newest requisitions. For a monitor that runs daily that is the whole point of
interest; paging 1,666 requisitions to re-read a tail that has not changed would
be a lot of traffic for no new information.
"""
from __future__ import annotations

import json
import re
import urllib.parse

from .base import JobPosting, fetch, html_to_text

REQS_PATH = "/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
DETAIL_PATH = "/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
JOB_URL = "https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{req}"

#: MANDATORY — see point 1 in the module docstring. This is the single most
#: load-bearing string in the file: without it the response has no
#: `requisitionList` key whatsoever and the adapter reports a dead board.
#: `.secondaryLocations` is the second segment rather than a separate entry
#: because it is a grandchild of the resource, and `_location` needs it for the
#: multi-city requisitions that leave `PrimaryLocation` carrying one city only.
#:
#: The candidate-experience page also asks for `flexFieldsFacet.values` here.
#: Dropped: measured byte-for-byte identical responses with and without it
#: (180,761 bytes either way at limit=100), and nothing below reads a flexfield.
EXPAND = "requisitionList.secondaryLocations"

#: Which facets the server should compute. Not used by this adapter — it is here
#: to make the server compute *fewer* of them. Left out, Oracle returns all
#: eleven facet blocks (TITLES, LOCATION_LEVEL1..3, ORGANIZATIONS, ...) for
#: 187,323 bytes; naming three brings that to 180,761. Matching the real
#: candidate-experience page's request also keeps the call unremarkable.
FACETS_LIST = "LOCATIONS;WORK_LOCATIONS;CATEGORIES"

#: Requisition description fields, richest first, all concatenated. The live
#: list payload names them with a `Str` suffix — `ShortDescriptionStr`, not
#: `ShortDescription`. The un-suffixed spellings are kept as a fallback below
#: because they are what the resource's own documentation shows.
#:
#: `ExternalQualificationsStr` matters beyond completeness: the eligibility gate
#: parses years-of-experience out of `JobPosting.description`, so if Oracle
#: starts populating it (null on every JPMC requisition sampled) it must land in
#: the text rather than be dropped.
DESCRIPTION_FIELDS = ("ShortDescriptionStr", "ExternalResponsibilitiesStr",
                      "ExternalQualificationsStr")
LEGACY_DESCRIPTION_FIELDS = ("ShortDescription", "Description")

#: (host, site_number, company) — verified live, see the plan's Task 1.
SEEDS = [
    ("jpmc.fa.oraclecloud.com", "CX_1001", "JPMorgan Chase"),
    ("egug.fa.us2.oraclecloud.com", "CX_1", "American Express"),
]


class BoardError(RuntimeError):
    """The endpoint answered, but not with a requisition list."""


def _finder(site_number: str, limit: int, keyword: str) -> str:
    """`findReqs;siteNumber=CX_1001,facetsList=A;B;C,limit=20,sortBy=...`.

    Built by concatenation on purpose. The semicolons and the commas are part of
    the finder's own syntax, not URL syntax, and the argument order matters.
    Note the nesting: `facetsList`'s value is semicolon-delimited and lives
    inside the comma-delimited argument list, so neither delimiter can be
    escaped without breaking the other.
    """
    parts = [f"siteNumber={site_number}",
             f"facetsList={FACETS_LIST}",
             f"limit={limit}",
             "sortBy=POSTING_DATES_DESC"]
    if keyword:
        parts.append(f"keyword={urllib.parse.quote(keyword, safe='')}")
    return "findReqs;" + ",".join(parts)


def _url(host: str, site_number: str, keyword: str, limit: int) -> str:
    return (f"https://{host}{REQS_PATH}?onlyData=true&expand={EXPAND}"
            f"&finder={_finder(site_number, limit, keyword)}")


def _text(value) -> str:
    return "" if value is None else str(value)


def _location(req: dict) -> str:
    """PrimaryLocation, else Location, else the secondary location names.

    India location strings are not normalisable by substring match — Stripe's
    board alone spells Bangalore seven ways — so this preserves what the ATS
    said instead of trying to canonicalise here.
    """
    primary = _text(req.get("PrimaryLocation") or req.get("Location")).strip()
    if primary:
        return primary
    names: list[str] = []
    for entry in req.get("secondaryLocations") or []:
        if isinstance(entry, dict):
            name = _text(entry.get("Name") or entry.get("name")).strip()
        else:
            name = _text(entry).strip()
        if name and name not in names:
            names.append(name)
    return "; ".join(names)


def _description(req: dict) -> str:
    """Every populated description field, richest first, joined.

    Falls back to the un-suffixed field names only when none of the `Str`
    fields carried anything, so a tenant that serves both spellings does not
    get the same paragraph twice.
    """
    blocks: list[str] = []
    for key in DESCRIPTION_FIELDS:
        raw = _text(req.get(key)).strip()
        if raw:
            blocks.append(html_to_text(raw))
    if not blocks:
        for key in LEGACY_DESCRIPTION_FIELDS:
            raw = _text(req.get(key)).strip()
            if raw:
                blocks.append(html_to_text(raw))
                break
    return "\n\n".join(block for block in blocks if block)


def detail_url(host: str, site: str, req: str) -> str:
    """Build the candidate-experience detail query for one requisition."""
    finder = f"ById;Id={urllib.parse.quote(req, safe='')},siteNumber={site}"
    return f"https://{host}{DETAIL_PATH}?onlyData=true&expand=all&finder={finder}"


def detail_url_for(posting: JobPosting) -> str:
    parsed = urllib.parse.urlsplit(posting.url)
    host = parsed.netloc
    if (parsed.scheme != "https"
            or not re.fullmatch(r"[a-z0-9-]+\.fa\.(?:[a-z0-9-]+\.)?oraclecloud\.com", host)
            or posting.source != f"oracle:{host.split('.')[0]}"):
        return ""
    match = re.fullmatch(r"/hcmUI/CandidateExperience/[^/]+/sites/([A-Za-z0-9_-]+)/job/([A-Za-z0-9_-]+)/?",
                         parsed.path)
    if not match or (posting.req_id and posting.req_id != match[2]):
        return ""
    return detail_url(host, match[1], match[2])


def read_detail(raw: str) -> str:
    payload = json.loads(raw)
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        raise BoardError("Oracle detail did not return one requisition")
    fields = ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")
    blocks = [html_to_text(raw) for key in fields
              if isinstance(raw := items[0].get(key), str)]
    return "\n\n".join(dict.fromkeys(part for part in blocks if part))[:12000]


def jobs(host: str, site_number: str, company: str, keyword: str = "",
         *, limit: int = 20) -> list[JobPosting]:
    """Newest requisitions from one Oracle candidate-experience site.

    A missing `items`, or `items` carrying no `requisitionList` at all, raises
    BoardError rather than returning nothing: an ATS answering 200 with nothing
    must not read as a healthy empty board, because that shrinks coverage with
    no error anywhere to notice. `requisitionList` present and empty is the
    genuine "nothing matched" and returns no postings.
    """
    url = _url(host, site_number, keyword, limit)
    # base.fetch is used rather than a private requests.get so the whole adapter
    # has one patchable seam.
    #
    # Its Accept header is `text/html,application/json;q=0.9,*/*;q=0.8`, which
    # prefers HTML on a JSON-only resource and looks like a plausible culprit
    # for an empty result. It is not: the same request sent with a clean
    # `Accept: application/json` returns a byte-identical body (21,207 bytes
    # without `expand`, 22,969 with it, on both). Measured against
    # jpmc.fa.oraclecloud.com, so do not re-litigate this one — the missing
    # `expand` was the whole bug.
    try:
        payload = json.loads(fetch(url))
    except (TypeError, ValueError) as exc:
        raise BoardError(f"{url} did not return JSON") from exc

    items = payload.get("items") if isinstance(payload, dict) else None
    if not items or not isinstance(items, list):
        raise BoardError(
            f"{url} answered without an items array. That is not an empty "
            f"board, it is an endpoint that did not do what was asked."
        )
    first = items[0] if isinstance(items[0], dict) else {}
    if "requisitionList" not in first:
        raise BoardError(
            f"{url} answered with items but no requisitionList key "
            f"(TotalJobsCount={first.get('TotalJobsCount')!r}). Same hazard as "
            f"a missing items array: silently zero requisitions. If the count "
            f"is a healthy non-zero number, suspect the expand parameter "
            f"first — Fusion omits child collections that expand does not name."
        )

    source = f"oracle:{host.split('.')[0] or host}"
    out: list[JobPosting] = []
    for req in first.get("requisitionList") or []:
        if not isinstance(req, dict):
            continue
        req_id = _text(req.get("Id")).strip()
        out.append(JobPosting(
            source=source,
            company=company,
            title=_text(req.get("Title")).strip(),
            location=_location(req),
            workplace_type=_text(req.get("WorkplaceType")).strip(),
            url=(JOB_URL.format(host=host, site=site_number, req=req_id)
                 if req_id else ""),
            description=_description(req),
            description_is_summary=not any(_text(req.get(key)).strip()
                                           for key in DESCRIPTION_FIELDS[1:]),
            # Already `YYYY-MM-DD` on the wire; the slice is there so a tenant
            # serving a full timestamp degrades to the date rather than to junk.
            posted_at=_text(req.get("PostedDate"))[:10],
            # Oracle's `Id` *is* the employer's requisition number, and referral
            # ranking scores an exact req match highest. Without this it can only
            # guess it back out of the apply URL's last path segment.
            req_id=req_id,
        ))
    return out

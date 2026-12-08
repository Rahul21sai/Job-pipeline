"""Goldman Sachs — Oracle Recruiting Cloud, reached via `hdpc.fa.us2.oraclecloud.com`.

This closes the one gap the README recorded as unreachable. The earlier
conclusion — "`higher.gs.com` is Next.js + Apollo GraphQL and every candidate
endpoint 404s" — was correct about `higher.gs.com` and wrong about Goldman: the
careers site is a branded front end, and the ATS behind it is the same Oracle
Recruiting Cloud that `oracle_hcm.py` already reads for JPMorgan and Amex.

**How the endpoint was found, because the route matters more than the answer.**
`higher.gs.com/robots.txt` allows exactly one path prefix, `/roles/`, and
disallows everything else — so `/results`, `/_next/` and `/api/` are all off
limits and the GraphQL hunt was never going to be permissible even if it had
succeeded. But `/roles/{id}` is allowed, and it is a Next.js SSG page that
server-renders the whole requisition into `__NEXT_DATA__`. Its `role`
object carries::

    "externalSource": {"externalApplicationUrl":
        "https://hdpc.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/
         sites/LateralHiring/job/180912/apply/email", ...}

That named the tenant, and `recruitingCESites` on that tenant — unauthenticated,
like the rest of the candidate-experience API — named the site number. So the
permitted page volunteered the endpoint. No bundle was read and no gate was
defeated.

**Why this is permitted.** Same standing as the two Oracle tenants already in
`SEEDS` in `oracle_hcm.py`: `hdpc.fa.us2.oraclecloud.com` serves no robots.txt
(HTTP 404, byte-identical to Amex's `egug.fa.us2.oraclecloud.com`), which under
RFC 9309 s2.3.1.3 means no restrictions are expressed, and every path used here
is an unauthenticated GET against Oracle's public candidate-experience REST
resources — the surface the careers site itself calls from the browser. Nothing
here needs an account, and `higher.gs.com` is touched only under the `/roles/`
prefix its own robots.txt allows.

Four things are unobvious enough to be worth stating, because getting any of
them wrong reads as "Goldman has no jobs" rather than as a bug:

1. **`expand=requisitionList` is mandatory on this tenant.** Without it the
   endpoint answers HTTP 200 carrying `TotalJobsCount: 845` and no
   `requisitionList` key at all — a truthful count of jobs it declines to list.
   This is the single most dangerous behaviour here and it is why a missing key
   raises rather than returning nothing.
2. **An unknown site number is not an error — it is a *different answer*.**
   `siteNumber=CX_9999` returns HTTP 200 with a populated `requisitionList` and
   `TotalJobsCount: 1145`, which is every site unioned rather than the 845 of
   the lateral site. The response echoes back the *requested* `SiteNumber`
   verbatim, so nothing in the payload reveals the substitution. This site
   number is therefore reachable only by the verified constant below, never by
   probing — the same trap as SmartRecruiters, in a shape that is worse because
   the wrong answer looks healthy.
3. **The list payload has no usable description.** `ExternalQualificationsStr`
   and `ExternalResponsibilitiesStr` are null for every row, and
   `ShortDescriptionStr` is a free-text field recruiters fill at will: across
   the newest 100 lateral requisitions 16 rows were one character or fewer (the
   literal placeholder `x` 15 times, `.` once), another 17 were division labels
   (`Controllers`, `Engineering`, `Risk `, `TxB`), and much of the 41-200
   character band was the job title restated or "Please kindly refer to the job
   description for the details." No length threshold separates the real
   descriptions from the noise — a 168-character value was genuine prose while a
   126-character one was a title restatement — so this follows `workday.py` and
   leaves `description` empty, routing every row to human review rather than
   letting the eligibility gate read a qualifications block that is a division
   name two-thirds of the time. `description()` below fetches the real JD, made
   lazily only for candidates worth it.
4. **`Id` is also the `higher.gs.com` role id**, verified both ways, so the
   posting URL is the branded candidate-facing page rather than the raw Oracle
   candidate-experience path. That page is inside the one prefix
   `higher.gs.com/robots.txt` allows, and it is the page a human actually wants
   when they click through from the digest.

`PostedDate` already arrives as an ISO `YYYY-MM-DD` string — unlike Workday's
relative "Posted 2 Days Ago" — so there is nothing to resolve and no way for a
stored date to drift.

Only the first page is requested, and `sortBy=POSTING_DATES_DESC` makes that the
newest requisitions, for the same reason `oracle_hcm.py` does it: a monitor that
runs daily cares about the head, and paging 845 requisitions to re-read a tail
that has not changed would be a lot of traffic for no new information.

Seeds live here as a module constant rather than in `config.py` so this adapter
carries its own table, the convention that lets these adapters be written
without several of them editing one shared file.
"""
from __future__ import annotations

import urllib.parse

from .base import JobPosting, fetch, html_to_text

HOST = "hdpc.fa.us2.oraclecloud.com"
REQS_PATH = "/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
DETAIL_PATH = "/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
SITES_PATH = "/hcmRestApi/resources/latest/recruitingCESites"

#: The candidate-facing posting page. Inside the `/roles/` prefix that
#: `higher.gs.com/robots.txt` explicitly allows, and the only path on that host
#: this project touches.
ROLE_URL = "https://higher.gs.com/roles/{req}"

#: Experienced-hire requisitions — 845 open, 20 of the newest 100 in Bengaluru
#: or Hyderabad. `SiteURLName` on the tenant is `LateralHiring`.
LATERAL_SITE = "CX_3002"
#: Campus site, `SiteURLName` CampusHiring, 279 open. Deliberately not seeded:
#: every Goldman campus programme is gated on a current graduating batch year
#: (see docs/research/part-c-...), so those 279 rows are noise for a lateral
#: search. Reachable by passing this constant if that ever changes.
CAMPUS_SITE = "CX_3001"

#: (host, site_number, company) — verified live 2026-09-27.
SEEDS = [
    (HOST, LATERAL_SITE, "Goldman Sachs"),
]

#: Oracle omits the requisition list unless this is asked for. See docstring #1.
EXPAND = "requisitionList"


class BoardError(RuntimeError):
    """The endpoint answered, but not with a requisition list."""


def _finder(site_number: str, limit: int, keyword: str) -> str:
    """`findReqs;siteNumber=CX_3002,limit=20,sortBy=...[,keyword=...]`.

    Built by concatenation on purpose, for the same reason `oracle_hcm.py` does
    it: the semicolon and the commas are part of the finder's own grammar, not
    URL syntax, and the argument order matters. `urlencode` would percent-encode
    the delimiters and Oracle would answer 400. Only the keyword *value* is
    quoted, so a multi-word keyword cannot break the URL while the delimiters
    stay literal.
    """
    parts = [f"siteNumber={site_number}",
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


def _json(url: str):
    """Fetch and parse. `base.fetch` is used rather than a private requests.get
    so the whole adapter has one patchable seam, and because its Accept header
    carries application/json plus */*, so negotiation cannot fail here."""
    import json

    try:
        return json.loads(fetch(url))
    except (TypeError, ValueError) as exc:
        raise BoardError(f"{url} did not return JSON") from exc


def sites(host: str = HOST) -> list[tuple[str, str, str]]:
    """Active candidate-experience sites as (site_number, url_name, name).

    This is the discovery route, not a convenience. A site number is not
    guessable and an unknown one answers 200 with the wrong data rather than an
    error (docstring #2), so the only safe way to learn one is to ask the tenant
    which sites it has. That is how `CX_3002` was found, and it is how a future
    reader re-finds it when Goldman renumbers its sites.
    """
    payload = _json(f"https://{host}{SITES_PATH}?onlyData=true&limit=100")
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise BoardError(
            f"https://{host}{SITES_PATH} answered without an items array, so "
            f"the site list could not be read. That is not 'no sites'."
        )
    out: list[tuple[str, str, str]] = []
    for site in items:
        if not isinstance(site, dict):
            continue
        if _text(site.get("StatusCode")) != "ORA_ACTIVE":
            continue
        out.append((_text(site.get("SiteNumber")),
                    _text(site.get("SiteURLName")),
                    _text(site.get("SiteName"))))
    return out


def jobs(host: str, site_number: str, company: str, keyword: str = "",
         *, limit: int = 20) -> list[JobPosting]:
    """Newest requisitions from one Goldman candidate-experience site.

    A missing `items`, or `items` carrying no `requisitionList` at all, raises
    BoardError rather than returning nothing. That is not defensive padding: on
    this tenant a request without `expand=requisitionList` answers 200 with a
    live `TotalJobsCount` and no list, so "200 with nothing" is the *expected*
    failure here and must never read as a healthy empty board. The key present
    and empty is the genuine "nothing matched" and returns no postings.
    """
    url = _url(host, site_number, keyword, limit)
    payload = _json(url)

    items = payload.get("items") if isinstance(payload, dict) else None
    if not items or not isinstance(items, list):
        raise BoardError(
            f"{url} answered without an items array. That is not an empty "
            f"board, it is an endpoint that did not do what was asked."
        )
    first = items[0] if isinstance(items[0], dict) else {}
    if "requisitionList" not in first:
        raise BoardError(
            f"{url} answered 200 with no requisitionList key "
            f"(TotalJobsCount={first.get('TotalJobsCount')!r}). On this tenant "
            f"that is what a request missing expand={EXPAND} looks like, and "
            f"reading it as an empty board would silently drop every Goldman "
            f"requisition with no error anywhere to notice."
        )

    source = f"goldman:{site_number.lower()}"
    out: list[JobPosting] = []
    for req in first.get("requisitionList") or []:
        if not isinstance(req, dict):
            continue
        req_id = _text(req.get("Id")).strip()
        out.append(JobPosting(
            source=source,
            company=company,
            title=_text(req.get("Title")).strip(),
            # Preserved exactly as the ATS said it. India location strings are
            # not normalisable by substring match, so canonicalising here would
            # lose information the scorer needs.
            location=_text(req.get("PrimaryLocation")).strip(),
            url=ROLE_URL.format(req=req_id) if req_id else "",
            # Intentionally empty — see docstring #3. `description()` fetches
            # the real JD for the handful of rows worth one.
            description="",
            posted_at=_text(req.get("PostedDate"))[:10],
            req_id=req_id,
        ))
    return out


def description(req_id: str, *, host: str = HOST,
                site_number: str = LATERAL_SITE) -> str:
    """The full JD for one requisition, as plain text.

    A second request, made lazily: the list payload carries nothing usable
    (docstring #3), and fetching 845 descriptions to rank a list that only needs
    title and location is the traffic-for-nothing this project avoids
    everywhere else.

    Returns the description, responsibilities and qualifications blocks in that
    order, joined and stripped of HTML. Goldman leaves the latter two empty on
    this tenant, but they are populated on other Oracle sites and the gate wants
    them first when they are there, so both are read rather than assumed absent.
    """
    finder = (f"ById;Id={urllib.parse.quote(str(req_id), safe='')},"
              f"siteNumber={site_number}")
    url = (f"https://{host}{DETAIL_PATH}?onlyData=true&expand=all"
           f"&finder={finder}")
    payload = _json(url)

    items = payload.get("items") if isinstance(payload, dict) else None
    if not items or not isinstance(items, list) or not isinstance(items[0], dict):
        raise BoardError(
            f"{url} answered without a requisition. An empty answer here means "
            f"the JD was not read, not that the requisition has no JD."
        )
    detail = items[0]
    blocks = [_text(detail.get(key)) for key in
              ("ExternalDescriptionStr", "ExternalResponsibilitiesStr",
               "ExternalQualificationsStr")]
    raw = "\n".join(block for block in blocks if block.strip())
    return html_to_text(raw) if raw.strip() else ""

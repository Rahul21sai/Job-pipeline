"""Review links supplied in the company register, without guessing board IDs.

Use python -m tools.review_company_sources with the project's pinned Protego
dependency. This opt-in audit is distinct from scheduled jobs. Resume a partial
run from its private JSONL file. No website scripts are executed.
"""
from __future__ import annotations

import asyncio
import csv
from datetime import datetime, timezone
import gzip
from hashlib import sha256
from html import unescape
import json
import re
from time import monotonic, time
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit

from jobfinder import config, watch
from jobfinder.discover import crawl_pages as pages

_ROOT = config.ROOT / "private" / "company-review"
_TOKEN = re.compile(r"[\w][\w.-]{0,99}", re.ASCII)
_ATS = {
    "boards.greenhouse.io": "greenhouse", "job-boards.greenhouse.io": "greenhouse",
    "boards.eu.greenhouse.io": "greenhouse-eu", "job-boards.eu.greenhouse.io": "greenhouse-eu",
    "jobs.lever.co": "lever", "jobs.eu.lever.co": "lever-eu",
    "jobs.ashbyhq.com": "ashby", "jobs.smartrecruiters.com": "smartrecruiters",
    "careers.smartrecruiters.com": "smartrecruiters", "apply.workable.com": "workable",
}
_ATTR = re.compile(r"""(?i)\b(?:href|src)\s*=\s*["']([^"'<>\s]{1,2048})["']""")
_ANCHOR = re.compile(r"""(?is)<a\b[^>]{0,900}?\bhref\s*=\s*["']([^"'<>\s]{1,2048})["'][^>]{0,600}>(.{0,250}?)</a>""")
_EMBED = re.compile(r"""https://(?:[a-z0-9_.-]+\.)?(?:greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com|smartrecruiters\.com|recruitee\.com|workable\.com|keka\.com|zohorecruit\.com|breezy\.hr|freshteam\.com|teamtailor\.com|darwinbox\.in|jobvite\.com|icims\.com|oraclecloud\.com|bamboohr\.com|jobs\.personio\.(?:de|com)|jobs\.bamboohr\.com|jobsoid\.com|rippling\.com|hire\.trakstar\.com)/[^\s"'<>\\]{0,500}""", re.I)
_CAREER = re.compile(r"(?:^|[/_. -])(?:career[s]?|jobs?|join[- ]?us|open[- ]?(?:roles|positions|jobs|opportunities)|vacancies|work[- ]?with[- ]?us|job[- ]?openings|hiring|job[- ]?search)(?:$|[/_. ?-])",re.I)
_RESERVED = {"www","careers","jobs","recruiting","embed","apply","api","job","undefined","null","job-boards","board","search","company","companies","app"}


def _org_host(host):
    return re.sub(r"^(?:(?:www|jobs|careers?|join|work|hiring|apply|talent|people|recruitment|recruit|jobsearch|team|about)\.)+", "", host.lower())


def related(a, b):
    try:
        left, right = _org_host(pages._host(a)), _org_host(pages._host(b))
    except ValueError:
        return False
    return left == right and "." in left and left not in {"co.in", "co.uk", "com.au", "github.io", "webflow.io", "vercel.app", "notion.site"}


def board(url):
    """Only names actually present in public links, redirects or board embeds."""
    try:
        parts = urlsplit(url)
        host = parts.netloc.lower()
        if parts.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+",host):
            return ""
        path = parts.path.strip("/").split("/")
        slug = path[0]
        provider = _ATS.get(host, "")
        if provider == "workable" and slug.lower() in {"j", "api", "jobs"}:
            return ""
        if provider == "greenhouse-eu":
            provider = "greenhouse"  # The public board token is shared across domains.
        if provider.startswith("greenhouse") and slug == "embed":
            slug = parse_qs(parts.query).get("for", [""])[0]
        if host in ("boards-api.greenhouse.io", "api.lever.co", "api.ashbyhq.com",
                    "api.smartrecruiters.com"):
            prefixes = {"boards-api.greenhouse.io": ["v1", "boards"],
                        "api.lever.co": ["v0", "postings"],
                        "api.ashbyhq.com": ["posting-api", "job-board"],
                        "api.smartrecruiters.com": ["v1", "companies"]}
            if len(path) < 3 or path[:2] != prefixes[host]:
                return ""
            provider = {"boards-api.greenhouse.io":"greenhouse","api.lever.co":"lever",
                        "api.ashbyhq.com":"ashby","api.smartrecruiters.com":"smartrecruiters"}[host]
            slug = path[2]
        wd = re.fullmatch(r"([a-z0-9-]+)\.(wd[0-9]+)\.myworkdayjobs\.com",host)
        if wd:
            if re.fullmatch(r"[a-zA-Z]{2}[-_][a-zA-Z]{2}",slug):
                slug = path[1] if len(path) > 1 else ""
            if slug == "wday" and len(path) > 3 and path[1] == "cxs":
                slug = path[3]
            return "workday:" + ":".join((*wd.groups(),slug)) if _TOKEN.fullmatch(slug) else ""
        if not provider:
            for suffix, name in ((".recruitee.com","recruitee"),(".keka.com","keka"),
                                 (".zohorecruit.com","zoho"),(".zohorecruit.in","zoho-in"),
                                 (".freshteam.com","freshteam"),
                                 (".bamboohr.com","bamboohr"),(".breezy.hr","breezy"),
                                 (".jobs.personio.de","personio-de"),(".jobs.personio.com","personio-com"),
                                 (".darwinbox.in","darwinbox"),(".teamtailor.com","teamtailor"),
                                 (".icims.com","icims"),(".oraclecloud.com","oracle"),
                                 (".jobsoid.com","jobsoid")):
                if host.endswith(suffix):
                    provider,slug = name,host[:-len(suffix)]
                    break
        if host == "jobs.jobvite.com":
            provider = "jobvite"
        if provider and _TOKEN.fullmatch(slug) and slug.lower() not in _RESERVED:
            return provider + ":" + slug
    except ValueError:
        pass
    return ""


def _safe_url(base, raw):
    try:
        url = urljoin(base,unescape(raw).strip()).split("#",1)[0]
        host = pages._host(url)
        parts = urlsplit(url)
        if re.search(r"(?:^|&)(?:token|secret|password|code|auth|key|session|email)=",parts.query,re.I):
            return ""
        return urlunsplit(("https",host,parts.path or "/",parts.query,""))
    except (ValueError,TypeError):
        return ""


def inspect_html(html, url):
    html = html.replace(r"\/","/").replace(r"\u002F","/").replace(r"\u002f","/")
    hints, follow = {}, {}
    for raw in set(_EMBED.findall(html)):
        if key := board(unescape(raw)):
            hints.setdefault(key,"embedded")
    for raw, text in _ANCHOR.findall(html):
        if not raw or raw.startswith(("#","mailto:", "tel:", "javascript:")):
            continue
        label = " ".join(re.sub(r"<[^>]+>"," ",text).split())[:130]
        possible = bool(_CAREER.search(label) or _CAREER.search(raw))
        if not possible and not raw.startswith(("https://","//")):
            continue
        target = _safe_url(url,raw)
        if not target:
            continue
        if key := board(target):
            hints[key] = "link"
        elif possible and related(url,target) and target.rstrip("/") != url.rstrip("/"):
            parts=urlsplit(target)
            if re.search(r"(?i)/(?:(?:blog|news|press|stories|articles?|login|register|auth|apply|contact|privacy|events?|docs|investors?|sign-in|sign-up)/|.*\.(?:pdf|png|jpg|gif|zip|mp4)$)",parts.path):
                continue
            if re.search(r"/(?:jobs?|careers?|positions?)/[a-z0-9_-]{14,}",parts.path,re.I):
                continue
            weight=0 if re.search(r"open (?:roles|positions)|view (?:all )?jobs|explore (?:all )?jobs|all openings|current openings|job openings|see (?:all )?jobs",label,re.I) else 1
            follow[target]=(weight,len(target),target)
    for raw in _ATTR.findall(html):
        if raw.startswith(("https://","//")) and (key := board(unescape(raw) if not raw.startswith("//") else "https:"+unescape(raw))):
            if hints.get(key) != "link":
                hints[key]="embed"
    return hints, sorted(follow,key=follow.get)[:3]


class Review:
    """One policy and one connection at a time per site, with a fixed global limit."""

    def __init__(self, *, on_read=None, concurrency=10):
        self.on_read = on_read
        self.policies = {}
        self.locks = {}
        self.cooldown = {}
        self.retry_at = {}
        self.pages = {}
        self.gate = asyncio.Semaphore(concurrency)

    async def _policy(self, url):
        from protego import Protego
        host = pages._host(url)
        if host not in self.policies:
            address = await asyncio.to_thread(pages._resolve,host)
            robot = urljoin(url,"/robots.txt")
            for attempt in range(3):
                try:
                    addr = address if pages._host(robot) == host else await asyncio.to_thread(pages._resolve,pages._host(robot))
                    data = await pages._get(robot,addr,robots=True,review_redirects=True)
                    break
                except pages.PageRedirect as redirect:
                    dest = _safe_url(robot,redirect.location)
                    if not dest or not related(url,dest) or urlsplit(dest).path != "/robots.txt":
                        raise watch.WatchError("Robots redirect needs review.") from None
                    robot = dest
            else:
                raise watch.WatchError("Robots redirect limit.")
            policy=Protego.parse(data)
            delay=policy.crawl_delay(pages._AGENT) or 0
            rate=policy.request_rate(pages._AGENT)
            if rate:
                if rate.start_time or rate.end_time or rate.requests < 1:
                    raise watch.WatchError("Robots window needs review.")
                delay=max(delay,rate.seconds/rate.requests)
            if delay>15:
                raise watch.WatchError("Robots delay exceeds budget.")
            self.policies[host]=(policy,address,max(1.,delay))
            self.cooldown[host]=monotonic()+delay
        return self.policies[host]

    async def _one(self, url):
        host=pages._host(url)
        async with self.locks.setdefault(host,asyncio.Lock()):
            if url in self.pages:
                return self.pages[url]
            if self.cooldown.get(host)==float("inf"):
                raise watch.WatchError("Rate limited")
            async with self.gate, asyncio.timeout(30):
                try:
                    policy,addr,delay = await self._policy(url)
                    if not policy.can_fetch(url,pages._AGENT):
                        raise watch.WatchError("Robots disallow this page.")
                    await asyncio.sleep(max(0,self.cooldown[host]-monotonic()))
                    self.cooldown[host]=monotonic()+delay
                    html=await pages._get(url,addr)
                except watch.Limited as exc:
                    try:
                        self.retry_at[host] = time() + max(86400, int(exc.retry_after))
                    except (TypeError, ValueError, OverflowError):
                        from email.utils import parsedate_to_datetime
                        try:
                            self.retry_at[host] = parsedate_to_datetime(exc.retry_after).timestamp()
                        except (TypeError, ValueError, OverflowError, AttributeError):
                            self.retry_at[host] = time() + 86400
                    self.cooldown[host]=float("inf")
                    raise watch.WatchError("Rate limited") from None
                except pages.PageRedirect as change:
                    dest=_safe_url(url,change.location)
                    row=dict(url=url,redirect=dest,boards={},links=[],state="Redirect")
                else:
                    boards,links=inspect_html(html,url)
                    row=dict(url=url,boards=boards,links=links,state="Read")
                    if self.on_read is not None:
                        self.on_read(row, html)
                    elif _CAREER.search(url) or boards or re.search(r"JobPosting|JobOpenings|open.positions|current.openings|open.roles|view.all.jobs",html,re.I):
                        name=sha256(url.encode()).hexdigest()[:24]+".html.gz"
                        (_ROOT/"pages"/name).write_bytes(gzip.compress(html.encode(),compresslevel=1))
                        row["file"]=name
                self.pages[url]=row
                return row

    async def inspect(self,seed):
        trail=[]
        url=_safe_url(seed,seed)
        if not url:
            return [dict(url=seed,state="Restricted or malformed link",boards={},links=[])]
        follow=0
        for _ in range(7):
            if key:=board(url):
                trail.append(dict(url=url,state="Board link",boards={key:"direct"},links=[]))
                break
            try:
                row=await self._one(url)
            except Exception as exc:
                state=str(exc)[:100] if isinstance(exc,watch.WatchError) else type(exc).__name__
                row=dict(url=url,state=state,boards={},links=[])
            trail.append(row)
            dest=row.get("redirect")
            if dest:
                if not board(dest) and not related(seed,dest):
                    break
                target=dest
            else:
                if follow>=2:
                    break
                seen={p["url"].rstrip("/") for p in trail}
                target=next((link for link in row["links"] if link.rstrip("/") not in seen and related(seed,link)),None)
                if not target:
                    break
                follow+=1
            if target in {p["url"] for p in trail}:
                break
            url=target
        return trail


def sources():
    with (config.ROOT/"resources/companies.csv").open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))


def supplied(row):
    return list(dict.fromkeys(u for u in [row["lead_url"],*row["alternate_urls"].split("|")] if u))


async def main():
    if config.hosted():
        raise SystemExit("Run in the local workspace.")
    from importlib.util import find_spec
    if not find_spec("protego"):
        raise SystemExit("Install the pinned Protego dependency for the audit.")
    (_ROOT/"pages").mkdir(exist_ok=True,parents=True)
    out=_ROOT/"observations.jsonl"
    done=set()
    if out.is_file():
        for line in out.read_text(encoding="utf-8").splitlines():
            try:
                done.add(json.loads(line)["seed"])
            except (KeyError,ValueError):
                pass
    review=Review()
    urls=list(dict.fromkeys(url for r in sources() for url in supplied(r)))
    async def one(url):
        trail=await review.inspect(url)
        return dict(seed=url,trail=trail,checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    with out.open("a",encoding="utf-8") as f:
        for completed in asyncio.as_completed([one(url) for url in urls if url not in done]):
            row=await completed
            print(json.dumps(row),file=f,flush=True)
            done.add(row["seed"])
            if len(done)%50==0 or len(done)==len(urls):
                print(len(done),"of",len(urls),flush=True)


if __name__=="__main__":
    asyncio.run(main())

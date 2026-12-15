"""Check other same-employer opportunities after a snapshot produced no direct posting links."""

import asyncio
import csv
from collections import defaultdict
import gzip
import json
import re
from urllib.parse import urlsplit
from jobfinder import source_watch as sw
from tools import review_company_sources as review

base = sw.root()


def norm(s):
    return re.sub("[^a-z0-9]", "", s.casefold())


def key(u):
    return u.rstrip("/").casefold()


def plan():
    extra = defaultdict(set)
    if (base / "excel-employers.json").is_file():
        for label, link in json.loads((base / "excel-employers.json").read_text()):
            if label and link and isinstance(label, str) and isinstance(link, str):
                extra[norm(label)].add(link)
    prior = {r["seed"]: r for r in sw.records(base / "live.jsonl")}
    known = {key(p["url"]) for r in prior.values() for p in r["trail"]}
    checked = {r["seed"]: r for r in sw.records(base / "indexed-observations.jsonl")}
    plan = {}
    with (base.parent / "company-search-coverage.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row["coverage"] != "Page indexed":
                continue
            name = row["company"]
            options = []
            note = "No other safe employer path"
            for seed in (row["primary_link"], *row["alternate_links"].split("|")):
                if not seed or sw._manual(seed) or seed not in prior:
                    continue
                trail = prior[seed]["trail"]
                if sw._cooldown(prior[seed]):
                    note = "Access restriction or cooldown"
                    continue
                pages = [p for p in trail if p.get("file") and review.related(seed, p["url"])]
                for p in reversed(pages):
                    u = p["url"]
                    links = list(p.get("links", []))
                    links.extend(sorted(extra[norm(name)]))
                    parts = urlsplit(u)
                    if (
                        not row["identity_flags"]
                        and not review.board(u)
                        and not re.search(
                            r"(?:myworkdayjobs|fa\.oraclecloud|linkedin|zoho|smartrecruiters|greenhouse|lever\.co|keka\.com|icims|successfactors|jobvite|talentify|ashbyhq|workable|breezy\.hr|naukri)",
                            parts.netloc,
                        )
                    ):
                        if not parts.path.strip("/") or not re.search(
                            "career|job|join|work-with", parts.path, re.I
                        ):
                            links.extend(["/careers", "/jobs"])
                        else:
                            links.extend(["/jobs", "/careers"])
                    for raw in links:
                        q = review._safe_url(u, raw)
                        if (
                            q
                            and key(q) not in known
                            and not sw._manual(q)
                            and review.related(seed, q)
                            and re.search(
                                "job|career|join|hiring|openings|vacanc|position|work-with", q, re.I
                            )
                            and not re.search(
                                "login|signup|apply-now|upload|register|resume|subscribe|share|facebook|instagram",
                                q,
                                re.I,
                            )
                        ):
                            options.append(q)
            plan[name] = (list(dict.fromkeys(options))[:2], note)
    return plan, checked


def useful(row):
    for p in row["trail"]:
        if p.get("boards") and p.get("file"):
            return True
        if not p.get("file"):
            continue
        with gzip.open(base / "live-pages" / p["file"], "rt", encoding="utf8") as stream:
            html = stream.read(2000000)
        title = re.search(r"<title[^>]*>(.{0,230}?)</title>", html, re.S | re.I)
        if title and re.search(
            "404|not found|denied|forbidden|unavailable|captcha|error", title[1], re.I
        ):
            continue
        if re.search(
            r"JobPosting|View (?:all )?jobs|Job openings|open (roles|positions)|join (?:our|the) team|current (vacancies|openings)|apply (?:now|for this job)|search jobs|job requisition",
            html,
            re.I,
        ):
            return True
        if title and re.search(
            r"\b(careers|vacancies|jobs|opportunities|work with us|open positions|join us)\b",
            title[1],
            re.I,
        ):
            return True
    return False


async def main():
    jobs, ledger = plan()
    print(
        "Companies",
        len(jobs),
        "with candidates",
        sum(bool(o) for o, _ in jobs.values()),
        flush=True,
    )
    fetch = review.Review(on_read=sw._save_html, concurrency=6)
    work = list(jobs.items())
    receipts = []
    matches = {}
    with (base / "indexed-observations.jsonl").open("a", encoding="utf8") as results:

        async def run():
            while work:
                name, (urls, note) = work.pop()
                tried = []
                for url in urls:
                    if url not in ledger:
                        record = dict(
                            seed=url, checked_at=sw._stamp(), trail=await fetch.inspect(url)
                        )
                        ledger[url] = record
                        print(json.dumps(record), file=results, flush=True)
                    r = ledger[url]
                    tried.append(url)
                    if useful(r):
                        matches[name] = [url]
                        note = "Additional hiring page"
                        break
                    note = " | ".join(p["state"] for p in r["trail"])
                    if sw._cooldown(r):
                        break
                receipts.append((name, " | ".join(tried), note))
                if len(receipts) % 25 == 0:
                    sw._write(base / "additional-sites.json", matches)
                    print("checked", len(receipts), "additional", len(matches), flush=True)

        await asyncio.gather(*(run() for _ in range(10)))
    sw._write(base / "additional-sites.json", matches)
    with (base.parent / "indexed-careers.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(("Company", "Additional URLs", "Outcome"))
        w.writerows(sorted(receipts))
    print("complete", len(receipts), len(matches))


if __name__ == "__main__":
    asyncio.run(main())

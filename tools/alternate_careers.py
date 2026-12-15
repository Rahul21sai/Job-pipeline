"""Local one-off review of unresolved employer links. Never writes to the jobs DB."""
from __future__ import annotations

import asyncio
from collections import defaultdict
import csv
import gzip
import json
import re
from urllib.parse import urljoin, urlsplit

from jobfinder import config, source_watch as watch
from tools import review_company_sources as review

RESOLVED = {"Connected", "Potential openings", "Page indexed"}
DENIED = re.compile(r"403|401|429|Robots|Rate limited|Manual access|Restricted|public addresses", re.I)
# Only when the employer itself redirected here. Never infer a new domain
# from the spelling of a company or probe an unrelated board tenant.
REDIRECT_HOSTS = {
    "Bharti Airtel": "careers.airtel.com", "GeeksforGeeks": "geeksforgeeks.zohorecruit.in",
    "PayPal": "careers.pypl.com", "Wayfair": "www.aboutwayfair.com",
    "IDFC FIRST Bank": "www.idfcfirst.bank.in", "Freshdesk (Freshworks)": "www.freshworks.com",
    "Indium Software": "www.indium.tech", "Shipsy": "www.shipsy.ai",
    "Techwave Consulting": "www.techwave.com", "Zoom Video": "www.zoom.com",
    "Square": "squareup.com", "NIIT Technologies (now NIIT)": "www.niit.ai",
    "Oberoi Hotels": "www.oberoigroup.com", "Lucidchart": "lucid.co",
}
# Independent public employment sites cited in the audit. The corporate site
# and jobs site may have different policies. Review each origin independently.
EMPLOYMENT_SITES = {
    "Citibank": "https://jobs.citi.com/location/india/27866/1269750/2/1",
    "DeepMind": "https://deepmind.google/careers/",
    "Jio": "https://careers.jio.com/",
    "Oracle": "https://careers.oracle.com/en/sites/jobsearch/jobs?hl=en-IN",
    "SAP": "https://jobs.sap.com/en/jobs/?location=Bengaluru",
    "Snap Inc.": "https://careers.snap.com/jobs?lang=ta-IN&location=Mumbai",
    "TikTok": "https://lifeattiktok.com/search",
}

# Exact pages checked against the employer-provided path, identity and visible
# content. A successful HTTP response alone never promotes a page.
APPROVED = {
    "Aegis Soft Tech": "https://www.aegissofttech.com/careers",
    "Airmeet": "https://www.airmeet.com/hub/career/",
    "Booking.com": "https://careers.booking.com/",
    "Broadcom": "https://www.broadcom.com/company/careers",
    "Cashify": "https://www.cashify.in/career",
    "Citibank": EMPLOYMENT_SITES["Citibank"],
    "Computools": "https://computools.com/careers/",
    "DLF": "https://www.dlf.in/career-page.php",
    "Dabur": "https://www.dabur.com/join-us/explore-opportunities",
    "EaseMyTrip": "https://www.easemytrip.com/career.html",
    "Games24x7": "https://www.games24x7.com/life",
    "HDFC Life": "https://www.hdfclife.com/hdfc-careers/",
    "InData Labs": "https://indatalabs.com/careers",
    "KredX": "https://www.kredx.com/join-our-team",
    "Leverage Edu": "https://leverageedu.com/work-with-us/",
    "Lucidchart": "https://lucid.co/careers",
    "Lupin": "https://careers.lupin.com/",
    "Magicpin": "https://magicpin.in/careers",
    "MamaEarth": "https://honasa.in/pages/careers",
    "Moglix": "https://www.moglix.com/career",
    "Oberoi Hotels": "https://www.oberoigroup.com/careers/occ",
    "Optimizely Consulting Services": "https://careers.optimizely.com/",
    "OutSystems": "https://www.outsystems.com/careers",
    "Publicis Sapient": "https://careers.publicissapient.com/",
    "Rupeezy": "https://rupeezy.in/career",
    "Shipsy": "https://www.shipsy.ai/careers",
    "Skyscanner": "https://www.skyscanner.net/jobs/current-jobs",
    "Snap Inc.": EMPLOYMENT_SITES["Snap Inc."],
    "TVS Motor": "https://www.tvsmotor.com/about-us/careers/overview",
    "Techwave Consulting": "https://www.techwave.com/join-us/",
    "Teleperformance": "https://www.tp.com/en-us/careers/choose-tp/",
    "Wayfair": "https://www.aboutwayfair.com/careers",
    "Wix": "https://careers.wix.com/",
    "Zopper": "https://www.zopper.com/about-us/careers",
}


def unresolved(base):
    with (base.parent / "company-search-coverage.csv").open(encoding="utf-8-sig", newline="") as f:
        return [row for row in csv.DictReader(f) if row["coverage"] not in RESOLVED]


def links(row):
    return [url.strip() for url in (row["primary_link"], *row["alternate_links"].split("|")) if url.strip()]


def proposals(row, live):
    if row["company"] in EMPLOYMENT_SITES:
        yield EMPLOYMENT_SITES[row["company"]]
    if row["identity_flags"]:
        return
    for seed in links(row):
        record = live.get(seed, {})
        trail = record.get("trail", [])
        if not trail or any(DENIED.search(p["state"]) for p in trail):
            continue
        last = trail[-1]
        redirect = last.get("redirect")
        if redirect and urlsplit(redirect).hostname == REDIRECT_HOSTS.get(row["company"]):
            yield redirect
        if redirect and not review.related(seed, redirect):
            continue
        for page in trail:
            for target in page.get("links", []):
                if review.related(seed, target):
                    yield target
        if review.board(seed) or watch._manual(seed):
            continue
        if last["state"] in ("ConnectError", "ConnectTimeout", "ReadTimeout"):
            # Public company host only. Try a single canonical variant.
            hostname = urlsplit(seed).hostname
            if hostname and hostname.startswith("www.") and hostname.count(".") >= 2:
                target = "https://" + hostname[4:] + "/careers"
                if review.related(seed, target):
                    yield target
        if urlsplit(seed).path.strip("/"):
            yield urljoin(seed, "/")
        for path in ("/careers", "/jobs"):
            yield urljoin(seed, path)


async def capture(rows, base, *, independent_only=False):
    live = {r["seed"]: r for r in watch.records(base / "live.jsonl")}
    out = base / "alternate-observations.jsonl"
    previous = list(watch.records(out))
    known = {p["url"].rstrip("/") for r in [*live.values(), *previous] for p in r["trail"]}
    restricted = {urlsplit(p["url"]).hostname for r in [*live.values(), *previous]
                  for p in r["trail"] if DENIED.search(p["state"])}
    class CachedReview(review.Review):
        async def _one(self, url):
            if url in self.pages:
                return self.pages[url]
            if urlsplit(url).hostname in restricted or watch._manual(url):
                raise review.watch.WatchError("Prior access restriction.")
            return await super()._one(url)
    client = CachedReview(on_read=watch._save_html, concurrency=8)
    client.pages.update({p["url"]: p for r in [*live.values(), *previous] for p in r["trail"]})
    (base / "live-pages").mkdir(exist_ok=True)
    requests = defaultdict(list)
    for row in rows:
        for url in proposals(row, live):
            if independent_only and url != EMPLOYMENT_SITES.get(row["company"]):
                continue
            target = review._safe_url(url, url)
            if (not target or watch._manual(target) or target.rstrip("/") in known
                    or urlsplit(target).hostname in restricted):
                continue
            if target not in requests[row["company"]]:
                requests[row["company"]].append(target)
    print("Candidate employers", len(requests), "previous attempts", len(previous), flush=True)
    work = list(requests.values())
    with out.open("a", encoding="utf8") as f:
        async def worker():
            while work:
                for target in work.pop()[:3]:
                    if target.rstrip("/") in known or urlsplit(target).hostname in restricted:
                        continue
                    known.add(target.rstrip("/"))
                    trail = await client.inspect(target)
                    record = dict(seed=target, checked_at=watch._stamp(), trail=trail)
                    for page in trail:
                        known.add(page["url"].rstrip("/"))
                        if DENIED.search(page["state"]):
                            restricted.add(urlsplit(page["url"]).hostname)
                    print(json.dumps(record), file=f, flush=True)
                    if any(p["state"] == "Read" and review._CAREER.search(p["url"]) for p in trail):
                        break
        await asyncio.gather(*(worker() for _ in range(12)))
    print("Capture complete", flush=True)


def publish(rows, base):
    from jobfinder.page_index import visible, _cell
    from collections import Counter
    out = base / "alternate-observations.jsonl"
    observations = {r["seed"]: r for r in watch.records(out)}
    live = {r["seed"]: r for r in watch.records(base / "live.jsonl")}
    research = {}
    if (base / "companies.jsonl").is_file():
        research = {r["company"]: r for r in map(json.loads, (base / "companies.jsonl").read_text(
            encoding="utf8").splitlines())}
    aliases = {"Gartner": "Gartner Inc. (Advisory & Technology Services)", "Abbott": "Abbott India",
               "Lucid Software": "Lucidchart"}
    boards = {aliases.get(r["company"], r["company"]): r for r in watch._read(
        config.ROOT / "data/targets/alternate_boards.json")}
    boards["Amazon India"] = dict(provider="amazon", slug="", evidence="https://www.amazon.jobs/en/")
    accepted, receipt_rows = {}, []
    with out.open("a", encoding="utf8") as stream:
        for row in rows:
            name = row["company"]
            candidates = list(dict.fromkeys(review._safe_url(u, u) for u in proposals(row, live)))
            attempts = [observations[url] for url in candidates if url in observations]
            history = research.get(name, {})
            board = boards.get(name, {})
            board_id = (board.get("provider", "") + ":" + board.get("slug", "")).rstrip(":")
            approved = APPROVED.get(name)
            states = list(dict.fromkeys(p["state"] for r in attempts for p in r["trail"]))
            for obs in attempts:
                for i, page in enumerate(obs["trail"]):
                    if not approved or page["url"] != approved or page["state"] != "Read":
                        continue
                    if not re.fullmatch(r"[0-9a-f]{64}\.html\.gz", page.get("file", "")):
                        continue
                    with gzip.open(base / "live-pages" / page["file"], "rt", encoding="utf8") as f:
                        title, body = visible(f.read(2 * 1024 * 1024))
                    if len(body) < 60 or re.search("page not found|access denied|captcha", title, re.I):
                        continue
                    accepted[name] = [approved]
                    # Reuse the observed public response under the precise
                    # careers-page seed without refetching the corporate home.
                    if approved not in observations:
                        child = dict(seed=approved, checked_at=obs["checked_at"], trail=obs["trail"][i:],
                                     captured_from=obs["seed"])
                        print(json.dumps(child), file=stream)
                        observations[approved] = child
            if board_id:
                status, reason = "Employer board", "Verified public employer board. Check source health for current results."
            elif name in accepted:
                status, reason = "Careers page", "Reviewed employer hiring page. This does not confirm open positions."
            elif row["identity_flags"]:
                status, reason = "Identity review", "Shared link or conflicting domains. No employer mapping approved."
            elif DENIED.search(row["page_details"]) or any(DENIED.search(state) for state in states):
                status, reason = "Restricted", "Prior access, robots, network safety or rate restriction retained."
            elif not attempts:
                status, reason = "No independent link", "No verified alternate. Redirect, account requirement or unresolved domain."
            elif "Read" in states:
                status, reason = "Unconfirmed page", "No confirmed hiring page with usable public text."
            else:
                status, reason = "Unavailable", "No readable alternative. See attempt details."
            receipt_rows.append(dict(company=name, original_status=row["coverage"], source=row["primary_link"],
                original_check=row["page_details"], flags=row["identity_flags"],
                prior_directories=" | ".join(history.get("directory_checks", [])),
                prior_candidates=" | ".join(history.get("directory_candidates", [])),
                attempted_urls=" | ".join(a["seed"] for a in attempts), attempt_details=" | ".join(states),
                checked_utc=max((a["checked_at"] for a in attempts), default=row["page_checked_utc"]),
                status=status, reason=reason, employer_board=board_id, board_evidence=board.get("evidence", ""),
                confirmed_page=" | ".join(accepted.get(name, []))))
    with (base.parent / "alternate-careers.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=receipt_rows[0])
        writer.writeheader()
        writer.writerows({k: _cell(v) for k, v in r.items()} for r in receipt_rows)
    watch._write(base / "alternate-sites.json", accepted)
    print(len(receipt_rows), "reviewed", len(accepted), "pages", Counter(r["status"] for r in receipt_rows))
    print("Excluded", sorted(set(APPROVED) - set(accepted)))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if config.hosted():
        raise SystemExit("Local workspace only")
    folder = watch.root()
    batch = unresolved(folder)
    if not args.report_only:
        asyncio.run(capture(batch, folder))
    publish(batch, folder)

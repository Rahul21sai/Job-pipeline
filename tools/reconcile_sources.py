"""Join the one-off public page review to the current local employer inventory.

Run python -m tools.reconcile_sources to refresh the local CSV and dashboard.
This makes no external requests and never enables, imports or changes a board.
"""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re

from jobfinder import config, coverage
from tools.review_company_sources import sources, supplied

# A reviewed public hiring link can lead to the parent company's board.
# Shared domains and similar brand names are insufficient on their own.
REVIEWED_LINKS = {
    ("Simform", "https://www.simform.com"): "static:simform",
    ("Saviant Consulting", "https://www.saviantconsulting.com"): "static:saviant",
    ("Wise Platform", "https://www.wise.jobs"): "smartrecruiters:Wise",
    # Exact supplied names and domains only. The current name stays on the card.
    ("CSS Corp", "https://www.csscorp.com"): "static:movate",
    ("Instabase", "https://www.instabase.com/careers"): "greenhouse:superapp",
    ("Atos SE", "https://www.atos.net"): "static:atos-in",
    ("Oracle", "https://www.oracle.com"): "himalayas:oracle-corporation",
    ("Cognizant Technology Solutions (Services)", "https://www.cognizant.com"): "himalayas:cognizant",
    ("Coforge (formerly NIIT Tech spin/related)", "https://www.coforge.com"): "greenhouse:encora10",
    ("Mindtree", "https://www.mindtree.com"): "static:ltm-in",
    # The public search and individual detail must both name the technology category.
    ("Boston Consulting Group (BCG) – Technology Services", "https://www.bcg.com"): "static:bcg-technology",
    ("CredAvenue", "https://www.go-yubi.com/careers"): "zoho-in:go-yubi",
    ("EarlySalary", "https://fibe.in/careers"): (
        "static:fibe-software-engineer", "static:fibe-qa-lead-automation-and-manual-testing",
    ),
    ("ConvertKit", "https://convertkit.com"): "ashby:kit",
    ("Herjavec Group", "https://www.herjavecgroup.com"): "lever:cyderes",
    ("LogMeIn", "https://www.logmein.com"): "workday:goto",
    ("Zeta Suite", "https://careers.zeta.tech"): "lever:zeta",
    ("HCL Technologies", "https://www.hcltech.com"): "himalayas:hcltech",
    ("Reliance Jio", "https://careers.jio.com"): "static:jio",
    ("Quizizz", "https://quizizz.com"): "lever:Wayground",
    ("Sendinblue", "https://www.sendinblue.com"): "lever:brevo",
    ("EY (Ernst & Young)", "https://www.ey.com"): "static:ey-in",
    ("L&T Technology Services (LTTS)", "https://www.ltts.com"): "static:ltts",
    ("Mindtree (LTIMindtree)", "https://www.ltimindtree.com"): "static:ltm-in",
    ("Lucidchart", "https://www.lucidchart.com"): "greenhouse:lucidsoftware",
    ("Abbott India", "https://www.jobs.abbott"): "workday:abbott",
    ("Amazon India", "https://www.amazon.jobs/en"): "amazon",
    ("Gartner Inc. (Advisory & Technology Services)", "https://www.gartner.com"): "workday:gartner",
    ("Instapage", "https://instapage.com"): "lever:airslate",
    ("Innovaccer", "https://innovaccer.com/careers"): "workable:innovaccer-analytics",
    ("Zifo RnD Solutions", "https://www.zifo.com"): "workable:zifo",
    ("Hindustan Unilever", "https://careers.unilever.com/india"): "workday:unilever",
    ("Hyland Software", "https://www.hyland.com"): "static:hyland",
    ("Netcompany Group", "https://www.netcompany.com"): "smartrecruiters:Netcompany1",
    ("NTT DATA", "https://www.nttdata.com"): "workday:nttglobaldatacenters",
    ("WNS Global Services", "https://www.wns.com"): "smartrecruiters:WNSGlobalServices144",
    ("Starling Bank", "https://www.starlingbank.com/careers"): "workable:starling-bank",
    ("ELEKS – Global Services & Solutions", "https://www.eleks.com"): "lever:eleks",
    ("Itransition Group", "https://www.itransition.com"): "static:itransition",
    ("Optiv Security Inc.", "https://www.optiv.com"): "workday:optiv",
    ("Zensar Technologies", "https://www.zensar.com"): "oracle:fa-etvl-saasfaprod1",
    ("Sutherland Global Service", "https://www.sutherlandglobal.com"): "smartrecruiters:Sutherland",
    ("Sutherland Global Services", "https://www.sutherlandglobal.com"): "smartrecruiters:Sutherland",
}


def label(text):
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def read_lines(file: Path):
    if not file.exists():
        return
    with file.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def reason(pages, boards, flags):
    states = list(dict.fromkeys(p["state"] for p in pages if p.get("state")))
    if flags:
        return "Review identity", "Check the employer first. " + flags.replace("|", ", ").replace("_", " ").capitalize() + "."
    if any(b.startswith("darwinbox:") for b in boards):
        return "Access limited", "The Darwinbox robots request redirected to a login page. Check openings manually."
    if "lever:dreamsports" in boards:
        return "Board review", "The employer still links to a Lever board that returned HTTP 404."
    if boards:
        return "Board review", "Unconfirmed or unsupported hiring link. " + ", ".join(boards)
    if not states:
        return "Unchecked", "No page check recorded yet."
    if any("Robots" in state or "403" in state or "401" in state or state == "Rate limited" for state in states):
        return "Access limited", " · ".join(s for s in states if s not in ("Read", "Redirect"))
    if "Read" in states:
        details = [s for s in states if s not in ("Read", "Redirect")]
        if details:
            return "Needs review", "Could not verify a linked page. " + " · ".join(details)
        return "Manual research", "Page read. No verified public listings feed detected."
    if "Redirect" == states[-1]:
        return "Needs review", "Redirect destination needs confirmation."
    return "Needs review", " · ".join(s for s in states if s != "Redirect")


def reconcile(rows, observations, targets, directory=(), decisions=None):
    decisions = decisions or {}
    by_url, by_label, checks = defaultdict(list), defaultdict(list), defaultdict(list)
    active = {t["id"]: t for t in targets if t["state"] != "unsupported"}
    for observation in observations:
        by_url[observation["seed"]].append(observation)
    for target in targets:
        if target["state"] != "unsupported" and label(target["company"]):
            by_label[label(target["company"])].append(target)
    for record in directory:
        checks[record["slug"]].append(record)
    for row in rows:
        name = row["company"]
        urls = supplied(row)
        evidence = [r for u in urls for r in by_url[u]]
        pages = [page for r in evidence for page in r["trail"]]
        found = sorted({":".join(k.replace("greenhouse-eu:", "greenhouse:").split(":")[:2])
                        for page in pages for k in page["boards"] if k != "workable:j"})
        keys = by_label.get(label(name), [])
        reviewed = REVIEWED_LINKS.get((name, urls[0].rstrip("/")), ())
        for key in (reviewed,) if isinstance(reviewed, str) else reviewed:
            if key in active and all(board["id"] != key for board in keys):
                keys = [*keys, active[key]]
        state, note = reason(pages, found, row["review_flags"])
        if keys:
            state = "Connected"
            note = " · ".join(f"{t['id']} ({t['state']})" for t in keys)
            if row["review_flags"]:
                note += ". Check alternate or shared links separately."
        matched = checks.get(label(name), [])
        candidates = [r["provider"] + ":" + r["slug"] for r in matched if r["status"] == "listings"]
        exclusions = [k + " — " + decisions[k] for k in dict.fromkeys(found + candidates)
                      if isinstance(decisions.get(k), str)]
        if exclusions and not keys:
            note += " " + " ".join(exclusions)
        yield dict(company=name, url=urls[0], category=row["source_categories"],
                   alternate_urls=row["alternate_urls"], review_flags=row["review_flags"],
                   state=state, note=note, targets=[r["id"] for r in keys],
                   jobs=sum(t["jobs"] for t in keys), india=sum(t["india"] for t in keys),
                   checked_at=max((r["checked_at"] for r in evidence), default=""),
                   source_checked_at=max((r["checked_at"] or "" for r in keys), default=""),
                   links_checked=len({r["seed"] for r in evidence}), links_supplied=len(urls),
                   page_results=list(dict.fromkeys(page["state"] for page in pages)),
                   hiring_links=found, directory_checks=[r["provider"] + "=" + str(r["status"]) for r in matched],
                   directory_candidates=candidates, review_decisions=exclusions)


def write_csv(path, records):
    def cell(value):
        if isinstance(value, list):
            value = " | ".join(value)
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(records[0]))
        writer.writeheader()
        for row in records:
            writer.writerow({key: cell(value) for key, value in row.items()})
    tmp.replace(path)


def main():
    if config.hosted():
        raise SystemExit("This report is local only.")
    root = config.ROOT / "private" / "company-review"
    observations = [r for file in ("observations.jsonl", "followups.jsonl")
                    for r in read_lines(root / file)]
    dirs = [r for path in sorted(root.glob("*-directory.jsonl")) for r in read_lines(path)]
    targets = coverage.status()["targets"]
    decisions = root / "decisions.json"
    notes = json.loads(decisions.read_text(encoding="utf-8-sig")) if decisions.is_file() else {}
    rows = list(reconcile(sources(), observations, targets, dirs, notes))
    if not observations or not targets or not rows:
        raise SystemExit("Complete the page and source checks first.")
    out = root / "companies.jsonl"
    tmp = out.with_suffix(".jsonl.tmp")
    tmp.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    tmp.replace(out)
    write_csv(root.parent / "company-coverage.csv", rows)
    write_csv(root.parent / "current-source-health.csv", targets)
    print("Distinct supplied links checked", len({r["seed"] for r in observations}))
    print("All labels", len(rows), dict(Counter(r["state"] for r in rows)))
    print("Careers pages", dict(Counter(r["state"] for r in rows if r["category"] == "careers_link")))
    print("Targets", len(targets), dict(Counter(t["state"] for t in targets)))


if __name__ == "__main__":
    main()

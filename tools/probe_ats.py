"""Map a company list to fetchable ATS job-board endpoints.

Only probes Greenhouse, Lever and Ashby. Those three return a clean 404 for an
unknown slug, so a hit is unambiguous. SmartRecruiters and Breezy are excluded
on purpose: both answer 200 with an empty result set for *any* slug, including
nonsense, so probing them cannot distinguish "not a customer" from "no openings"
and would manufacture false positives.

Validation is on job count, never on HTTP status. Ashby in particular answers
200 with an empty array both for an unknown token and when it is rate-limiting.

Usage:
    python bin/probe_ats.py data/targets/companies.json data/targets/ats_map.json
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request

# An honest User-Agent with a contact address: this is public, vendor-documented
# data, and identifying the client removes any "deceptive access" reading.
UA = ("jobfinder-personal/0.1 (personal job search; "
      "public ATS directory probe)")
DELAY = 0.2       # polite gap between requests
TIMEOUT = 20

INDIA = re.compile(
    r"\b(india|bengaluru|bangalore|hyderabad|pune|chennai|gurgaon|gurugram|"
    r"noida|delhi|mumbai|kolkata|ahmedabad|trivandrum|kochi|coimbatore)\b",
    re.I,
)


def slugs(name: str) -> list[str]:
    """Candidate board slugs for a company name, best guess first.

    ATS slugs frequently do not match the company name at all, so this only
    catches the easy majority; the rest need the apply-URL host read by hand.
    """
    n = name.lower()
    n = re.sub(r"\(.*?\)", " ", n)                       # drop parentheticals
    n = re.sub(r"\b(inc|llc|ltd|limited|corp|corporation|technologies|"
               r"technology|software|systems|labs|group|holdings|co|plc|"
               r"pvt|private|the)\b", " ", n)
    n = re.sub(r"[^a-z0-9 ]+", " ", n).strip()
    if not n:
        return []
    parts = n.split()
    out = ["".join(parts)]
    if len(parts) > 1:
        out += ["-".join(parts), parts[0]]
    seen, uniq = set(), []
    for s in out:
        if s and s not in seen and len(s) >= 2:
            seen.add(s)
            uniq.append(s)
    return uniq[:3]


def get(url: str, data: bytes | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA,
        "Accept": "application/json",
        **({"Content-Type": "application/json"} if data else {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception:
        return 0, b""


def count_india(jobs: list, *loc_keys: str) -> int:
    n = 0
    for j in jobs:
        blob = ""
        for k in loc_keys:
            v = j.get(k)
            if isinstance(v, dict):
                v = v.get("name") or v.get("locationName") or ""
            if isinstance(v, list):
                v = " ".join(
                    (x.get("name", "") if isinstance(x, dict) else str(x))
                    for x in v
                )
            blob += f" {v or ''}"
        if INDIA.search(blob):
            n += 1
    return n


def probe(slug: str) -> dict | None:
    # Greenhouse - officially documented as public, no auth on GET.
    st, body = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    if st == 200 and body:
        try:
            jobs = json.loads(body).get("jobs", [])
        except Exception:
            jobs = []
        if jobs:
            return {"ats": "greenhouse", "slug": slug, "total": len(jobs),
                    "india": count_india(jobs, "location", "offices"),
                    "endpoint": f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"}
    time.sleep(DELAY)

    # Lever - its own postings-api repo states published jobs "may be scraped
    # by third parties".
    st, body = get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if st == 200 and body:
        try:
            jobs = json.loads(body)
        except Exception:
            jobs = []
        if isinstance(jobs, list) and jobs:
            return {"ats": "lever", "slug": slug, "total": len(jobs),
                    "india": count_india(jobs, "categories"),
                    "endpoint": f"https://api.lever.co/v0/postings/{slug}?mode=json"}
    time.sleep(DELAY)

    # Ashby - 200 + [] means unknown token OR rate limited, so an empty list is
    # never treated as a hit.
    st, body = get(
        f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    if st == 200 and body:
        try:
            jobs = json.loads(body).get("jobs", [])
        except Exception:
            jobs = []
        if jobs:
            return {"ats": "ashby", "slug": slug, "total": len(jobs),
                    "india": count_india(jobs, "location", "secondaryLocations"),
                    "endpoint": f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"}
    return None


def main() -> int:
    src, dst = sys.argv[1], sys.argv[2]
    companies = json.load(open(src, encoding="utf-8"))
    found, misses = [], []

    for i, c in enumerate(companies, 1):
        name = c["name"]
        hit = None
        for s in slugs(name):
            hit = probe(s)
            if hit:
                break
            time.sleep(DELAY)
        if hit:
            hit["company"] = name
            hit["sources"] = c.get("sources", [])
            found.append(hit)
            flag = f"  IN:{hit['india']}" if hit["india"] else ""
            print(f"[{i:3}/{len(companies)}] HIT  {name:32} "
                  f"{hit['ats']:10} {hit['slug']:24} {hit['total']:4} jobs{flag}",
                  flush=True)
        else:
            misses.append(name)
            if i % 25 == 0:
                print(f"[{i:3}/{len(companies)}] ... {len(found)} hits so far",
                      flush=True)

    found.sort(key=lambda h: (-h["india"], -h["total"]))
    json.dump({"found": found, "not_found": misses},
              open(dst, "w", encoding="utf-8"), indent=1, ensure_ascii=False)

    print(f"\n{'=' * 78}")
    print(f"probed {len(companies)} companies -> {len(found)} boards, "
          f"{len(misses)} unresolved")
    print(f"boards with India roles: {sum(1 for h in found if h['india'])}")
    print(f"total India roles reachable: {sum(h['india'] for h in found)}")
    print(f"wrote {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

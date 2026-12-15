"""Optional exact-name cross-check for public job boards missed by the link audit.

Like tools/probe_ats.py this only reads public job listings. One exact label
per company, one serial worker per provider. Results are research candidates
only. No role or board is imported, even if a board has a matching name.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import re
import time

import requests

from jobfinder import config
from jobfinder.discover import ats_boards
from tools.review_company_sources import _ROOT, sources


def token(name):
    return re.sub("[^a-z0-9]", "", name.lower())


def candidates(existing, companies):
    active = {token(r["company"]) for r in existing if r["state"] in ("jobs", "empty")}
    blocked = {r["id"].lower() for r in existing}
    for slug in sorted({token(r["company"]) for r in companies} - active):
        if 2 <= len(slug) <= 70 and not slug.isdigit():
            yield slug, blocked


def check(session, provider, slug):
    url = getattr(ats_boards, provider.upper() + "_URL").format(token=slug)
    with session.get(url, timeout=(5, 12), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            # Drain small error responses to reuse TLS connections for directory misses.
            for index, _ in enumerate(response.iter_content(8192)):
                if index >= 3:
                    break
            return {"status": response.status_code}
        data = bytearray()
        for chunk in response.iter_content(64 * 1024):
            data.extend(chunk)
            if len(data) > 24 * 1024 * 1024:
                return {"status": "size_limit"}
        content = json.loads(data)
    jobs = content.get("jobs") if isinstance(content, dict) else content
    if not isinstance(jobs, list):
        return {"status": "invalid"}
    if not jobs:
        return {"status": "empty"}
    sample = jobs[0]
    if not isinstance(sample, dict):
        return {"status": "invalid"}
    desc = str(sample.get("descriptionPlain") or sample.get("descriptionPlainText") or "")
    return {"status": "listings", "count": len(jobs), "endpoint": url,
            "company": sample.get("company_name"), "text": " ".join(desc.split())[:350],
            "links": [j.get("absolute_url") or j.get("hostedUrl") or j.get("jobUrl")
                      for j in jobs[:3] if isinstance(j, dict)]}


def run(provider, tokens):
    file = _ROOT / f"{provider}-directory.jsonl"
    done = set()
    if file.exists():
        saved = {}
        for line in file.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row["status"] not in ("ConnectionError", "ConnectTimeout", "ReadTimeout", "SSLError",
                                     500, 502, 503, 504):
                saved[row["slug"]] = line
        tmp = file.with_suffix(".tmp")
        tmp.write_text("".join(line + "\n" for line in saved.values()), encoding="utf-8")
        tmp.replace(file)
        done.update(saved)
    with file.open("a", encoding="utf-8") as out, requests.Session() as session:
        session.trust_env = False
        session.headers.update({"User-Agent": config.USER_AGENT, "Accept": "application/json"})
        errors = 0
        for slug, blocked in tokens:
            if slug in done or f"{provider}:{slug}" in blocked:
                continue
            start = time.monotonic()
            try:
                result = check(session, provider, slug)
            except (ValueError, requests.RequestException) as exc:
                result = {"status": type(exc).__name__}
            print(json.dumps(dict(result, provider=provider, slug=slug,
                                  checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))),
                  file=out, flush=True)
            done.add(slug)
            if len(done) % 100 == 0:
                print(provider, len(done), flush=True)
            if result["status"] in (401, 403, 429):
                print(provider, "paused for access or rate limit", result["status"], flush=True)
                break
            errors = 0 if result["status"] in (404, "listings", "empty") else errors + 1
            if errors >= 6:
                print(provider, "paused for repeated errors", flush=True)
                break
            time.sleep(max(.2, .6 - (time.monotonic() - start)))


if __name__ == "__main__":
    if config.hosted():
        raise SystemExit("Use a local workspace.")
    _ROOT.mkdir(exist_ok=True, parents=True)
    report = json.loads((_ROOT.parent / "coverage.json").read_text(encoding="utf-8"))
    tokens = list(candidates(report["targets"], sources()))
    print("Public employer labels to cross-check", len(tokens), flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = [pool.submit(run, provider, tokens) for provider in ("greenhouse", "ashby", "lever")]
        for result in results:
            result.result()

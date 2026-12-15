"""Try a missed same-employer hiring link or retry a single transient page error."""
import asyncio
from datetime import datetime, timezone
import json

from tools.review_company_sources import Review, _ROOT, config, related
from tools.reconcile_sources import read_lines


def followups(rows):
    visited = {p["url"].rstrip("/") for row in rows for p in row["trail"]}
    for row in rows:
        seed, trail = row["seed"], row["trail"]
        if not trail or any(p["boards"] for p in trail):
            continue
        if any(s in p["state"] for p in trail for s in ("Robots", "Rate limited", "403", "401")):
            continue
        last = trail[-1]
        if last["state"] in ("ConnectError", "ReadTimeout", "ConnectTimeout", "Employer DNS lookup timed out."):
            yield seed, last["url"]
            continue
        other = [link for p in trail for link in p["links"] if link.rstrip("/") not in visited
                 and related(seed, link)]
        if other:
            yield seed, other[0]


async def main():
    if config.hosted():
        raise SystemExit("Use a local workspace.")
    file = _ROOT / "followups.jsonl"
    done = {r["seed"] for r in read_lines(file)}
    rows = list(read_lines(_ROOT / "observations.jsonl"))
    review = Review()

    async def attempt(seed, target):
        return dict(seed=seed, trail=await review.inspect(target),
                    checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))

    work = [attempt(seed, url) for seed, url in followups(rows) if seed not in done]
    print("Follow-ups", len(work))
    with file.open("a", encoding="utf-8") as out:
        for result in asyncio.as_completed(work):
            print(json.dumps(await result), file=out, flush=True)


if __name__ == "__main__":
    asyncio.run(main())

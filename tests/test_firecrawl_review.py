"""Firecrawl is never contacted by these tests."""
import asyncio
import json

import httpx
import pytest

from tools import firecrawl_review as fc


def test_local_file_only(tmp_path):
    with pytest.raises(fc.StopReview):
        fc.key(tmp_path)
    path = tmp_path / "firecrawl.env"
    path.write_text("FIRECRAWL_API_KEY=\n")
    with pytest.raises(fc.StopReview):
        fc.key(tmp_path)
    path.write_text("FIRECRAWL_API_KEY=example\n")
    assert fc.key(tmp_path) == "example"


def test_basic_render_redacts_errors_and_rejects_redirect():
    url = "https://example.org/careers"
    calls = []

    def respond(req):
        calls.append(str(req.url))
        if req.url.path.endswith("credit-usage"):
            return httpx.Response(200, json={"success": True, "data": {"remainingCredits": 1}})
        data = json.loads(req.content)
        assert not data["storeInCache"] and data["proxy"] == "basic"
        assert data["url"] == url and not data.get("headers")
        if len(calls) == 2:
            return httpx.Response(200, json={"success": True, "data": {
                "metadata": {"url": "https://another.org", "statusCode": 200}}})
        return httpx.Response(403, text="do-not-copy", headers={"Location": "https://another.org"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert fc._credits(client) == 1
        with pytest.raises(ValueError):
            fc._remote(client, url)
        with pytest.raises(fc.StopReview) as exc:
            fc._remote(client, url)
        assert "do-not-copy" not in str(exc.value)
        assert len(calls) == 3 and all(x.startswith("https://api.firecrawl.dev/v2/") for x in calls)


def test_local_default_and_paid_resume(tmp_path, monkeypatch):
    def item(name, priority):
        return dict(company=name, url=f"https://{name}.example.org/jobs",
                    seed=f"https://{name}.example.org/jobs", eligible=True, priority=priority)

    one, two = item("first", 2), item("second", 1)
    rows = [one, two, dict(one, eligible=False)]
    owners = {r["url"]: [(r["company"], "careers_link", "")] for r in rows}
    monkeypatch.setattr(fc.source_watch, "inventory", lambda: owners)
    monkeypatch.setattr(fc.crawler_inventory, "_candidates", lambda n, f, seed, *args: ([seed], ""))
    monkeypatch.setattr(fc, "_offline", lambda *args: {"leads": [], "boards": {}})
    calls = []

    async def allowed(*_):
        return True

    def remote(client, url):
        calls.append(url)
        return {"leads": [], "boards": {}}

    monkeypatch.setattr(fc, "_remote", remote)
    monkeypatch.setattr(fc, "_permitted", allowed)
    monkeypatch.setattr(fc, "_credits", lambda client: 1)
    stats = asyncio.run(fc.run(rows, tmp_path, tmp_path / "offline.jsonl"))
    assert stats["reviewed"] == 2 and stats["held"] == 1 and not calls
    path = tmp_path / "paid.jsonl"
    for _ in range(3):
        asyncio.run(fc.run(rows, tmp_path, path, client=object(), limit=3))
    assert calls == [two["url"], one["url"]]
    owners[one["url"]].append(("Unrelated", "careers_link", ""))
    assert not fc._eligible(one, owners, {}, set(), tmp_path)

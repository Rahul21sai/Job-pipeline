"""Offline review tests with no live requests or saved database."""
import csv
import gzip
import json

from tools import alternate_careers as audit


def employer(company="Example"):
    return dict(company=company, identity_flags="", coverage="Needs review", page_checked_utc="2026-12-15",
                primary_link="https://example.org/career-page", alternate_links="", page_details="404")


def test_an_ambiguous_or_blocked_seed_never_triggers_guesses():
    row = employer()
    seed = row["primary_link"]
    for state in ("Robots disallow this page.", "Unexpected HTTP status 403.", "Rate limited"):
        assert not list(audit.proposals(row, {seed: dict(trail=[dict(url=seed, state=state)])}))
    live = {seed: dict(trail=[dict(url=seed, state="Redirect", redirect="https://resale.example.net/")])}
    assert not list(audit.proposals(row, live))
    live[seed]["trail"] = [dict(url=seed, state="404")]
    assert list(audit.proposals(row, live)) == ["https://example.org/", "https://example.org/careers",
                                                 "https://example.org/jobs"]
    assert not list(audit.proposals(dict(row, identity_flags="shared_link"), live))


def test_reuse_exact_reviewed_child_only_with_visible_public_content(tmp_path, monkeypatch):
    monkeypatch.setattr(audit.config, "ROOT", tmp_path)
    base = tmp_path / "private/company-review"
    (base / "live-pages").mkdir(parents=True)
    row = employer()
    home, careers = "https://example.org/", "https://example.org/jobs"
    monkeypatch.setattr(audit, "APPROVED", {"Example": careers})
    original = dict(seed=row["primary_link"], trail=[dict(state="404", url=row["primary_link"])])
    (base / "live.jsonl").write_text(json.dumps(original))
    file = "a" * 64 + ".html.gz"
    captured = dict(seed=home, checked_at="2026-12-15", trail=[
        dict(url=home, state="Read"), dict(url=careers, state="Read", file=file)])
    out = base / "alternate-observations.jsonl"
    out.write_text(json.dumps(captured) + "\n")
    (base / "live-pages" / file).write_bytes(gzip.compress(b"<script>no visible content</script>"))
    audit.publish([row], base)
    assert audit.watch._read(base / "alternate-sites.json") == {}
    (base / "live-pages" / file).write_bytes(gzip.compress(
        b"<title>Example jobs</title><p>Join our team and explore more than twenty opportunities for developers.</p>"))
    audit.publish([row], base)
    audit.publish([row], base)
    assert audit.watch._read(base / "alternate-sites.json") == {"Example": [careers]}
    assert [r["seed"] for r in audit.watch.records(out)] == [home, careers]
    with (base.parent / "alternate-careers.csv").open(encoding="utf-8-sig") as f:
        assert next(csv.DictReader(f))["status"] == "Careers page"

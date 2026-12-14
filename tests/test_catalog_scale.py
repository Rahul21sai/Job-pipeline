"""A full scan holds more jobs than the early cache allowed. Reloads must stay cheap."""
import pytest

from jobfinder import catalog, config, eligibility, store
from jobfinder.discover.base import JobPosting

JOBS = 14_500  # Measured from one real scan of the registered sources.


@pytest.fixture
def full_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    catalog._PRESENTATIONS.clear()
    catalog._PROFILE_MATCHES.clear()
    with store.session() as db:
        store.save_market_catalog(db, [JobPosting(
            source="greenhouse:example", company="Example", title="Account Executive",
            location="Bengaluru", url=f"https://boards.greenhouse.io/example/jobs/{i}",
            board_posting_id=str(i)) for i in range(JOBS)], personal_fingerprints=set())
    yield
    catalog._PRESENTATIONS.clear()
    catalog._PROFILE_MATCHES.clear()


@pytest.mark.parametrize("view,work", [("for_you", "_personalize"), ("all", "_presentation")])
def test_reload_reuses_every_assessment(full_catalog, monkeypatch, view, work):
    calls = []
    original = getattr(catalog, work)
    monkeypatch.setattr(catalog, work, lambda *args: calls.append(1) or original(*args))
    options = dict(q="", role_family="", experience="", work_mode="", location="", limit=20, offset=0)
    first = catalog.catalog_jobs(view=view, **options)
    assert len(calls) == JOBS
    assert catalog.catalog_jobs(view=view, **options) == first
    assert len(calls) == JOBS


def test_target_titles_are_split_into_words_once():
    eligibility._role_tokens.cache_clear()
    profile = {"target_titles": ["Software Engineer", "Backend Engineer"]}
    for i in range(50):
        assert eligibility.matches_target_title(f"Software Engineer {i}", profile)
    assert eligibility._role_tokens.cache_info().misses <= 52

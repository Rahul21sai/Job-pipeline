"""Regression checks for geographic and employer boundaries in the source registry."""
from types import SimpleNamespace

from jobfinder.discover import extra_registry as registry


def test_saic_uses_the_reviewed_tenant_only_and_requires_a_us_location(monkeypatch):
    config = dict(provider="oracle", company="SAIC (USA)", site="CX", slug="eihu",
                  region="us8", evidence="https://jobs.saic.com/")
    board = registry._board(config)
    assert board.key == "oracle:eihu"
    for field, wrong in [("site", "CX_1"), ("slug", "other"), ("company", "SAIC"),
                         ("region", "us2"), ("region", "")]:
        assert registry._board(dict(config, **{field: wrong})) is None

    def listings(host, site, company, *, limit):
        assert (host, site, company, limit) == ("eihu.fa.us8.oraclecloud.com", "CX", "SAIC (USA)", 100)
        return [SimpleNamespace(location=x) for x in (
            "Austin, TX, United States", "Berlin, Germany", None, "US", "London, UK; Reston, VA, United States",
            "Anywhere, United States Minor Outlying Islands")]

    monkeypatch.setattr(registry.oracle_hcm, "jobs", listings)
    assert [j.location for j in board.fetch()] == [
        "Austin, TX, United States", "London, UK; Reston, VA, United States"]

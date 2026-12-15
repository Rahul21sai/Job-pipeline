"""Public Recruitee XML, including the single-wrapper variant."""
import pytest

from jobfinder.discover import extra_boards


@pytest.mark.parametrize("wrapper", ["{}", "<hash>{}</hash>"])
def test_recruitee_public_offers_variants(monkeypatch, wrapper):
    feed = """<offers type="array"><offer>
                  <id>9047</id><title>Engineer</title><city>Bengaluru</city>
                  <careers-url>https://example.recruitee.com/o/engineer</careers-url>
              </offer></offers>"""
    monkeypatch.setattr(extra_boards, "_read", lambda *_: wrapper.format(feed))
    [job] = extra_boards.recruitee("example", "Example")
    assert job.board_posting_id == "9047"
    assert job.url == "https://example.recruitee.com/o/engineer"


@pytest.mark.parametrize("xml", ["<hash><error/></hash>", "<hash><offers/><offers/></hash>",
                                 "<hash><offers><error/></offers></hash>"])
def test_recruitee_rejects_ambiguous_wrappers(monkeypatch, xml):
    monkeypatch.setattr(extra_boards, "_read", lambda *_: xml)
    with pytest.raises(extra_boards.BoardError):
        extra_boards.recruitee("example", "Example")

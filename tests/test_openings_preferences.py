"""Offline Chromium contracts for opt-in Fresh openings preferences."""

import subprocess

import pytest

from jobfinder.coverage_ui import openings_page
from tests.test_home_dashboard import chromium as chromium


@pytest.mark.parametrize("mode", ["link", "restore", "blocked"])
def test_openings_preferences(chromium, tmp_path, mode):
    first_page = dict(count=1, employers=3, with_jobs=1, limit=20, offset=0, groups={"all": 1},
                      items=[dict(company="Example", title="Server card", location="Bengaluru",
                                  source="Employer board", url="https://example.org/jobs/123",
                                  first_seen="2026-12-15", last_seen="2026-12-15")])
    query = "?scope=details&employer=A%26B&india=true&early=true&posted_days=7&offset=40&ref=external"
    mock = """<script>
    const mode = 'MODE', key = 'roletrail-openings-filters-v1', calls = [], historyUrls = [];
    history.replaceState = history.pushState = (state,unused,url) => historyUrls.push(url);
    const saved = 'q=Java+Bengaluru&employer=A%26B&scope=boards&india=true&early=true&posted_days=7';
    if (mode === 'blocked') {
      Object.defineProperty(window,'localStorage',{get(){throw Error('Storage disabled');}});
    } else {
      localStorage.setItem(key, saved + '&offset=60&unrelated=ignore');
    }
    globalThis.fetch = async url => {
      calls.push(url);
      return Response.json({count:1,groups:{all:1},offset:0,limit:20,employers:3,with_jobs:1,
        items:[{company:'Example',title:'Fetched card',url:'https://example.org/jobs/456',
        first_seen:'2026-12-15', last_seen:'2026-12-15',source:'Employer board'}]});
    };
    </script>""".replace("MODE", mode)
    verify = """<pre id="fixture-status" hidden></pre><script>
    (async () => {
      const find = s => document.querySelector('#finder ' + s);
      const check = (ok, label) => { if (!ok) throw Error(label); };
      const wait = () => new Promise(resolve => setTimeout(resolve, 75));
      const field = find('#query'), save = find('#save-filters');
      await wait();
      if (mode === 'restore') {
        check(calls.length === 1 && calls[0] === '/api/openings?' + saved, 'restore only known filters');
        check(historyUrls[0] === '/openings?' + saved, 'bookmarkable restored URL');
        check(find('#results h3').textContent === 'Fetched card', 'unfiltered preview replaced');
        check(field.value === 'Java Bengaluru' && find('#selected').textContent === 'A&B', 'search and employer');
        check(find('#india').checked && find('#early').checked && find('#posted').value === '7', 'toggles and date');
        check(find('#heading').textContent === 'Employer boards' && save.disabled, 'scope and active save');
        find('#early').click();
        await wait();
        check(!find('#apply-saved').hidden && localStorage.getItem(key).includes('early=true'), 'opt-in only');
      } else {
        check(!calls.length && !historyUrls.length && !field.value, 'keep original page and URL');
        check(find('#results h3').textContent === 'Server card', 'server first paint');
        if (mode === 'link') {
          check(find('#heading').textContent === 'Verified job pages', 'shared link wins');
          check(!find('#apply-saved').hidden && find('#apply-saved').href.includes('scope=boards'), 'saved link');
        }
        field.value = 'Cloud Engineer Pune';
        field.dispatchEvent(new Event('input'));
        save.click();
        await wait();
        check(calls.length === 1 && calls[0].includes('q=Cloud+Engineer+Pune'), 'save and apply the draft');
        if (mode === 'blocked') {
          check(find('#save-message').textContent.includes('could not save'), 'honest storage error');
        } else {
          check(localStorage.getItem(key) === 'q=Cloud+Engineer+Pune&employer=A%26B&scope=details&india=true&early=true&posted_days=7',
            'no page offsets or tracking parameters');
        }
      }
      if (mode === 'link') {
        const before = calls.length, original = Date.now();
        field.value = 'unfinished draft';
        Date.now = () => original + 121000;
        let hidden = true;
        Object.defineProperty(document, 'hidden', {get: () => hidden});
        document.dispatchEvent(new Event('visibilitychange'));
        check(calls.length === before, 'background tab stayed idle');
        hidden = false;
        document.dispatchEvent(new Event('visibilitychange'));
        await wait();
        check(calls.length === before + 1 && calls.at(-1) === calls[before - 1], 'stale tab refreshed applied filters');
        check(field.value === 'unfinished draft', 'automatic refresh preserved draft');
        document.dispatchEvent(new Event('visibilitychange'));
        check(calls.length === before + 1, 'no redundant request');
      }
      check(document.documentElement.scrollWidth <= document.documentElement.clientWidth, 'mobile layout');
      find('#reset').click();
      await wait();
      check(!field.value && !find('#india').checked && !find('#early').checked, 'cleared controls');
      check(find('#posted').value === '0' && find('#selected').hidden && find('#reset').hidden, 'date and employer reset');
      check(calls.at(-1) === '/api/openings?' && historyUrls.at(-1) === '/openings', 'unfiltered first page');
      check(mode === 'blocked' || localStorage.getItem(key) === null, 'clear storage');
      document.querySelector('#fixture-status').textContent = 'PASS';
    })().catch(error => document.querySelector('#fixture-status').textContent = String(error));
    </script>"""
    fixture = tmp_path / "openings.html"
    fixture.write_text(openings_page(first_page).replace("<body>", "<body>" + mock)
                       .replace("</body>", verify + "</body>"), encoding="utf8")
    result = subprocess.run([
        chromium, "--headless", "--disable-gpu", f"--user-data-dir={tmp_path / 'profile'}",
        "--window-size=390,844", "--virtual-time-budget=1600", "--dump-dom",
        fixture.as_uri() + (query if mode == "link" else ""),
    ], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    status = result.stdout.partition('<pre id="fixture-status"')[2].partition(">")[2].partition("</pre>")[0]
    assert status == "PASS", status or "Missing browser result"

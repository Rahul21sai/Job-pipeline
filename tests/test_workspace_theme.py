"""Preserve the chosen theme while moving from review to preparation and tracking."""

import json
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, workspace_ui
from jobfinder.web import app
from tests.test_home_dashboard import chromium as chromium


@pytest.fixture
def pages(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "theme.db")
    with TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000)) as client:
        result = {path: client.get(path) for path in ("/resume", "/autofill", "/tracker")}
    for response in result.values():
        assert response.status_code == 200
    return {path: response.text for path, response in result.items()}


def test_theme_is_read_before_the_destination_body_and_only_on_ready_pages(pages):
    for page in pages.values():
        assert page.count('data-workspace-theme') == 1
        assert page.index('data-workspace-theme') < page.index('</head>') < page.index('<body>')
    legacy = workspace_ui.workspace('<html><head></head><body><!-- WORKSPACE --></body></html>',
                                    "tailor")
    assert 'data-workspace-theme' not in legacy


def test_shared_theme_handles_saved_preference_storage_denial_and_other_tabs():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    script = workspace_ui.THEME_HEAD.partition('>')[2].rpartition('</script>')[0]
    harness = r"""
const vm = require('node:vm');
const assert = require('node:assert/strict');
const script = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
for (const [saved, expected] of [['dark', 'dark'], ['light', 'light'], [null, 'light'],
                               ['unexpected', 'light'], ['denied', 'light']]) {
  const root = {dataset: {}};
  const events = {};
  const context = {
    document: {documentElement: root},
    localStorage: {getItem(key) {
      assert.equal(key, 'roletrail-theme');
      if (saved === 'denied') throw Error('Blocked storage');
      return saved;
    }},
    window: {addEventListener(type, listener) {events[type] = listener;}},
  };
  vm.runInNewContext(script, context);
  assert.equal(root.dataset.theme, expected);
  events.storage({key: 'unrelated', newValue: 'dark'});
  assert.equal(root.dataset.theme, expected);
  events.storage({key: 'roletrail-theme', newValue: 'dark'});
  assert.equal(root.dataset.theme, 'dark');
  events.storage({key: 'roletrail-theme', newValue: null});
  assert.equal(root.dataset.theme, 'light');
  events.storage({key: 'roletrail-theme', newValue: 'dark'});
  events.storage({key: null, newValue: null});
  assert.equal(root.dataset.theme, 'light');
}
"""
    subprocess.run([node, '-e', harness], input=json.dumps(script), text=True,
                   capture_output=True, check=True, timeout=10)


@pytest.mark.parametrize("path", ["/resume", "/autofill", "/tracker"])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_destination_theme_surfaces_and_text_contrast(chromium, pages, tmp_path, path, theme):
    # Exercise the rendered page styles without running forms, loading personal
    # data or making requests. The actual shared preference loader stays intact.
    page = re.sub(r'<script\b.*?</script>', '', pages[path], flags=re.S)
    setup = f"""<script>
Object.defineProperty(window, 'localStorage', {{value: {{getItem: () => {json.dumps(theme)}}}}});
</script>""" + workspace_ui.THEME_HEAD + """<script>
window.themeBeforeBody = document.documentElement.dataset.theme;
</script>"""
    harness = r"""
<output id="theme-result">RUNNING</output><script>
try {
  const check = (value, message) => { if (!value) throw Error(message); };
  check(window.themeBeforeBody === THEME, 'preference must apply before body renders');
  check(getComputedStyle(document.documentElement).colorScheme === THEME, 'native controls theme');
  document.querySelectorAll('details').forEach(item => item.open = true);
  for (const id of ['studio', 'review', 'job-review']) {
    const section = document.getElementById(id);
    if (section) section.hidden = false;
  }
  document.querySelectorAll('fieldset, button').forEach(item => item.disabled = false);
  const color = value => (value.match(/[\d.]+/g) || []).map(Number);
  const luminance = rgb => rgb.slice(0, 3).map(n => n / 255)
    .map(n => n <= .04045 ? n / 12.92 : ((n + .055) / 1.055) ** 2.4)
    .reduce((sum, n, index) => sum + n * [.2126, .7152, .0722][index], 0);
  const background = element => {
    for (let node = element; node; node = node.parentElement) {
      const rgb = color(getComputedStyle(node).backgroundColor);
      if (rgb.length === 3 || rgb[3] === 1) return rgb;
    }
    throw Error('Missing opaque background');
  };
  const bodyLight = luminance(background(document.body));
  check(THEME === 'dark' ? bodyLight < .1 : bodyLight > .8, 'destination canvas');
  const items = document.querySelectorAll('main h1, main h2, main p, main label, main input, main textarea, main button, main .btn, main .action');
  for (const item of items) {
    if (!item.getClientRects().length || item.disabled) continue;
    const foreground = luminance(color(getComputedStyle(item).color));
    const behind = luminance(background(item));
    const ratio = (Math.max(foreground, behind) + .05) / (Math.min(foreground, behind) + .05);
    check(ratio >= 4.5, item.tagName + '.' + item.className + ' text contrast ' + ratio.toFixed(2));
  }
  check(document.documentElement.scrollWidth <= innerWidth, 'mobile page overflow');
  document.getElementById('theme-result').textContent = 'PASS';
} catch (error) {
  document.getElementById('theme-result').textContent = error.message;
}
</script>
""".replace('THEME', json.dumps(theme))
    fixture = tmp_path / 'theme.html'
    fixture.write_text(page.replace('<head>', '<head>' + setup, 1)
                       .replace('</body>', harness + '</body>', 1), encoding='utf-8')
    result = subprocess.run([
        chromium, '--headless', '--no-sandbox', '--disable-gpu', '--no-first-run',
        '--disable-background-networking', '--disable-component-update',
        f'--user-data-dir={tmp_path / "browser"}', '--window-size=375,844',
        '--virtual-time-budget=1000', '--dump-dom', fixture.as_uri(),
    ], capture_output=True, text=True, timeout=25)
    assert result.returncode == 0, result.stderr
    status = result.stdout.partition('<output id="theme-result">')[2].partition('</output>')[0]
    assert status == 'PASS', status or 'Theme fixture did not finish'

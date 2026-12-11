"""One local navigation component, rendered without a CDN or client-side router."""

from html import escape
from pathlib import Path

_UI = Path(__file__).with_name("ui")
STYLE = (_UI / "workspace.css").read_text(encoding="utf-8")
_NAV = (_UI / "workspace.html").read_text(encoding="utf-8")
THEME_HEAD = """<script data-workspace-theme>
(() => {
  const apply = value => {
    document.documentElement.dataset.theme = value === 'dark' ? 'dark' : 'light';
  };
  try { apply(localStorage.getItem('roletrail-theme')); } catch { apply('light'); }
  window.addEventListener('storage', event => {
    if (event.key === 'roletrail-theme' || event.key === null) apply(event.newValue);
  });
})();
</script>"""


def navigation(active: str) -> str:
    """Each link has one stable key. The catalog updates its current feed in-place."""
    html = _NAV.replace('data-page="' + escape(active) + '"', 'aria-current="page"', 1)
    return html.replace("<!-- PAGE -->", escape(active))


def workspace(markup: str, active: str) -> str:
    """Call on a trusted page template before substituting user-supplied data."""
    # Existing screens own their theme initialization. Opt in only pages whose
    # surfaces use the shared palette; legacy light-only screens stay unchanged.
    if active in {"resume", "autofill"}:
        markup = markup.replace("<head>", "<head>" + THEME_HEAD, 1)
    return (markup.replace("</head>", f"<style>{STYLE}</style></head>", 1)
            .replace("<!-- WORKSPACE -->", navigation(active), 1))

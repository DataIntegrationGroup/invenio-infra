"""The staff guide on the site: ``/help/guide``.

The guide is markdown in the repository, ``image/app_data/guide/inveniordm-guide.md``, with
generated screenshots beside it (``screenshots/*.png``, see scripts/docs_screenshots.js). The
image ships that folder in the instance's app_data, and this page renders it, so the copy on
GitHub and the copy on the site are the same file.

    GET /help/guide                       the guide (signed-in users only)
    GET /help/guide/screenshots/<n>.png   its screenshots (same rule)

Signed-in users only, like Ask: it is written for staff and includes internal operations
detail. Links to other files in the repository (``../../../README.md#deploy``) point at
GitHub; links inside the guide (``#5-workflow-...``) use the same anchors GitHub generates.
"""

import html
import posixpath
import re
from functools import lru_cache
from pathlib import Path

import mistune
from flask import abort, current_app, redirect, render_template, request, send_from_directory, url_for
from flask_login import current_user

GUIDE_FILE = "inveniordm-guide.md"
# Where the guide sits in the repository, to resolve its relative links to other files.
REPO_DIR = "image/app_data/guide"
REPO_BLOB = "https://github.com/DataIntegrationGroup/invenio-infra/blob/main/"
_SHOT = re.compile(r"^[a-z0-9-]+\.png$")


def _guide_dir():
    return Path(current_app.instance_path) / "app_data" / "guide"


def _slug(text, seen):
    """GitHub's heading anchor: lower case, punctuation dropped, spaces to hyphens."""
    s = re.sub(r"<[^>]+>", "", text)
    s = html.unescape(s).strip().lower()
    s = re.sub(r"[^\w\- ]", "", s).replace(" ", "-")
    n = seen.get(s, 0)
    seen[s] = n + 1
    return s if n == 0 else f"{s}-{n}"


class _Renderer(mistune.HTMLRenderer):
    def __init__(self):
        super().__init__(escape=True)
        self._seen = {}
        self.headings = []

    def heading(self, text, level, **attrs):
        anchor = _slug(text, self._seen)
        if level == 2:
            self.headings.append((anchor, re.sub(r"<[^>]+>", "", text)))
        return f'<h{level} id="{anchor}">{text}</h{level}>\n'

    def link(self, text, url, title=None):
        return super().link(text, _rewrite(url), title)

    def image(self, text, url, title=None):
        if url.startswith("screenshots/"):
            url = url_for("nmbgmr_site.guide_screenshot", name=url.split("/", 1)[1])
            # Screenshots are 2x: show them at most at their CSS size, and click for full size.
            return (f'<a class="shot" href="{url}" target="_blank" rel="noopener">'
                    f'<img src="{url}" alt="{html.escape(text)}" loading="lazy"></a>')
        return super().image(text, url, title)

    def table(self, text):
        return f'<div class="table-wrap"><table class="ui celled compact table">{text}</table></div>\n'


def _rewrite(url):
    """Repository-relative links -> GitHub; in-page anchors and absolute URLs unchanged."""
    if url.startswith(("#", "http://", "https://", "mailto:", "/")):
        return url
    path, _, frag = url.partition("#")
    target = posixpath.normpath(posixpath.join(REPO_DIR, path))
    return REPO_BLOB + target + (f"#{frag}" if frag else "")


@lru_cache(maxsize=4)
def _render(path, mtime):
    """(html, [(anchor, title), ...]) for the guide; re-rendered when the file changes."""
    renderer = _Renderer()
    md = mistune.create_markdown(renderer=renderer, plugins=["table", "strikethrough", "url"])
    body = md(Path(path).read_text(encoding="utf-8"))
    return body, renderer.headings


def _login_first():
    return redirect(url_for("security.login", next=request.full_path.rstrip("?")))


def guide_page():
    if not current_user.is_authenticated:
        return _login_first()
    path = _guide_dir() / GUIDE_FILE
    if not path.exists():
        abort(404)
    body, headings = _render(str(path), path.stat().st_mtime)
    return render_template("nmbgmr_site/guide.html", body=body, headings=headings,
                           source=REPO_BLOB + REPO_DIR + "/" + GUIDE_FILE)


def guide_screenshot(name):
    if not current_user.is_authenticated:
        abort(404)
    if not _SHOT.match(name):
        abort(404)
    return send_from_directory(_guide_dir() / "screenshots", name, max_age=3600)

"""Static checks for the public documentation site in docs/.

Offline: these tests only parse files in the repository. The site is published
from main / docs on GitHub Pages at SITE_ORIGIN, so every canonical, Open Graph
and Twitter URL, the JSON-LD url, the sitemap and the robots directive must use
that exact origin. Removed upstream content and old marketing claims must not
come back, release messaging must point at GitHub Releases while keeping the
desktop installer caveat, and absolute URLs may only point at this project or
known tool docs.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
SITE_ORIGIN = "https://felixjiashengfu.github.io/freefall-windows/"
REPO_URL = "https://github.com/FelixJiashengFu/freefall-windows"
RELEASES_URL = f"{REPO_URL}/releases"
PAGES = sorted(DOCS.rglob("*.html"))
PUBLIC_PAGES = [page for page in PAGES if page.name != "404.html"]
TEXT_SUFFIXES = {".html", ".txt", ".xml", ".css", ".svg"}
UPSTREAM_MARKER = "walidboulanouar"
OTHER_ALLOWED_HOSTS = {
    "docs.astral.sh",
    "www.python.org",
    "rustup.rs",
    "opensource.org",
    "schema.org",
    "www.w3.org",
    "www.sitemaps.org",
}
STALE_MARKETING_PHRASES = (
    "does not run on windows",
    "windows support is planned",
    "windows and linux are planned",
    "openai skydive",
    "1,200+",
    "190+ forks",
    "330,000+",
    "as of 15 dec 2026",
    "macos only",
)
STALE_RELEASE_CLAIMS = (
    "no packaged release yet",
    "no official prebuilt installer, msi download, tag or github release",
    "no official prebuilt installer or release download yet",
    "source-build only today",
)
SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
ABSOLUTE_URL = re.compile(r"https?://[^\s\"'<>]+")
JSON_LD = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL)


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str, str]] = []
        self.ids: set[str] = set()
        self.canonical: list[str] = []
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value for key, value in attrs if value is not None}
        if "id" in values:
            self.ids.add(values["id"])
        for attr in ("href", "src"):
            if values.get(attr):
                self.links.append((tag, attr, values[attr]))
        if tag == "link" and "canonical" in (values.get("rel") or "").split():
            self.canonical.append(values.get("href", ""))
        if tag == "meta":
            key = values.get("property") or values.get("name")
            if key and values.get("content") is not None:
                self.meta[key] = values["content"]

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)


def _parse(path: Path) -> _Page:
    page = _Page()
    page.feed(path.read_text(encoding="utf-8"))
    page.close()
    return page


def _text_files() -> list[Path]:
    return [path for path in sorted(DOCS.rglob("*")) if path.is_file() and path.suffix in TEXT_SUFFIXES]


def _is_local_link(value: str) -> bool:
    parts = urlsplit(value)
    return not parts.scheme and not parts.netloc


def _local_path(page: Path, value: str) -> Path:
    """Map a relative docs link to its file; links may not escape docs/."""
    raw = unquote(urlsplit(value).path)
    if raw.startswith("/"):
        raise AssertionError(f"{page}: site-root link {value!r} breaks when docs/ is served from a subpath")
    target = (page.parent / raw).resolve() if raw else page.resolve()
    if target.is_dir():
        target = target / "index.html"
    if not target.is_relative_to(DOCS.resolve()):
        raise AssertionError(f"{page}: {value!r} points outside docs/")
    return target


def _page_url(page: Path) -> str:
    relative = page.resolve().relative_to(DOCS.resolve()).as_posix()
    if relative == "index.html":
        return SITE_ORIGIN
    return SITE_ORIGIN + relative


def _site_path_to_local(url: str) -> Path:
    """Map an absolute URL on SITE_ORIGIN to the file under docs/ that serves it."""
    parts = urlsplit(url)
    assert parts.scheme == "https", f"{url!r} must use https"
    assert parts.hostname == "felixjiashengfu.github.io", f"{url!r} is not on the project Pages host"
    prefix = "/freefall-windows/"
    assert parts.path.startswith(prefix), f"{url!r} is outside the /freefall-windows/ site root"
    assert not parts.query and not parts.fragment, f"{url!r} has a query or fragment"
    target = (DOCS / unquote(parts.path[len(prefix) :])).resolve()
    if target.is_dir():
        target = target / "index.html"
    assert target.is_file(), f"{url!r} does not map to a local file"
    assert target.is_relative_to(DOCS.resolve()), f"{url!r} escapes docs/"
    return target


def _url_is_allowed(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host in ("localhost", "127.0.0.1"):
        return parts.scheme == "http"
    if host == "felixjiashengfu.github.io":
        return parts.scheme == "https" and parts.path.startswith("/freefall-windows/")
    if host == "github.com":
        path = parts.path
        return path in (REPO_URL.removeprefix("https://github.com"), "/FelixJiashengFu/freefall-windows.git") or (
            path.startswith("/FelixJiashengFu/freefall-windows/")
        )
    return host in OTHER_ALLOWED_HOSTS


@pytest.mark.parametrize("page", PAGES, ids=lambda path: path.relative_to(DOCS).as_posix())
def test_local_links_and_anchors_resolve(page: Path) -> None:
    parsed = _parse(page)
    assert parsed.links, f"{page} has no links at all"
    for tag, attr, value in parsed.links:
        if value.startswith(SITE_ORIGIN):
            assert _site_path_to_local(value.split("#", 1)[0]).is_file()
            continue
        if not _is_local_link(value):
            continue
        parts = urlsplit(value)
        if not parts.path and parts.fragment:
            assert parts.fragment in parsed.ids, f"{page}: <{tag} {attr}={value!r}> has no matching id"
            continue
        if not parts.path and not parts.fragment:
            continue
        target = _local_path(page, value)
        assert target.is_file(), f"{page}: <{tag} {attr}={value!r}> does not resolve to a file"
        if parts.fragment and target.suffix == ".html":
            target_ids = parsed.ids if target == page.resolve() else _parse(target).ids
            assert parts.fragment in target_ids, f"{page}: fragment #{parts.fragment} missing in {target.name}"


@pytest.mark.parametrize("page", PAGES, ids=lambda path: path.relative_to(DOCS).as_posix())
def test_head_metadata_is_absolute_on_the_project_pages_origin(page: Path) -> None:
    parsed = _parse(page)
    expected = _page_url(page)
    assert parsed.canonical == [expected]
    assert parsed.meta.get("og:url") == expected
    assert parsed.meta.get("og:image") == SITE_ORIGIN + "og.png"
    assert parsed.meta.get("twitter:image") == SITE_ORIGIN + "og.png"
    assert parsed.meta.get("twitter:card") == "summary_large_image"
    assert parsed.meta.get("og:title") and parsed.meta.get("og:description")
    assert _site_path_to_local(expected).is_file()
    assert _site_path_to_local(parsed.meta["og:image"]).is_file()
    if page.name == "404.html":
        assert parsed.meta.get("robots") == "noindex"
    else:
        assert parsed.meta.get("robots") == "index, follow"


def test_index_has_complete_social_metadata() -> None:
    parsed = _parse(DOCS / "index.html")
    for key in (
        "og:type",
        "og:site_name",
        "og:title",
        "og:description",
        "og:url",
        "og:image",
        "og:image:width",
        "og:image:height",
        "og:image:alt",
        "twitter:card",
        "twitter:image",
    ):
        assert parsed.meta.get(key), f"docs/index.html is missing {key}"


def test_json_ld_url_uses_the_project_origin_and_repository() -> None:
    found = 0
    for page in PAGES:
        for raw in JSON_LD.findall(page.read_text(encoding="utf-8")):
            data = json.loads(raw)
            found += 1
            if page.name == "index.html":
                assert data.get("url") == SITE_ORIGIN
                assert data.get("codeRepository") == REPO_URL
            if "url" in data:
                assert data["url"] == _page_url(page)
    assert found >= 1


def test_sitemap_lists_only_public_pages_on_the_project_origin() -> None:
    sitemap = DOCS / "sitemap.xml"
    root = ET.fromstring(sitemap.read_text(encoding="utf-8"))
    locs = [node.text.strip() for node in root.findall("sm:url/sm:loc", SITEMAP_NS) if node.text]
    expected = {_page_url(page) for page in PUBLIC_PAGES}
    assert set(locs) == expected, f"sitemap must list exactly the public pages: {sorted(expected)}"
    assert len(locs) == len(expected), "sitemap lists a page more than once"
    for loc in locs:
        assert _site_path_to_local(loc).is_file()
    assert not any(loc.endswith("404.html") for loc in locs)


def test_robots_sitemap_is_absolute_on_the_project_origin() -> None:
    lines = [line.strip() for line in (DOCS / "robots.txt").read_text(encoding="utf-8").splitlines() if line.strip()]
    sitemap_lines = [line for line in lines if line.lower().startswith("sitemap:")]
    assert sitemap_lines == [f"Sitemap: {SITE_ORIGIN}sitemap.xml"]
    assert "User-agent: *" in lines
    assert "Allow: /" in lines


def test_llms_txt_names_the_project_site_and_repository() -> None:
    text = (DOCS / "llms.txt").read_text(encoding="utf-8")
    assert f"Website: {SITE_ORIGIN}" in text
    assert f"Repository: {REPO_URL}" in text


def test_release_messaging_points_at_the_github_releases_page() -> None:
    assert RELEASES_URL in (DOCS / "index.html").read_text(encoding="utf-8")
    assert RELEASES_URL in (DOCS / "llms.txt").read_text(encoding="utf-8")
    for path in _text_files():
        body = path.read_text(encoding="utf-8").lower()
        for phrase in STALE_RELEASE_CLAIMS:
            assert phrase not in body, f"{path.relative_to(ROOT)} reintroduces the stale claim {phrase!r}"


def test_absolute_urls_stay_inside_this_project_or_known_tool_sites() -> None:
    for path in _text_files():
        for match in ABSOLUTE_URL.finditer(path.read_text(encoding="utf-8")):
            url = match.group(0).rstrip(".,;")
            assert _url_is_allowed(url), f"{path.relative_to(ROOT)} points at an unapproved host: {url}"


def test_no_removed_upstream_content() -> None:
    for path in _text_files():
        body = path.read_text(encoding="utf-8").lower()
        assert UPSTREAM_MARKER not in body, f"{path.relative_to(ROOT)} still mentions upstream content"


def test_stale_marketing_claims_are_not_reintroduced() -> None:
    for path in _text_files():
        body = path.read_text(encoding="utf-8").lower()
        for phrase in STALE_MARKETING_PHRASES:
            assert phrase not in body, f"{path.relative_to(ROOT)} reintroduces the stale claim {phrase!r}"

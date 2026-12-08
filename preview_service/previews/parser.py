"""Pull title, description and favicon out of a page's HTML.

Uses the standard library's HTMLParser: no extra package, tolerant of broken
HTML, and it never runs scripts or fetches anything.
"""

from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

MAX_TITLE = 255  # ShortURL.title max_length
MAX_DESCRIPTION = 500
MAX_FAVICON = 2048  # ShortURL.favicon max_length


class _HeadParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)  # &amp; -> &
        self.in_title = False
        self.title_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self.icons: list[tuple[int, int, str]] = []  # (preference, order, href)
        self.base_href = ""

    def handle_starttag(self, tag, attrs):
        attributes = {name: (value or "") for name, value in attrs}
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            key = (attributes.get("name") or attributes.get("property") or "").lower()
            if key and key not in self.meta:
                self.meta[key] = attributes.get("content", "")
        elif tag == "link":
            rel = attributes.get("rel", "").lower().split()
            href = attributes.get("href", "")
            if href and "icon" in rel:
                self.icons.append((0, len(self.icons), href))
            elif href and "apple-touch-icon" in rel:
                self.icons.append((1, len(self.icons), href))
        elif tag == "base" and not self.base_href:
            self.base_href = attributes.get("href", "")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)


def clean(text: str, limit: int) -> str:
    """Collapse whitespace and cut to the column's length."""
    return " ".join(text.split())[:limit]


def safe_url(base: str, href: str) -> str:
    """An absolute http(s) URL, or "" (no javascript:, data:, or oversized values)."""
    url = urljoin(base, href.strip())
    if urlsplit(url).scheme not in ("http", "https") or len(url) > MAX_FAVICON:
        return ""
    return url


def extract_metadata(html: str, page_url: str) -> dict[str, str]:
    parser = _HeadParser()
    parser.feed(html)
    parser.close()
    meta = parser.meta
    base = urljoin(page_url, parser.base_href) if parser.base_href else page_url

    title = clean("".join(parser.title_parts), MAX_TITLE) or clean(
        meta.get("og:title", ""), MAX_TITLE
    )
    description = clean(meta.get("description", ""), MAX_DESCRIPTION) or clean(
        meta.get("og:description", ""), MAX_DESCRIPTION
    )
    # A rel="icon" beats an apple-touch-icon; among equals, the first one wins.
    icon_href = min(parser.icons)[2] if parser.icons else "/favicon.ico"

    return {
        "title": title,
        "description": description,
        "favicon": safe_url(base, icon_href),
    }

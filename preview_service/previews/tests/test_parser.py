from django.test import SimpleTestCase

from previews.parser import extract_metadata

PAGE = "https://example.com/blog/post"


class ExtractMetadataTests(SimpleTestCase):
    def test_title_description_and_icon(self):
        html = """<html><head>
            <title>  My   Post &amp; More </title>
            <meta name="description" content="A short summary.">
            <link rel="icon" href="/static/icon.png">
        </head><body>text</body></html>"""

        self.assertEqual(
            extract_metadata(html, PAGE),
            {
                "title": "My Post & More",
                "description": "A short summary.",
                "favicon": "https://example.com/static/icon.png",
            },
        )

    def test_open_graph_values_are_the_fallback(self):
        html = (
            '<meta property="og:title" content="OG title">'
            '<meta property="og:description" content="OG text">'
        )

        metadata = extract_metadata(html, PAGE)

        self.assertEqual((metadata["title"], metadata["description"]), ("OG title", "OG text"))

    def test_default_favicon_is_at_the_site_root(self):
        self.assertEqual(
            extract_metadata("<title>x</title>", PAGE)["favicon"], "https://example.com/favicon.ico"
        )

    def test_icon_is_preferred_over_apple_touch_icon_and_first_one_wins(self):
        html = """<link rel="apple-touch-icon" href="/apple.png">
                  <link rel="shortcut icon" href="/first.ico">
                  <link rel="icon" href="/second.ico">"""

        self.assertEqual(extract_metadata(html, PAGE)["favicon"], "https://example.com/first.ico")

    def test_apple_touch_icon_is_used_when_it_is_the_only_one(self):
        html = '<link rel="apple-touch-icon" href="/apple.png">'

        self.assertEqual(extract_metadata(html, PAGE)["favicon"], "https://example.com/apple.png")

    def test_base_href_changes_how_relative_links_resolve(self):
        html = '<base href="https://cdn.example.net/assets/"><link rel="icon" href="icon.png">'

        self.assertEqual(
            extract_metadata(html, PAGE)["favicon"], "https://cdn.example.net/assets/icon.png"
        )

    def test_dangerous_or_huge_favicon_urls_are_dropped(self):
        for href in ["javascript:alert(1)", "data:image/png;base64,AAAA", "/" + "a" * 3000]:
            with self.subTest(href=href[:30]):
                html = f'<link rel="icon" href="{href}">'
                self.assertEqual(extract_metadata(html, PAGE)["favicon"], "")

    def test_values_are_cut_to_the_column_lengths(self):
        html = f'<title>{"t" * 400}</title><meta name="description" content="{"d" * 900}">'

        metadata = extract_metadata(html, PAGE)

        self.assertEqual((len(metadata["title"]), len(metadata["description"])), (255, 500))

    def test_empty_page_gives_empty_values(self):
        self.assertEqual(
            extract_metadata("", PAGE),
            {"title": "", "description": "", "favicon": "https://example.com/favicon.ico"},
        )

    def test_unrelated_tags_are_ignored(self):
        html = '<meta charset="utf-8"><link rel="stylesheet" href="/s.css"><title>T</title>'

        self.assertEqual(
            extract_metadata(html, PAGE),
            {"title": "T", "description": "", "favicon": "https://example.com/favicon.ico"},
        )

"""Offline checks for documentation links and current install pins."""
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
import unittest

from config.settings import APP_VERSION

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if attrs.get("href"):
            self.links.append(attrs["href"])


class DocsLinksTests(unittest.TestCase):
    def test_internal_links_and_anchors(self):
        pages = {}
        for path in DOCS.glob("*.html"):
            parser = Links()
            parser.feed(path.read_text(encoding="utf-8"))
            pages[path.resolve()] = parser
        for path, parser in pages.items():
            for link in parser.links:
                url = urlsplit(link)
                if url.scheme or url.netloc:
                    continue
                target = (path.parent / unquote(url.path)).resolve() if url.path else path
                with self.subTest(page=path.name, link=link):
                    self.assertTrue(target.exists(), f"missing target: {link}")
                    if url.fragment and target in pages:
                        self.assertIn(unquote(url.fragment), pages[target].ids)

    def test_current_install_pins(self):
        tag = "v" + APP_VERSION
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        guide = (DOCS / "docs.html").read_text(encoding="utf-8")
        for content in (readme, guide):
            self.assertIn("moon-test/" + tag + "/launch.py", content)
        self.assertIn("MOON_TAG=" + tag, readme)
        self.assertIn("archive/refs/tags/" + tag + ".zip", guide)

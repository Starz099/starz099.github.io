import json
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

import validate_seo

PAGE = """<!doctype html><html><head><title>T</title>
<link rel="canonical" href="https://x.test/">
<meta name="description" content="d"><meta name="robots" content="index">
{extra}</head><body><h1>H</h1></body></html>"""


def png(path, w, h):
    raw = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    path.write_bytes(raw + b"\0" * 8)


def build(root, page=PAGE.format(extra=""), sitemap_files=("",), icon_sizes="192x192"):
    (root / "index.html").write_text(page)
    locs = "".join(f"<url><loc>https://x.test/{f}</loc></url>" for f in sitemap_files)
    (root / "sitemap.xml").write_text(
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>')
    (root / "robots.txt").write_text("Sitemap: https://x.test/sitemap.xml\n")
    png(root / "i192.png", 192, 192)
    png(root / "i512.png", 512, 512)
    (root / "site.webmanifest").write_text(json.dumps({"icons": [
        {"src": "/i192.png", "sizes": icon_sizes}, {"src": "/i512.png", "sizes": "512x512"}]}))


class ValidatorTests(unittest.TestCase):
    def run_validator(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            build(root, **kw)
            return validate_seo.main([str(root)])

    def test_passes(self):
        self.assertEqual(self.run_validator(), 0)

    def test_duplicate_title(self):
        self.assertEqual(self.run_validator(page=PAGE.format(extra="<title>2</title>")), 1)

    def test_missing_canonical(self):
        self.assertEqual(self.run_validator(page=PAGE.format(extra="").replace('<link rel="canonical" href="https://x.test/">', "")), 1)

    def test_bad_jsonld(self):
        extra = '<script type="application/ld+json">{bad</script>'
        self.assertEqual(self.run_validator(page=PAGE.format(extra=extra)), 1)

    def test_sitemap_entry_without_file(self):
        self.assertEqual(self.run_validator(sitemap_files=("", "missing/")), 1)

    def test_wrong_icon_size(self):
        self.assertEqual(self.run_validator(icon_sizes="180x180"), 1)


if __name__ == "__main__":
    unittest.main()

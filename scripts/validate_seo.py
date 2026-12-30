#!/usr/bin/env python3
"""Validate SEO and parseability of a built Hugo site.

Usage: python3 scripts/validate_seo.py [public_dir] [--strict]
Exits 1 and prints `path: check failed (details)` per issue; exits 0 otherwise.
"""
import json
import struct
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.titles = 0
        self.h1 = 0
        self.canonical = []
        self.meta = {}  # key (name/property) -> list of contents
        self.jsonld = []
        self.imgs = []
        self.links = []  # attrs of <a>
        self.refresh = False
        self._script = None
        self._buf = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self.titles += 1
        elif tag == "h1":
            self.h1 += 1
        elif tag == "link" and a.get("rel") == "canonical":
            self.canonical.append(a.get("href", ""))
        elif tag == "meta":
            key = a.get("name") or a.get("property")
            if key:
                self.meta.setdefault(key, []).append(a.get("content", ""))
            if (a.get("http-equiv") or "").lower() == "refresh":
                self.refresh = True
        elif tag == "img":
            self.imgs.append(a)
        elif tag == "a":
            self.links.append(a)
        elif tag == "script" and a.get("type") == "application/ld+json":
            self._script = True
            self._buf = []

    def handle_data(self, data):
        if self._script:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._script:
            self.jsonld.append("".join(self._buf))
            self._script = None


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def check_page(path, root, strict, posts):
    errors = []
    rel = path.relative_to(root)
    p = PageParser()
    p.feed(path.read_text(encoding="utf-8"))
    if p.refresh:  # redirect stub (alias)
        return errors, p
    if p.titles != 1:
        errors.append((rel, f"title count is {p.titles}, expected 1"))
    if len(p.canonical) != 1:
        errors.append((rel, f"canonical link count is {len(p.canonical)}, expected 1"))
    for name in ("description", "robots"):
        n = len(p.meta.get(name, []))
        if n != 1 or not p.meta[name][0].strip():
            errors.append((rel, f"meta {name} missing, duplicated, or empty ({n})"))
    if p.h1 != 1:
        errors.append((rel, f"h1 count is {p.h1}, expected 1"))
    for block in p.jsonld:
        try:
            json.loads(block)
        except ValueError as e:
            errors.append((rel, f"JSON-LD does not parse ({e})"))
    for img in p.imgs:
        if "alt" not in img:
            errors.append((rel, f"img missing alt ({img.get('src')})"))
    if strict:
        for a in p.links:
            href = a.get("href", "")
            if a.get("target") == "_blank" and "noopener" not in a.get("rel", ""):
                errors.append((rel, f"target=_blank without rel=noopener ({href})"))
        og_type = (p.meta.get("og:type") or [""])[0]
        has_article = any(k.startswith("article:") for k in p.meta)
        is_post = rel.parts[0] == "blog" and len(rel.parts) == 3
        if is_post and og_type != "article":
            errors.append((rel, f"og:type is {og_type!r}, expected article"))
        if not is_post and (og_type == "article" or has_article):
            errors.append((rel, "article metadata on a non-post page"))
        for o, t in (("og:title", "twitter:title"), ("og:description", "twitter:description"), ("og:image", "twitter:image")):
            if p.meta.get(o) != p.meta.get(t):
                errors.append((rel, f"{t} differs from {o}"))
        if is_post:
            text = path.read_text(encoding="utf-8")
            if len(text) < 3000:
                errors.append((rel, "post page body looks empty"))
            posts.append(rel)
    return errors, p


def check_site(root, strict, posts):
    errors = []
    sm = root / "sitemap.xml"
    if not sm.exists():
        errors.append(("sitemap.xml", "missing"))
    else:
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        for loc in ET.parse(sm).getroot().findall("s:url/s:loc", ns):
            rel = urlparse(loc.text).path.lstrip("/")
            target = root / rel / "index.html" if rel == "" or rel.endswith("/") else root / rel
            if not target.exists():
                errors.append(("sitemap.xml", f"{loc.text} has no file in public/"))
    rb = root / "robots.txt"
    if not rb.exists() or "Sitemap:" not in rb.read_text():
        errors.append(("robots.txt", "missing Sitemap: line"))
    mf = root / "site.webmanifest"
    if mf.exists():
        try:
            data = json.loads(mf.read_text())
        except ValueError as e:
            errors.append(("site.webmanifest", f"invalid JSON ({e})"))
            data = {}
        for icon in data.get("icons", []):
            f = root / icon["src"].lstrip("/")
            if not f.exists():
                errors.append(("site.webmanifest", f"icon {icon['src']} missing"))
            elif f.suffix == ".png":
                size = png_size(f)
                if size is None or "x".join(map(str, size)) != icon.get("sizes"):
                    errors.append(("site.webmanifest", f"icon {icon['src']} sizes {icon.get('sizes')} != actual {size}"))
        sizes = {i.get("sizes") for i in data.get("icons", [])}
        if not {"192x192", "512x512"} <= sizes:
            errors.append(("site.webmanifest", "needs 192x192 and 512x512 icons"))
    else:
        errors.append(("site.webmanifest", "missing"))
    if strict:
        llm = root / "llm.txt"
        if not llm.exists():
            errors.append(("llm.txt", "missing"))
        else:
            text = llm.read_text()
            for post in posts:
                if "/" + "/".join(post.parts[:-1]) + "/" not in text:
                    errors.append(("llm.txt", f"missing post {post.parent}"))
    return errors


def main(argv):
    strict = "--strict" in argv
    args = [a for a in argv if not a.startswith("--")]
    root = Path(args[0] if args else "public")
    errors, posts, count = [], [], 0
    for path in sorted(root.rglob("*.html")):
        e, _ = check_page(path, root, strict, posts)
        errors += e
        count += 1
    errors += check_site(root, strict, posts)
    for where, msg in errors:
        print(f"{where}: check failed ({msg})")
    if errors:
        print(f"{len(errors)} problem(s) in {count} pages")
        return 1
    print(f"OK: {count} pages checked")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

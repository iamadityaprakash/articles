"""Publish directory links while retaining Quarto's physical index.html pages."""

import json
import os
import sys
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from xml.dom import Node, minidom


def directory_url(url, host):
    parts = urlsplit(url)
    if parts.scheme not in ("", "http", "https") or parts.netloc.lower() not in ("", host):
        return url
    directory, _, filename = parts.path.rpartition("/")
    if filename != "index.html":
        return url
    path = directory + "/" if "/" in parts.path else "./"
    return parts._replace(path=path).geturl()


class ArticleLinks(HTMLParser):
    """Edit only real anchor tags, leaving article text, scripts and code intact."""

    def __init__(self, source, host):
        super().__init__(convert_charrefs=False)
        self.host = host
        self.line_starts = [0]
        self.line_starts.extend(i + 1 for i, char in enumerate(source) if char == "\n")
        self.edits = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href")
        if not href:
            return
        clean_href = directory_url(href, self.host)
        if clean_href == href:
            return
        attributes = []
        for name, value in attrs:
            if name == "href":
                value = clean_href
            attributes.append(name if value is None else f'{name}="{escape(value, quote=True)}"')
        line, column = self.getpos()
        start = self.line_starts[line - 1] + column
        original = self.get_starttag_text()
        closing = "/>" if original.endswith("/>") else ">"
        self.edits.append((start, start + len(original), "<a " + " ".join(attributes) + closing))


def article_links(source, host):
    if "index.html" not in source:
        return source
    pieces = []
    end = 0
    for start, stop, replacement in ArticleLinks(source, host).edits:
        pieces.extend((source[end:start], replacement))
        end = stop
    return "".join(pieces) + source[end:]


def rewrite(path, transform):
    before = path.read_text(encoding="utf-8")
    after = transform(before)
    if after != before:
        path.write_text(after, encoding="utf-8")


def index_url(url):
    # Quarto uses physical filenames as keys when updating its indexes incrementally.
    parts = urlsplit(url)
    if not parts.path.endswith("/"):
        return url
    path = "index.html" if parts.path == "./" else parts.path + "index.html"
    return parts._replace(path=path).geturl()


def update_metadata(output, sitemap, convert):
    for loc in sitemap.getElementsByTagName("loc"):
        loc.firstChild.data = convert(loc.firstChild.data)
    rewrite(output / "sitemap.xml", lambda _: sitemap.toxml(encoding="UTF-8").decode("utf-8"))
    for filename, field in (("search.json", "href"), ("listings.json", "listing")):
        path = output / filename
        if path.exists():
            records = json.loads(path.read_text(encoding="utf-8"))
            for record in records:
                record[field] = convert(record[field])
            # objectID and listing items are lookup keys, not navigation links.
            rewrite(path, lambda _: json.dumps(records, ensure_ascii=False, indent=2))


def feed_links(source, host):
    if "<rss" not in source or "index.html" not in source:
        return source
    feed = minidom.parseString(source)
    if feed.documentElement.tagName != "rss":
        return source
    changed = False
    for tag in ("link", "description", "content:encoded"):
        for element in feed.getElementsByTagName(tag):
            for node in element.childNodes:
                if node.nodeType not in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE):
                    continue
                value = directory_url(node.data, host) if tag == "link" else article_links(node.data, host)
                if node.data != value:
                    node.data = value
                    changed = True
    return feed.toxml() if changed else source


def main():
    prepare = sys.argv[1] == "prepare"
    output = Path(os.environ["QUARTO_PROJECT_OUTPUT_DIR"])
    sitemap_path = output / "sitemap.xml"
    if prepare and (os.environ.get("QUARTO_PROJECT_RENDER_ALL") or not sitemap_path.exists()):
        return
    sitemap = minidom.parse(str(sitemap_path))
    if prepare:
        update_metadata(output, sitemap, index_url)
        return
    locs = sitemap.getElementsByTagName("loc")
    if not locs:
        return
    host = urlsplit(locs[0].firstChild.data).netloc.lower()
    update_metadata(output, sitemap, lambda url: directory_url(url, host))
    for page in output.rglob("*.html"):
        rewrite(page, lambda source: article_links(source, host))
    for feed in output.rglob("*.xml"):
        if feed != sitemap_path:
            rewrite(feed, lambda source: feed_links(source, host))


if __name__ == "__main__":
    main()

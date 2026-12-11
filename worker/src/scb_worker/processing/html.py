"""Web page clean-up before Docling: charset, main content, links, metadata, repeated blocks."""

from __future__ import annotations

import codecs
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from html import escape, unescape
from typing import Any, ClassVar
from urllib.parse import urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
from bs4.element import Comment, NavigableString
from charset_normalizer import from_bytes
from pydantic import BaseModel, Field
from scb_core.knowledge.models import LinkRef, PageMeta

from scb_worker.processing.limits import HtmlSettings


class CharsetDetector:
    """Picks the text encoding of a fetched page and decodes it without mojibake.

    Order: byte-order mark, the HTTP `charset`, `<meta charset>`, strict UTF-8, then
    statistical detection. A declared Latin-1 family charset loses to valid UTF-8 with
    non-ASCII text in it, because that mismatch is a common server default.
    """

    SNIFF_BYTES: ClassVar[int] = 4096
    DETECT_BYTES: ClassVar[int] = 200_000
    BOMS: ClassVar[tuple[tuple[bytes, str], ...]] = (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    )
    HEADER_CHARSET: ClassVar[re.Pattern[str]] = re.compile(
        r"charset\s*=\s*[\"']?([A-Za-z0-9._:-]{1,40})", re.IGNORECASE
    )
    META_CHARSET: ClassVar[re.Pattern[bytes]] = re.compile(
        rb"<meta[^>]{0,200}?charset\s*=\s*[\"']?\s*([A-Za-z0-9._:-]{1,40})", re.IGNORECASE
    )
    # Browsers treat these labels as windows-1252 (WHATWG encoding standard).
    WINDOWS_1252: ClassVar[frozenset[str]] = frozenset(
        {"latin-1", "latin1", "iso-8859-1", "iso8859-1", "us-ascii", "ascii", "cp1252"}
    )
    FALLBACK: ClassVar[str] = "cp1252"

    def detect(self, body: bytes, content_type: str = "") -> str:
        for bom, name in self.BOMS:
            if body.startswith(bom):
                return name
        declared = [
            self._codec(self._header_charset(content_type)),
            self._codec(self._meta_charset(body)),
        ]
        for label in declared:
            if label is None:
                continue
            if label == self.FALLBACK and self._is_utf8_text(body):
                return "utf-8"
            if self._decodes(body, label):
                return label
        if self._decodes(body, "utf-8"):
            return "utf-8"
        best = from_bytes(body[: self.DETECT_BYTES]).best()
        guessed = self._codec(best.encoding if best is not None else None)
        return guessed or self.FALLBACK

    def decode(self, body: bytes, content_type: str = "", encoding: str | None = None) -> str:
        name = self._codec(encoding) or self.detect(body, content_type)
        text = body.decode(name, errors="replace")
        return text.lstrip("﻿")

    def _header_charset(self, content_type: str) -> str | None:
        match = self.HEADER_CHARSET.search(content_type or "")
        return match.group(1) if match else None

    def _meta_charset(self, body: bytes) -> str | None:
        match = self.META_CHARSET.search(body[: self.SNIFF_BYTES])
        return match.group(1).decode("ascii", errors="ignore") if match else None

    def _codec(self, label: str | None) -> str | None:
        if not label:
            return None
        label = label.strip().lower()
        if label in self.WINDOWS_1252:
            return self.FALLBACK
        try:
            name = codecs.lookup(label).name
        except LookupError:
            return None
        # utf-16 declared inside an ASCII-compatible document is always a lie.
        return "utf-8" if name.startswith("utf-16") or name == "utf-32" else name

    @staticmethod
    def _decodes(body: bytes, name: str) -> bool:
        try:
            body.decode(name)
        except (UnicodeDecodeError, LookupError):
            return False
        return True

    @staticmethod
    def _is_utf8_text(body: bytes) -> bool:
        if body.isascii():
            return False
        try:
            body.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return True


class ExtractedPage(BaseModel):
    """A page reduced to its main content, plus what it says about itself."""

    meta: PageMeta
    html: str = Field(repr=False)
    text_chars: int = 0

    @property
    def fallback(self) -> bool:
        return self.meta.extraction == "fallback"


class HtmlExtractor:
    """Strips boilerplate from a page and keeps its main content as clean HTML.

    Removes scripts, styles, forms, navigation, headers and footers outside the main
    content, menus, cookie banners, skip links and hidden elements, then keeps
    `<main>` or a lone `<article>` when there is one. Links become absolute, and
    whitespace is added where block and inline elements met without any, so words do
    not run together after conversion. Page links (menus included), the title, meta
    description, canonical URL and JSON-LD are collected from the raw page first.
    """

    DROP_TAGS: ClassVar[tuple[str, ...]] = (
        "script",
        "style",
        "noscript",
        "template",
        "iframe",
        "object",
        "embed",
        "svg",
        "canvas",
        "img",
        "picture",
        "video",
        "audio",
        "source",
        "track",
        "map",
        "button",
        "input",
        "select",
        "textarea",
        "dialog",
        "link",
        "meta",
    )
    BOILERPLATE_TAGS: ClassVar[tuple[str, ...]] = ("nav", "footer", "menu")
    # A page header or an aside inside the main content often holds the title or a note.
    OUTER_ONLY_TAGS: ClassVar[tuple[str, ...]] = ("header", "aside")
    BOILERPLATE_ROLES: ClassVar[frozenset[str]] = frozenset(
        {
            "navigation",
            "banner",
            "contentinfo",
            "search",
            "menu",
            "menubar",
            "dialog",
            "alertdialog",
            "complementary",
        }
    )
    BOILERPLATE_NAMES: ClassVar[frozenset[str]] = frozenset(
        {
            "nav",
            "navbar",
            "navigation",
            "menu",
            "menubar",
            "main-menu",
            "mainmenu",
            "primary-menu",
            "mobile-menu",
            "mega-menu",
            "megamenu",
            "submenu",
            "sub-menu",
            "dropdown-menu",
            "breadcrumb",
            "breadcrumbs",
            "sidebar",
            "site-header",
            "site-footer",
            "page-footer",
            "global-header",
            "global-footer",
            "footer",
            "masthead",
            "topbar",
            "top-bar",
            "skip-link",
            "skip-links",
            "skiplink",
            "skip-to-content",
            "screen-reader-text",
            "sr-only",
            "visually-hidden",
            "social",
            "social-links",
            "share",
            "share-buttons",
            "sharing",
            "newsletter",
            "cookie",
            "cookies",
            "consent",
            "gdpr",
            "popup",
            "modal",
            "offcanvas",
            "off-canvas",
            "back-to-top",
        }
    )
    BOILERPLATE_PREFIX: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?:cookie|consent|gdpr|onetrust|cookiebot|cky-|cmplz|cc-|cmp-)", re.IGNORECASE
    )
    HIDDEN_STYLE: ClassVar[re.Pattern[str]] = re.compile(
        r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE
    )
    BLOCK_TAGS: ClassVar[frozenset[str]] = frozenset(
        {
            "address",
            "article",
            "blockquote",
            "br",
            "caption",
            "dd",
            "details",
            "div",
            "dl",
            "dt",
            "figcaption",
            "figure",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "hr",
            "li",
            "main",
            "ol",
            "p",
            "pre",
            "section",
            "summary",
            "table",
            "td",
            "th",
            "tr",
            "ul",
        }
    )
    # A form holding this much text, or half the page, is a page wrapper, not a form.
    PAGE_FORM_CHARS: ClassVar[int] = 1000
    GLUE_LEFT: ClassVar[re.Pattern[str]] = re.compile(r"[^\W_]$|[.,;:!?)\]]$")
    GLUE_RIGHT: ClassVar[re.Pattern[str]] = re.compile(r"^[^\W\d_]")
    LINK_SCHEMES: ClassVar[frozenset[str]] = frozenset({"http", "https"})
    TAGS: ClassVar[re.Pattern[str]] = re.compile(r"<[^>]*>")
    CODE_BLOCKS: ClassVar[re.Pattern[str]] = re.compile(
        r"<(script|style|template)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL
    )
    TITLE: ClassVar[re.Pattern[str]] = re.compile(
        r"<title[^>]*>(.{0,300}?)</title>", re.IGNORECASE | re.DOTALL
    )

    def __init__(self, settings: HtmlSettings | None = None) -> None:
        self._settings = settings or HtmlSettings()

    def extract(self, html: str, url: str | None = None) -> ExtractedPage:
        # Postgres refuses NUL characters in text and JSON.
        html = html.replace("\x00", "")
        try:
            return self._extract(html, url)
        except RecursionError:
            # Absurdly deep nesting: keep the words, lose the structure.
            return self._flat(html, url)

    def _flat(self, html: str, url: str | None) -> ExtractedPage:
        without_code = self.CODE_BLOCKS.sub(" ", html)
        text = self._collapse(unescape(self.TAGS.sub(" ", without_code)))
        found = self.TITLE.search(html)
        title = self._collapse(unescape(found.group(1))) if found else None
        root = BeautifulSoup("<body></body>", "lxml")
        body = root.body
        assert body is not None
        paragraph = root.new_tag("p")
        paragraph.string = text
        body.append(paragraph)
        meta = PageMeta(url=url or "", title=title or None, extraction="fallback")
        return ExtractedPage(meta=meta, html=self._document(body, meta.title), text_chars=len(text))

    def _extract(self, html: str, url: str | None) -> ExtractedPage:
        soup = BeautifulSoup(html, "lxml")
        base = self._base_url(soup, url)
        meta = PageMeta(
            url=url or "",
            canonical=self._canonical(soup, base),
            title=self._title(soup),
            description=self._description(soup),
            json_ld=self._json_ld(soup),
            links=self.page_links(soup, base),
        )
        self._strip_hard(soup)
        body = soup.body or soup
        lenient = str(body)
        self._strip_boilerplate(soup)
        root, meta.extraction = self._main_root(soup)
        if len(self._text(root)) < self._settings.min_content_chars:
            # Too little survived: keep the whole body with only scripts and the like removed.
            fallback = BeautifulSoup(lenient, "lxml")
            whole = fallback.body or fallback
            if len(self._text(whole)) > len(self._text(root)):
                root = whole
                meta.extraction = "fallback"
        self._resolve_links(root, base)
        self._separate_blocks(root)
        text = self._text(root)
        return ExtractedPage(
            meta=meta,
            html=self._document(root, meta.title),
            text_chars=len(text),
        )

    # Metadata

    def page_links(self, soup: BeautifulSoup, base: str | None) -> list[LinkRef]:
        """Every http(s) link on the raw page, once each, with its anchor text."""
        found: dict[str, str] = {}
        for anchor in soup.find_all("a", href=True):
            if len(found) >= self._settings.max_links_per_page:
                break
            target = self._absolute(base, str(anchor.get("href", "")))
            if target is None or target in found:
                continue
            label = self._text(anchor) or str(anchor.get("aria-label") or anchor.get("title") or "")
            found[target] = label[:300]
        return [LinkRef(url=link, text=text) for link, text in found.items()]

    def _base_url(self, soup: BeautifulSoup, url: str | None) -> str | None:
        base = soup.find("base", href=True)
        if isinstance(base, Tag):
            href = str(base.get("href", "")).strip()
            joined = urljoin(url or "", href)
            if urlsplit(joined).scheme in self.LINK_SCHEMES:
                return joined
        return url

    def _canonical(self, soup: BeautifulSoup, base: str | None) -> str | None:
        for link in soup.find_all("link", href=True):
            rel: Any = link.get("rel") or []
            rels = [str(r) for r in rel] if isinstance(rel, list) else [str(rel)]
            if "canonical" in (r.lower() for r in rels):
                return self._absolute(base, str(link.get("href", "")))
        return None

    def _title(self, soup: BeautifulSoup) -> str | None:
        candidates = [
            soup.title.get_text(" ", strip=True) if soup.title else "",
            self._meta_content(soup, "og:title"),
        ]
        heading = soup.find("h1")
        if heading is not None:
            candidates.append(self._text(heading))
        for candidate in candidates:
            cleaned = self._collapse(candidate)
            if cleaned:
                return cleaned[:300]
        return None

    def _description(self, soup: BeautifulSoup) -> str | None:
        for name in ("description", "og:description", "twitter:description"):
            value = self._collapse(self._meta_content(soup, name))
            if value:
                return value[:1000]
        return None

    @staticmethod
    def _meta_content(soup: BeautifulSoup, name: str) -> str:
        for meta in soup.find_all("meta"):
            key = str(meta.get("name") or meta.get("property") or "").lower()
            if key == name:
                return str(meta.get("content") or "")
        return ""

    def _json_ld(self, soup: BeautifulSoup) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for script in soup.find_all("script", type=True):
            if str(script.get("type", "")).strip().lower() != "application/ld+json":
                continue
            raw = script.string or script.get_text()
            if not raw or len(raw) > self._settings.max_json_ld_bytes:
                continue
            try:
                parsed = json.loads(raw)
            except ValueError:
                continue
            for item in self._flatten_json_ld(parsed):
                if len(items) >= self._settings.max_json_ld_blocks:
                    return items
                if "\\u0000" not in json.dumps(item):
                    items.append(item)
        return items

    @classmethod
    def _flatten_json_ld(cls, value: Any) -> Iterator[dict[str, Any]]:
        if isinstance(value, list):
            for entry in value:
                yield from cls._flatten_json_ld(entry)
        elif isinstance(value, dict):
            graph = value.get("@graph")
            if isinstance(graph, list):
                yield from cls._flatten_json_ld(graph)
            else:
                yield value

    # Clean-up

    def _strip_hard(self, soup: BeautifulSoup) -> None:
        """Things that are never content, whatever the page looks like."""
        for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
            comment.extract()
        for tag in soup.find_all(self.DROP_TAGS):
            tag.decompose()
        body_chars = len(self._text(soup.body or soup)) or 1
        for tag in soup.find_all("form"):
            chars = len(self._text(tag))
            # ASP.NET WebForms wraps the whole page in one form: keep what is inside.
            if (
                tag.find(["main", "article"]) is not None
                or chars > self.PAGE_FORM_CHARS
                or chars >= body_chars / 2
            ):
                tag.unwrap()
            else:
                tag.decompose()
        for tag in list(soup.find_all(True)):
            if tag.decomposed:
                continue
            if self._is_hidden(tag):
                tag.decompose()

    def _strip_boilerplate(self, soup: BeautifulSoup) -> None:
        for tag in soup.find_all(self.BOILERPLATE_TAGS):
            tag.decompose()
        for tag in soup.find_all(self.OUTER_ONLY_TAGS):
            if not tag.decomposed and tag.find_parent(["main", "article"]) is None:
                tag.decompose()
        for tag in list(soup.find_all(True)):
            if tag.decomposed or tag.name in ("html", "body", "main", "article"):
                continue
            role = str(tag.get("role") or "").strip().lower()
            if role in self.BOILERPLATE_ROLES or self._has_boilerplate_name(tag):
                tag.decompose()
        for anchor in soup.find_all("a", href=True):
            href = str(anchor.get("href", ""))
            if href.startswith("#") and "skip" in self._text(anchor).lower():
                anchor.decompose()

    def _has_boilerplate_name(self, tag: Tag) -> bool:
        classes: Any = tag.get("class") or []
        names = [str(c) for c in (classes if isinstance(classes, list) else [classes])]
        names.append(str(tag.get("id") or ""))
        for name in names:
            lowered = name.strip().lower()
            if lowered and (
                lowered in self.BOILERPLATE_NAMES or self.BOILERPLATE_PREFIX.match(lowered)
            ):
                return True
        return False

    def _is_hidden(self, tag: Tag) -> bool:
        if tag.name in ("html", "body"):
            return False
        if tag.has_attr("hidden") or str(tag.get("aria-hidden") or "").lower() == "true":
            return True
        return bool(self.HIDDEN_STYLE.search(str(tag.get("style") or "")))

    def _main_root(self, soup: BeautifulSoup) -> tuple[Tag, str]:
        main = soup.find("main") or soup.find(True, attrs={"role": "main"})
        if isinstance(main, Tag) and len(self._text(main)) >= self._settings.min_main_chars:
            return main, "main"
        articles = [a for a in soup.find_all("article") if a.find_parent("article") is None]
        if len(articles) == 1 and len(self._text(articles[0])) >= self._settings.min_main_chars:
            return articles[0], "article"
        return (soup.body or soup), "body"

    def _resolve_links(self, root: Tag, base: str | None) -> None:
        for anchor in root.find_all("a"):
            target = self._absolute(base, str(anchor.get("href") or ""))
            if target is None:
                # mailto:, tel:, javascript: and in-page anchors: keep the words only.
                anchor.unwrap()
                continue
            anchor.attrs = {"href": target}

    def _separate_blocks(self, root: Tag) -> None:
        """Insert spaces where elements meet without any, so words do not run together."""
        for tag in list(root.find_all(True)):
            if tag.name in self.BLOCK_TAGS:
                tag.insert_before(NavigableString(" "))
                tag.insert_after(NavigableString(" "))
                continue
            following = tag.next_sibling
            if not isinstance(following, Tag) or following.name in self.BLOCK_TAGS:
                continue
            left, right = tag.get_text(), following.get_text()
            # Two inline elements styled as separate lines (a bold label, then a sentence).
            if self.GLUE_LEFT.search(left) and self.GLUE_RIGHT.match(right) and right[0].isupper():
                tag.insert_after(NavigableString(" "))

    def _absolute(self, base: str | None, href: str) -> str | None:
        href = href.strip()
        if not href or href.startswith("#"):
            return None
        try:
            target = urldefrag(urljoin(base or "", href))[0]
            parts = urlsplit(target)
        except ValueError:
            return None
        if parts.scheme not in self.LINK_SCHEMES or not parts.hostname:
            return None
        return target if len(target) <= 2000 else None

    @staticmethod
    def _document(root: Tag, title: str | None) -> str:
        inner = (
            "".join(str(child) for child in root.children)
            if root.name in ("body", "[document]")
            else str(root)
        )
        head = f"<title>{escape(title)}</title>" if title else ""
        return f'<html><head><meta charset="utf-8">{head}</head><body>{inner}</body></html>'

    @classmethod
    def _text(cls, tag: Tag) -> str:
        return cls._collapse(tag.get_text(" "))

    @staticmethod
    def _collapse(text: str) -> str:
        return " ".join(text.split())


class RepeatedBlockFilter:
    """Drops text blocks that repeat across many pages of one crawl (menus, footers, CTAs).

    A block is a paragraph, list item, table cell and the like. Its fingerprint
    is the text lower-cased, years removed and whitespace collapsed, so "© 2025" and
    "© 2026" footers match while "Price: 99" and "Price: 199" stay different.
    """

    # Headings are structure, not furniture: a template's repeated "Why it matters" heading
    # stays, and a footer heading left without its text never becomes a chunk anyway.
    BLOCKS: ClassVar[tuple[str, ...]] = (
        "p",
        "li",
        "dt",
        "dd",
        "td",
        "th",
        "blockquote",
        "pre",
        "figcaption",
        "caption",
        "address",
    )
    CONTAINERS: ClassVar[tuple[str, ...]] = ("ul", "ol", "dl", "table", "section", "div")
    YEARS: ClassVar[re.Pattern[str]] = re.compile(r"\b(?:19|20)\d{2}\b")

    def __init__(self, settings: HtmlSettings | None = None) -> None:
        self._settings = settings or HtmlSettings()

    @classmethod
    def fingerprint(cls, text: str) -> str:
        normal = " ".join(cls.YEARS.sub("", text.lower()).split())
        return hashlib.sha256(normal.encode("utf-8")).hexdigest()[:24] if normal else ""

    def fingerprints(self, html: str) -> set[str]:
        try:
            soup = BeautifulSoup(html, "lxml")
            return {key for _, key in self._blocks(soup) if key}
        except RecursionError:
            return set()  # absurdly deep page: it simply takes no part in the comparison

    def repeated(self, pages: Iterable[set[str]]) -> set[str]:
        """Fingerprints present on enough pages to count as site furniture."""
        page_sets = list(pages)
        if len(page_sets) < self._settings.repeat_min_pages:
            return set()
        counts: Counter[str] = Counter()
        for keys in page_sets:
            counts.update(keys)
        needed = max(
            self._settings.repeat_min_pages,
            self._settings.repeat_min_ratio * len(page_sets),
        )
        return {key for key, seen in counts.items() if seen >= needed}

    def strip(self, html: str, repeated: set[str]) -> str:
        if not repeated:
            return html
        try:
            soup = BeautifulSoup(html, "lxml")
            for tag, key in list(self._blocks(soup)):
                if key in repeated and not tag.decomposed:
                    tag.decompose()
            for container in reversed(soup.find_all(self.CONTAINERS)):
                if not container.decomposed and not container.get_text(strip=True):
                    container.decompose()
            return str(soup)
        except RecursionError:
            return html

    def _blocks(self, soup: BeautifulSoup) -> Iterator[tuple[Tag, str]]:
        for tag in soup.find_all(self.BLOCKS):
            # The innermost block decides: a list item holding a paragraph is the paragraph.
            if tag.find(self.BLOCKS) is not None:
                continue
            yield tag, self.fingerprint(tag.get_text(" "))

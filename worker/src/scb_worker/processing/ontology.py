"""A light knowledge graph for one source, from structure that is already there.

No model and no download: page titles, heading paths (a free taxonomy), links
between pages and their anchor text, schema.org JSON-LD, and capitalised
phrases or acronyms that repeat across chunks. What comes out:

- entities: pages, the document, heading sections, JSON-LD items, repeated terms;
- aliases: anchor texts pointing at a page, JSON-LD alternate names, and
  acronyms defined in the text ("Managed Security Service Provider (MSSP)");
- relations: JSON-LD properties, `part_of` from the heading tree and
  breadcrumbs, `links_to` between pages, and weak `co_occurs_with` for names
  that share a chunk (weighted by how many chunks they share);
- mentions: which chunk names which entity.

An optional model step (`LlmRelations`) can add relations too; it is off by
default and makes no call unless a `RelationExtractor` is supplied.
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from collections import Counter, defaultdict
from collections.abc import Iterable
from itertools import combinations
from typing import Any, ClassVar
from urllib.parse import urlsplit

from pydantic import BaseModel, Field
from scb_core.db.enums import RelationMethod
from scb_core.knowledge.graph import EntityNames, PageUrls
from scb_core.knowledge.models import (
    ChunkDraft,
    ConvertedSource,
    EntityDraft,
    GraphDraft,
    PageLinkDraft,
    PageMeta,
    RelationDraft,
)

from scb_worker.processing.limits import OntologySettings

log = logging.getLogger(__name__)


class EntityType:
    """Entity types used outside JSON-LD."""

    PAGE = "page"
    DOCUMENT = "document"
    SECTION = "section"
    TERM = "term"
    # Their mentions come from where a chunk sits, not from its words.
    STRUCTURAL: ClassVar[frozenset[str]] = frozenset({PAGE, DOCUMENT, SECTION})


class GraphBuilder:
    """Collects entities, aliases, mentions and relations under the source's caps.

    Entities are keyed by type and normalised name, so the same thing found
    twice is one entity. Relations are kept once per (subject, predicate,
    object, method); a repeat raises the weight of co-occurrences only.
    """

    # When relations must be cut, stated facts go before weak co-occurrence.
    METHOD_ORDER: ClassVar[dict[RelationMethod, int]] = {
        RelationMethod.JSON_LD: 0,
        RelationMethod.HEADING: 1,
        RelationMethod.LINK: 2,
        RelationMethod.LLM: 3,
        RelationMethod.COOCCURRENCE: 4,
    }

    def __init__(self, names: EntityNames, settings: OntologySettings) -> None:
        self._names = names
        self._settings = settings
        self._entities: dict[str, EntityDraft] = {}
        # Normalised name or alias -> entity key, for `find`.
        self._by_name: dict[str, str] = {}
        self._relations: dict[tuple[str, str, str, RelationMethod], RelationDraft] = {}
        self._links: dict[tuple[str, str, str], PageLinkDraft] = {}

    @classmethod
    def from_draft(
        cls, draft: GraphDraft, names: EntityNames, settings: OntologySettings
    ) -> GraphBuilder:
        builder = cls(names, settings)
        for entity in draft.entities:
            builder._entities[entity.key] = entity.model_copy(deep=True)
            for form in (entity.norm_name, *entity.aliases):
                builder._by_name.setdefault(form, entity.key)
        for relation in draft.relations:
            key = (relation.subject, relation.predicate, relation.object, relation.method)
            builder._relations[key] = relation.model_copy()
        for link in draft.links:
            builder._links[(link.source_url, link.target_key, link.text)] = link
        return builder

    @property
    def entities(self) -> dict[str, EntityDraft]:
        return self._entities

    def find(self, name: str) -> str | None:
        """The key of an existing entity with this name or alias, any type."""
        return self._by_name.get(self._names.normalise(name))

    def entity(
        self, name: str, type_: str, aliases: Iterable[str] = (), page_url: str | None = None
    ) -> str | None:
        """Add (or reuse) an entity. None when the name is unusable or the cap is reached."""
        clean = " ".join(str(name).split())
        if len(clean) > self._settings.max_name_chars:
            clean = clean[: self._settings.max_name_chars].rsplit(" ", 1)[0]
        norm = self._names.normalise(clean)
        if not self.usable(norm):
            return None
        type_ = type_[:32] or EntityType.TERM
        key = f"{type_}:{norm}"
        entity = self._entities.get(key)
        if entity is None:
            if len(self._entities) >= self._settings.max_entities:
                return None
            entity = EntityDraft(name=clean[:200], norm_name=norm, type=type_, page_url=page_url)
            self._entities[key] = entity
            self._by_name.setdefault(norm, key)
        elif page_url and not entity.page_url:
            entity.page_url = page_url
        for alias in aliases:
            self.alias(key, alias)
        return key

    def usable(self, norm: str) -> bool:
        if len(norm) < 2 or norm in self._names.STOPWORDS:
            return False
        return any(c.isalpha() for c in norm)

    def alias(self, key: str | None, alias: str) -> None:
        if key is None or key not in self._entities:
            return
        entity = self._entities[key]
        norm = self._names.normalise(alias)
        if (
            self.usable(norm)
            and norm != entity.norm_name
            and norm not in entity.aliases
            and len(entity.aliases) < self._settings.max_aliases
        ):
            entity.aliases.append(norm)
            self._by_name.setdefault(norm, key)

    def mention(self, key: str | None, ordinal: int, count: int = 1) -> None:
        if key is not None and key in self._entities:
            mentions = self._entities[key].mentions
            mentions[ordinal] = mentions.get(ordinal, 0) + count

    def relate(
        self,
        subject: str | None,
        predicate: str,
        obj: str | None,
        method: RelationMethod,
        chunk: int | None = None,
        weight: float = 1.0,
    ) -> None:
        if subject is None or obj is None or subject == obj:
            return
        if subject not in self._entities or obj not in self._entities:
            return
        predicate = predicate[:64]
        key = (subject, predicate, obj, method)
        known = self._relations.get(key)
        if known is None:
            self._relations[key] = RelationDraft(
                subject=subject,
                predicate=predicate,
                object=obj,
                method=method,
                chunk_ordinal=chunk,
                weight=weight,
            )
        elif method is RelationMethod.COOCCURRENCE or method is RelationMethod.LINK:
            known.weight += weight
        if known is not None and known.chunk_ordinal is None:
            known.chunk_ordinal = chunk

    def link(self, source_url: str, target_key: str, text: str) -> bool:
        key = (source_url, target_key, text)
        if key in self._links:
            return True
        if len(self._links) >= self._settings.max_links:
            return False
        self._links[key] = PageLinkDraft(source_url=source_url, target_key=target_key, text=text)
        return True

    def draft(self) -> GraphDraft:
        """The graph with the per-entity mention cap and the relation cap applied."""
        cap = self._settings.max_mentions_per_entity
        entities = []
        for entity in self._entities.values():
            best = sorted(entity.mentions.items(), key=lambda kv: (-kv[1], kv[0]))[:cap]
            entities.append(entity.model_copy(update={"mentions": dict(sorted(best))}))
        relations = sorted(
            self._relations.values(),
            key=lambda r: (self.METHOD_ORDER[r.method], -r.weight),
        )[: self._settings.max_relations]
        return GraphDraft(entities=entities, relations=relations, links=list(self._links.values()))


class TermFinder:
    """Capitalised phrases, acronyms and acronym definitions in running text.

    Simple on purpose: "Managed Detection and Response", "MSSP", and
    "Security Operations Centre (SOC)" (which makes SOC an alias). A capital
    at the start of a sentence alone is not a term: phrases need two words.
    """

    # Runs stay on one line: a heading line followed by a sentence is not one name.
    _CAPITAL_RUN = re.compile(
        r"\b[A-Z][\w&+\-]*"
        r"(?:[ \t]+(?:(?:of|and|for|the|de|&|in|on|to)[ \t]+)?[A-Z][\w&+\-]*){1,5}\b"
    )
    _ACRONYM = re.compile(r"\b[A-Z][A-Z0-9&]{1,5}(?:s\b|\b)")
    # Two or more all-caps words in a row ("MANAGED SECURITY") are shouting, not acronyms.
    _SHOUTED = re.compile(r"\b[A-Z][A-Z&]+[A-Z0-9&]*(?:[ \t]+[A-Z][A-Z&]+[A-Z0-9&]*)+\b")
    _DEFINITION = re.compile(
        r"\b((?:[A-Z][\w\-]*[ \t]+(?:(?:of|and|for|the|&|in|on|to)[ \t]+)?){1,7}[A-Z][\w\-]*)"
        r"[ \t]*\([ \t]*([A-Z][A-Za-z0-9&]{1,9})[ \t]*\)"
    )
    LEADING: ClassVar[frozenset[str]] = frozenset(
        """the a an our your we this that these those in on for with if when what how why
        where who it its all any each every and or but to from by at as is are you i my
        their there here also then so after before during while use see contact get""".split()
    )
    NOT_ACRONYMS: ClassVar[frozenset[str]] = frozenset(
        """OK AM PM AND THE FOR YOU OUR NEW FREE NOW NOTE TIP NB PS ETC VS NO YES ALL
        ID TV""".split()
    )

    def phrases(self, text: str) -> list[str]:
        found: list[str] = []
        for match in self._CAPITAL_RUN.finditer(text):
            words = match.group(0).split()
            while words and words[0].lower() in self.LEADING:
                words.pop(0)
            while words and words[-1].lower() in self.LEADING:
                words.pop()
            if len(words) >= 2:
                found.append(" ".join(words))
        return found

    def acronyms(self, text: str) -> list[str]:
        quiet = self._SHOUTED.sub(" ", text)
        found: list[str] = []
        for match in self._ACRONYM.finditer(quiet):
            word = match.group(0)
            if word.endswith("s") and word[:-1].isupper():
                word = word[:-1]
            if sum(c.isalpha() for c in word) >= 2 and word not in self.NOT_ACRONYMS:
                found.append(word)
        return found

    def definitions(self, text: str) -> list[tuple[str, str]]:
        """(long form, acronym) when the acronym's letters start the long form's words."""
        pairs: list[tuple[str, str]] = []
        for match in self._DEFINITION.finditer(text):
            words, acronym = match.group(1).split(), match.group(2)
            # Connectors ("and", "of") are part of the name but have no letter in it.
            capitals = [i for i, w in enumerate(words) if w[0].isupper()]
            initials = "".join(words[i][0] for i in capitals)
            letters = "".join(c for c in acronym if c.isupper())
            if len(letters) < 2 or not initials.endswith(letters):
                continue
            # Keep just the words the acronym spells, from the end of the phrase.
            start = capitals[len(capitals) - len(letters)]
            pairs.append((" ".join(words[start:]), acronym))
        return pairs


class SchemaOrgMapper:
    """schema.org JSON-LD items -> typed entities and relations."""

    TYPES: ClassVar[dict[str, str]] = {
        "organization": "organization",
        "corporation": "organization",
        "localbusiness": "organization",
        "professionalservice": "organization",
        "ngo": "organization",
        "educationalorganization": "organization",
        "product": "product",
        "productmodel": "product",
        "individualproduct": "product",
        "softwareapplication": "product",
        "webapplication": "product",
        "mobileapplication": "product",
        "service": "service",
        "financialproduct": "service",
        "offer": "offer",
        "aggregateoffer": "offer",
        "offercatalog": "offer",
        "brand": "brand",
        "person": "person",
        "place": "place",
        "postaladdress": "place",
        "country": "place",
        "city": "place",
        "administrativearea": "place",
        "contactpoint": "contact",
        "question": "question",
        "event": "event",
        "course": "course",
        "howto": "howto",
        "article": "article",
        "blogposting": "article",
        "newsarticle": "article",
        "techarticle": "article",
        "website": "website",
    }
    # The page itself: its name becomes an alias of the page entity.
    PAGE_TYPES: ClassVar[frozenset[str]] = frozenset(
        {"webpage", "faqpage", "aboutpage", "contactpage", "collectionpage", "itempage", "qapage"}
    )
    PREDICATES: ClassVar[dict[str, str]] = {
        "brand": "has_brand",
        "manufacturer": "made_by",
        "provider": "provided_by",
        "seller": "sold_by",
        "offers": "has_offer",
        "makesOffer": "has_offer",
        "hasOfferCatalog": "has_offer",
        "itemOffered": "offer_for",
        "itemListElement": "has_part",
        "hasPart": "has_part",
        "department": "has_part",
        "subOrganization": "has_part",
        "parentOrganization": "part_of",
        "isPartOf": "part_of",
        "memberOf": "member_of",
        "founder": "founded_by",
        "author": "written_by",
        "publisher": "published_by",
        "address": "located_at",
        "location": "located_at",
        "areaServed": "serves_area",
        "contactPoint": "has_contact",
        "mainEntity": "about",
        "about": "about",
        "isRelatedTo": "related_to",
        "isSimilarTo": "related_to",
        "category": "in_category",
        "serviceType": "of_type",
        "employee": "employs",
        "audience": "for_audience",
    }
    # Plain-text values of these properties still name something.
    STRING_TYPES: ClassVar[dict[str, str]] = {
        "brand": "brand",
        "manufacturer": "organization",
        "provider": "organization",
        "seller": "organization",
        "founder": "person",
        "author": "person",
        "publisher": "organization",
        "areaServed": "place",
        "address": "place",
        "category": "topic",
        "serviceType": "topic",
        "isRelatedTo": "term",
    }
    ALIASES: ClassVar[tuple[str, ...]] = ("alternateName", "legalName", "alias")
    MAX_VALUES: ClassVar[int] = 20

    def __init__(self, builder: GraphBuilder, max_depth: int = 3) -> None:
        self._builder = builder
        self._max_depth = max_depth

    def map(
        self,
        item: dict[str, Any],
        page_key: str | None,
        page_urls: dict[str, str],
        evidence: int | None,
    ) -> str | None:
        """Add the item (and what it names) to the graph; returns its entity key."""
        return self._map(item, page_key, page_urls, evidence, 0, (page_key, None))

    def _map(
        self,
        item: dict[str, Any],
        page_key: str | None,
        page_urls: dict[str, str],
        evidence: int | None,
        depth: int,
        parent: tuple[str | None, str | None],
    ) -> str | None:
        """`parent` is (entity, predicate) of the item that led here.

        A node without a name (an Offer with neither name nor price, say) is
        skipped over: what it names is tied to the parent with the parent's
        predicate, so Organization -makesOffer-> Offer -itemOffered-> Service
        becomes `Organization has_offer Service`.
        """
        kinds = [k.lower() for k in self._strings(item.get("@type"))]
        if "breadcrumblist" in kinds:
            self._breadcrumbs(item, page_key, page_urls, evidence)
            return None
        builder = self._builder
        key: str | None
        if any(k in self.PAGE_TYPES for k in kinds) and page_key is not None:
            key = page_key
            builder.alias(key, self._name(item, kinds))
        else:
            type_ = next((self.TYPES[k] for k in kinds if k in self.TYPES), None)
            if type_ is None:
                type_ = next((k for k in kinds if k.isalnum()), "thing")
            name = self._name(item, kinds)
            aliases = [a for prop in self.ALIASES for a in self._strings(item.get(prop))]
            key = builder.entity(name, type_, aliases) if name else None
        if depth >= self._max_depth:
            return key
        for prop, own_predicate in self.PREDICATES.items():
            subject, predicate = (key, own_predicate)
            if key is None:
                subject, predicate = parent[0], parent[1] or own_predicate
            for value in self._values(item.get(prop)):
                child: str | None = None
                if isinstance(value, dict):
                    child = self._map(
                        value, page_key, page_urls, evidence, depth + 1, (subject, predicate)
                    )
                elif isinstance(value, str) and prop in self.STRING_TYPES:
                    if not value.startswith(("http://", "https://", "/")):
                        child = builder.entity(value, self.STRING_TYPES[prop])
                builder.relate(subject, predicate, child, RelationMethod.JSON_LD, evidence)
        return key

    def _breadcrumbs(
        self,
        item: dict[str, Any],
        page_key: str | None,
        page_urls: dict[str, str],
        evidence: int | None,
    ) -> None:
        """Home > Services > Managed security: each step is part_of the one before."""
        steps = [s for s in self._values(item.get("itemListElement")) if isinstance(s, dict)]
        steps.sort(key=lambda s: self._position(s.get("position")))
        previous: str | None = None
        for step in steps:
            target = step.get("item")
            name = step.get("name")
            url = target if isinstance(target, str) else None
            if isinstance(target, dict):
                name = name or target.get("name")
                url = target.get("@id") or target.get("url")
            key = page_urls.get(PageUrls.key(url)) if isinstance(url, str) else None
            if key is not None and isinstance(name, str):
                self._builder.alias(key, name)
            elif isinstance(name, str):
                key = self._builder.entity(name, EntityType.SECTION)
            self._builder.relate(key, "part_of", previous, RelationMethod.JSON_LD, evidence)
            previous = key or previous
        if previous is not None and page_key is not None and previous != page_key:
            self._builder.relate(page_key, "part_of", previous, RelationMethod.JSON_LD, evidence)

    def _name(self, item: dict[str, Any], kinds: list[str]) -> str:
        for prop in ("name", "headline"):
            for value in self._strings(item.get(prop)):
                return value
        if "offer" in kinds or "aggregateoffer" in kinds:
            price = item.get("price") or item.get("lowPrice")
            currency = item.get("priceCurrency") or ""
            if isinstance(price, str | int | float):
                return f"{price} {currency}".strip()
        if "postaladdress" in kinds:
            parts = [
                item.get(p)
                for p in ("streetAddress", "addressLocality", "addressRegion", "addressCountry")
            ]
            return ", ".join(p for p in parts if isinstance(p, str) and p.strip())
        if "contactpoint" in kinds:
            return next(iter(self._strings(item.get("contactType"))), "")
        return ""

    @classmethod
    def _values(cls, value: Any) -> list[Any]:
        values = value if isinstance(value, list) else [value]
        return [v for v in values if v is not None][: cls.MAX_VALUES]

    @classmethod
    def _strings(cls, value: Any) -> list[str]:
        return [v.strip() for v in cls._values(value) if isinstance(v, str) and v.strip()]

    @staticmethod
    def _position(value: Any) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return float("inf")


class MentionScanner:
    """Finds entity names and aliases in chunk text, as whole-word runs.

    A one-word name is only looked for when it was written in capitals (SIEM,
    EDR) or is an alias (mostly defined acronyms): a one-word topic such as
    "Security" would otherwise be "mentioned" by every chunk about anything.
    """

    def __init__(self, names: EntityNames) -> None:
        self._names = names

    def scan(
        self, entities: dict[str, EntityDraft], texts: Iterable[tuple[int, str]]
    ) -> dict[int, Counter[str]]:
        """Chunk ordinal -> how often each entity key appears in it."""
        index: dict[str, list[tuple[tuple[str, ...], str]]] = defaultdict(list)
        for key, entity in entities.items():
            forms = [*entity.aliases]
            if " " in entity.norm_name or entity.name.isupper():
                forms.insert(0, entity.norm_name)
            for form in dict.fromkeys(forms):
                run = tuple(form.split())
                if not run or (len(run) == 1 and run[0] in self._names.STOPWORDS):
                    continue
                index[run[0]].append((run, key))
        found: dict[int, Counter[str]] = {}
        for ordinal, text in texts:
            words = self._names.words(text)
            counts: Counter[str] = Counter()
            for i, word in enumerate(words):
                for run, key in index.get(word, ()):
                    if tuple(words[i : i + len(run)]) == run:
                        counts[key] += 1
            if counts:
                found[ordinal] = counts
        return found


class OntologyExtractor:
    """Builds a source's `GraphDraft` from its chunks, pages and JSON-LD."""

    # Link words that say nothing about the page they point to.
    GENERIC_ANCHORS: ClassVar[frozenset[str]] = frozenset(
        {
            "read more",
            "learn more",
            "more",
            "click here",
            "here",
            "details",
            "more details",
            "see more",
            "view",
            "view more",
            "link",
            "this",
            "continue",
            "continue reading",
            "next",
            "previous",
            "back",
            "find out more",
            "discover more",
            "get started",
        }
    )
    _FILE_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,5}$")

    def __init__(
        self,
        settings: OntologySettings | None = None,
        names: EntityNames | None = None,
        terms: TermFinder | None = None,
    ) -> None:
        self._settings = settings or OntologySettings()
        self._names = names or EntityNames()
        self._terms = terms or TermFinder()

    @property
    def settings(self) -> OntologySettings:
        return self._settings

    @property
    def names(self) -> EntityNames:
        return self._names

    def extract(self, source: ConvertedSource) -> GraphDraft:
        if not self._settings.enabled:
            return GraphDraft()
        builder = GraphBuilder(self._names, self._settings)
        chunks = source.chunks
        page_keys = self._pages(builder, source)
        root = None if source.pages else self._document(builder, source)
        self._links(builder, source.pages, page_keys)
        self._headings(builder, chunks, page_keys, root)
        self._json_ld(builder, source, page_keys)
        self._repeated_terms(builder, chunks)
        self._text_mentions(builder, chunks)
        return builder.draft()

    # Pages and documents

    def _pages(self, builder: GraphBuilder, source: ConvertedSource) -> dict[str, str]:
        """Page URL key -> the page's entity key; each page's chunks mention it."""
        keys: dict[str, str] = {}
        for page in source.pages:
            name, aliases = self._page_name(page)
            key = builder.entity(name, EntityType.PAGE, aliases, page_url=page.url)
            if key is None:
                continue
            keys[PageUrls.key(page.url)] = key
            if page.canonical:
                keys.setdefault(PageUrls.key(page.canonical), key)
        for chunk in source.chunks:
            if chunk.location.url:
                builder.mention(keys.get(PageUrls.key(chunk.location.url)), chunk.ordinal)
        return keys

    def _page_name(self, page: PageMeta) -> tuple[str, list[str]]:
        """ "Managed security | Acme" -> "Managed security", with the whole title as alias."""
        slug = self._slug(page.url)
        title = " ".join((page.title or "").split())
        if not title:
            return slug, []
        first = re.split(r"\s+[|\u2013\u2014\-:\u00b7]\s+", title, maxsplit=1)[0]
        name = first if len(first) >= 3 else title
        return name, [a for a in (title, slug) if a]

    @staticmethod
    def _slug(url: str) -> str:
        """The last path segment as words: /services/managed-security -> managed security."""
        try:
            path = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
        except ValueError:
            return ""
        path = re.sub(r"\.(html?|php|aspx?)$", "", path, flags=re.IGNORECASE)
        return " ".join(re.split(r"(?:%20|[-_+])+", path)).strip()

    def _document(self, builder: GraphBuilder, source: ConvertedSource) -> str | None:
        title = (source.title or "").strip()
        if not title:
            return None
        if self._FILE_EXTENSION.search(title) and " " not in title:
            title = re.sub(r"[_\-]+", " ", self._FILE_EXTENSION.sub("", title))
        key = builder.entity(title, EntityType.DOCUMENT)
        for chunk in source.chunks:
            builder.mention(key, chunk.ordinal)
        return key

    # Links

    def _links(
        self, builder: GraphBuilder, pages: list[PageMeta], page_keys: dict[str, str]
    ) -> None:
        """Same-site links are kept; anchors become aliases of the page they lead to."""
        for page in pages:
            own = PageUrls.key(page.url)
            host = PageUrls.host(page.url)
            source_key = page_keys.get(own)
            for link in page.links:
                target = PageUrls.key(link.url)
                if target == own or PageUrls.host(link.url) != host:
                    continue
                text = " ".join(link.text.split())[:300]
                if not builder.link(page.url, target, text):
                    return
                target_key = page_keys.get(target)
                if target_key is None:
                    continue
                if self._good_anchor(text):
                    builder.alias(target_key, text)
                builder.relate(source_key, "links_to", target_key, RelationMethod.LINK)

    def _good_anchor(self, text: str) -> bool:
        norm = self._names.normalise(text)
        return 2 <= len(norm) <= 80 and norm not in self.GENERIC_ANCHORS

    # Headings

    def _headings(
        self,
        builder: GraphBuilder,
        chunks: list[ChunkDraft],
        page_keys: dict[str, str],
        root: str | None,
    ) -> None:
        """Each heading is a section, part_of the heading above it (or of its page)."""
        generic = self._generic_headings(chunks)
        for chunk in chunks:
            top = page_keys.get(PageUrls.key(chunk.location.url)) if chunk.location.url else root
            parent = top
            top_norm = builder.entities[top].norm_name if top in builder.entities else ""
            for heading in chunk.headings:
                norm = self._names.normalise(heading)
                if not norm or norm in generic:
                    continue
                if norm == top_norm:
                    continue  # the page's own title repeated as its first heading
                key = builder.entity(heading, EntityType.SECTION)
                if key is None:
                    continue
                builder.mention(key, chunk.ordinal)
                builder.relate(key, "part_of", parent, RelationMethod.HEADING, chunk.ordinal)
                parent = key

    def _generic_headings(self, chunks: list[ChunkDraft]) -> set[str]:
        """Headings like "Overview" that sit under several different parents name nothing."""
        parents: dict[str, set[tuple[str, ...]]] = defaultdict(set)
        for chunk in chunks:
            place = chunk.location.url or ""
            for depth, heading in enumerate(chunk.headings):
                above = tuple(self._names.normalise(h) for h in chunk.headings[:depth])
                parents[self._names.normalise(heading)].add((place, *above))
        return {norm for norm, seen in parents.items() if len(seen) > 1}

    # JSON-LD

    def _json_ld(
        self, builder: GraphBuilder, source: ConvertedSource, page_keys: dict[str, str]
    ) -> None:
        mapper = SchemaOrgMapper(builder, self._settings.max_json_ld_depth)
        first_chunk: dict[str, int] = {}
        for chunk in source.chunks:
            if chunk.location.url:
                first_chunk.setdefault(PageUrls.key(chunk.location.url), chunk.ordinal)
        if source.pages:
            for page in source.pages:
                own = PageUrls.key(page.url)
                for item in page.json_ld:
                    mapper.map(item, page_keys.get(own), page_keys, first_chunk.get(own))
        else:
            evidence = source.chunks[0].ordinal if source.chunks else None
            for item in source.json_ld:
                mapper.map(item, None, page_keys, evidence)

    # Terms and mentions

    def _repeated_terms(self, builder: GraphBuilder, chunks: list[ChunkDraft]) -> None:
        """Capitalised phrases and acronyms seen in enough chunks, plus defined acronyms."""
        seen: dict[str, set[int]] = defaultdict(set)
        display: dict[str, str] = {}
        defined: dict[str, str] = {}
        headed: set[str] = set()
        for chunk in chunks:
            for form in [*self._terms.phrases(chunk.text), *self._terms.acronyms(chunk.text)]:
                norm = self._names.normalise(form)
                seen[norm].add(chunk.ordinal)
                display.setdefault(norm, form)
            for long_form, acronym in self._terms.definitions(chunk.text):
                defined[self._names.normalise(acronym)] = long_form
            headed.update(self._names.normalise(h) for h in chunk.headings)
        for acronym, long_form in defined.items():
            key = builder.find(long_form) or builder.entity(long_form, EntityType.TERM)
            builder.alias(key, acronym)
        ranked = sorted(seen.items(), key=lambda kv: (-len(kv[1]), min(kv[1])))
        for norm, ordinals in ranked:
            if len(builder.entities) >= self._settings.max_entities:
                break
            if len(ordinals) < self._settings.min_term_chunks and norm not in headed:
                continue
            if builder.find(display[norm]) is None:
                builder.entity(display[norm], EntityType.TERM)

    def _text_mentions(self, builder: GraphBuilder, chunks: list[ChunkDraft]) -> None:
        """Mentions from chunk words (capped per chunk), then weighted co-occurrence."""
        settings = self._settings
        found = MentionScanner(self._names).scan(
            builder.entities, ((c.ordinal, c.text) for c in chunks)
        )
        spread = Counter(key for counts in found.values() for key in counts)
        ubiquitous = (
            {k for k, n in spread.items() if n / len(chunks) > settings.ubiquitous_share}
            if len(chunks) >= settings.ubiquitous_min_chunks
            else set()
        )
        for ordinal, counts in found.items():
            named = [
                (key, n)
                for key, n in counts.most_common()
                if key not in ubiquitous and builder.entities[key].type not in EntityType.STRUCTURAL
            ][: settings.max_entities_per_chunk]
            for key, n in named:
                builder.mention(key, ordinal, n)
            for a, b in combinations(sorted(key for key, _ in named), 2):
                builder.relate(a, "co_occurs_with", b, RelationMethod.COOCCURRENCE, ordinal)


# Optional model step ---------------------------------------------------------------------


class LlmRelationSettings(BaseModel):
    """Switch and cost caps for model-extracted relations. Off by default."""

    enabled: bool = False
    # Chunks per source sent to the model (those naming the most entities first).
    max_chunks: int = Field(default=50, ge=0)
    # All input characters for one source, a hard stop on cost.
    max_input_chars: int = Field(default=200_000, gt=0)
    max_relations_per_chunk: int = Field(default=10, ge=0)


class RelationRequest(BaseModel):
    """What the model sees for one chunk."""

    title: str | None = None
    chunk: str
    # Names already known in this chunk, so the model reuses them.
    known: list[str] = Field(default_factory=list)


class ExtractedRelation(BaseModel):
    subject: str
    predicate: str
    object: str


class RelationExtractor(ABC):
    """Reads (subject, predicate, object) facts from one chunk. Implementations call a model."""

    @abstractmethod
    async def extract(self, request: RelationRequest) -> list[ExtractedRelation]:
        """Facts stated in the chunk; an empty list means none."""


class LlmRelations:
    """Adds model-extracted relations to a source's graph, within the caps.

    Does nothing unless `settings.enabled` is on and an extractor is supplied,
    so no model is called by default. A failing call never fails the source.
    """

    PREDICATE: ClassVar[re.Pattern[str]] = re.compile(r"[^a-z0-9]+")

    def __init__(
        self,
        ontology: OntologyExtractor,
        extractor: RelationExtractor | None = None,
        settings: LlmRelationSettings | None = None,
    ) -> None:
        self._ontology = ontology
        self._extractor = extractor
        self._settings = settings or LlmRelationSettings()

    @property
    def active(self) -> bool:
        return self._settings.enabled and self._extractor is not None

    async def apply(self, source: ConvertedSource) -> int:
        """Returns how many relations the model added."""
        if not self.active or self._extractor is None:
            return 0
        settings = self._settings
        builder = GraphBuilder.from_draft(
            source.graph, self._ontology.names, self._ontology.settings
        )
        known = self._known_by_chunk(source.graph)
        spent = added = 0
        for chunk in self._busiest(source.chunks, known)[: settings.max_chunks]:
            request = RelationRequest(
                title=source.title, chunk=chunk.text, known=known.get(chunk.ordinal, [])
            )
            cost = len(request.chunk) + sum(len(k) for k in request.known)
            if spent + cost > settings.max_input_chars:
                source.warnings.append("Model relations stopped early: the input cap was reached.")
                break
            spent += cost
            try:
                facts = await self._extractor.extract(request)
            except Exception:
                log.warning("relation extraction failed for one chunk")
                continue
            for fact in facts[: settings.max_relations_per_chunk]:
                predicate = self.PREDICATE.sub("_", fact.predicate.lower()).strip("_")
                if not predicate:
                    continue
                subject = builder.find(fact.subject) or builder.entity(fact.subject, "term")
                obj = builder.find(fact.object) or builder.entity(fact.object, "term")
                if subject is None or obj is None or subject == obj:
                    continue
                builder.mention(subject, chunk.ordinal)
                builder.mention(obj, chunk.ordinal)
                builder.relate(subject, predicate, obj, RelationMethod.LLM, chunk.ordinal)
                added += 1
        source.graph = builder.draft()
        return added

    @staticmethod
    def _known_by_chunk(graph: GraphDraft) -> dict[int, list[str]]:
        known: dict[int, list[str]] = defaultdict(list)
        for entity in graph.entities:
            if entity.type in EntityType.STRUCTURAL:
                continue
            for ordinal in entity.mentions:
                known[ordinal].append(entity.name)
        return known

    @staticmethod
    def _busiest(chunks: list[ChunkDraft], known: dict[int, list[str]]) -> list[ChunkDraft]:
        return sorted(chunks, key=lambda c: (-len(known.get(c.ordinal, [])), c.ordinal))

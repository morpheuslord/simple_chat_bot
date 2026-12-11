"""Knowledge-graph extraction: terms, JSON-LD, headings, links, mentions, caps, model step."""

from __future__ import annotations

import json
from typing import Any

import pytest
from scb_core.db.enums import RelationMethod
from scb_core.knowledge.graph import EntityNames
from scb_core.knowledge.models import (
    ChunkDraft,
    ConvertedSource,
    GraphDraft,
    LinkRef,
    PageMeta,
    RelationDraft,
    SourceLocation,
)
from scb_worker.processing import (
    CrawlSettings,
    ExtractedRelation,
    GraphBuilder,
    KnowledgeChunker,
    LlmRelations,
    LlmRelationSettings,
    MentionScanner,
    OntologyExtractor,
    OntologySettings,
    RelationExtractor,
    RelationRequest,
    SourceConverter,
    SourceProcessor,
    TermFinder,
)
from worker_fakes import FakeResolver, Site, WordCounter

HOME = "https://acme.test/"
MSSP = "https://acme.test/mssp.html"
NAMES = EntityNames()


def chunk(ordinal: int, text: str, headings: list[str], url: str | None = None) -> ChunkDraft:
    return ChunkDraft(
        ordinal=ordinal, text=text, headings=headings, location=SourceLocation(url=url)
    )


def crawl(**settings: Any) -> tuple[ConvertedSource, GraphDraft]:
    pages = [
        PageMeta(
            url=HOME,
            title="Acme | Home",
            links=[
                LinkRef(url=MSSP, text="Managed security (MSSP)"),
                LinkRef(url=MSSP + "#pricing", text="Read more"),
                LinkRef(url="https://acme.test/contact", text="Contact"),
                LinkRef(url="https://elsewhere.test/", text="Partner"),
            ],
            json_ld=[
                {
                    "@type": "Organization",
                    "name": "Acme Security Ltd",
                    "alternateName": "Acme",
                    "makesOffer": {
                        "@type": "Offer",
                        "itemOffered": {
                            "@type": "Service",
                            "name": "Managed Detection and Response",
                            "brand": "Acme Shield",
                        },
                    },
                }
            ],
        ),
        PageMeta(
            url=MSSP,
            title="Managed Security - Acme",
            links=[LinkRef(url=HOME, text="Home")],
            json_ld=[
                {
                    "@type": "BreadcrumbList",
                    "itemListElement": [
                        {"@type": "ListItem", "position": 2, "name": "Managed", "item": MSSP},
                        {"@type": "ListItem", "position": 1, "name": "Start", "item": HOME},
                    ],
                },
                {
                    "@type": "FAQPage",
                    "name": "MSSP questions",
                    "mainEntity": [
                        {
                            "@type": "Question",
                            "name": "Do you offer 24/7 monitoring?",
                            "acceptedAnswer": {"@type": "Answer", "text": "Yes."},
                        }
                    ],
                },
            ],
        ),
    ]
    chunks = [
        chunk(
            0,
            "Acme is a Managed Security Service Provider (MSSP). "
            "Our Security Operations Centre watches clients.",
            ["Welcome"],
            HOME,
        ),
        chunk(1, "The Security Operations Centre and the SIEM work together.", ["Welcome"], HOME),
        chunk(
            2, "Detection uses the SIEM and EDR agents.", ["Managed Security", "Detection"], MSSP
        ),
        chunk(
            3, "Response: we isolate hosts with EDR fast.", ["Managed Security", "Response"], MSSP
        ),
        chunk(4, "Q: Do you offer 24/7 monitoring?\nA: Yes.", ["Frequently asked questions"], MSSP),
    ]
    source = ConvertedSource(chunks=chunks, pages=pages, title="Acme | Home")
    return source, OntologyExtractor(OntologySettings(**settings)).extract(source)


def entity(graph: GraphDraft, key: str) -> Any:
    found = {e.key: e for e in graph.entities}
    assert key in found, sorted(found)
    return found[key]


def relations(graph: GraphDraft, method: RelationMethod) -> set[tuple[str, str, str]]:
    return {(r.subject, r.predicate, r.object) for r in graph.relations if r.method is method}


# ---------------------------------------------------------------- term heuristics


class TestTermFinder:
    TEXT = (
        "We are a Managed Security Service Provider (MSSP). Our Security Operations Centre "
        "(SOC) runs Managed Detection and Response (MDR) for ISO 27001 clients.\n"
        "MANAGED SECURITY ROCKS. Our APIs work. Detection\nOur Team Plan is great. OK then."
    )

    def test_capitalised_phrases_drop_leading_words_and_stay_on_one_line(self) -> None:
        found = TermFinder().phrases(self.TEXT)
        assert "Managed Security Service Provider" in found
        assert "Managed Detection and Response" in found
        assert "Team Plan" in found  # "Our" dropped
        assert not any("\n" in f or f.startswith("Detection Our") for f in found)

    def test_acronyms_skip_shouting_and_common_capitals(self) -> None:
        found = TermFinder().acronyms(self.TEXT)
        assert {"MSSP", "SOC", "MDR", "ISO", "API"} <= set(found)
        for not_acronym in ("MANAGED", "SECURITY", "ROCKS", "OK"):
            assert not_acronym not in found

    def test_definitions_keep_only_the_spelled_words(self) -> None:
        pairs = TermFinder().definitions(self.TEXT)
        assert ("Managed Security Service Provider", "MSSP") in pairs
        assert ("Security Operations Centre", "SOC") in pairs
        assert ("Managed Detection and Response", "MDR") in pairs

    @pytest.mark.parametrize(
        "text",
        ["", "all lower case words", "((((((", "A (B)", "x" * 100_000, "Ünïcödé Wörds (UW)"],
    )
    def test_odd_input_is_safe(self, text: str) -> None:
        finder = TermFinder()
        finder.phrases(text)
        finder.acronyms(text)
        assert all(len(a) >= 2 for _, a in finder.definitions(text))

    def test_mismatched_definition_is_ignored(self) -> None:
        assert TermFinder().definitions("Customer Success Team (XYZ) helps.") == []


# ---------------------------------------------------------------- builder


class TestGraphBuilder:
    def test_same_name_and_type_is_one_entity_and_aliases_merge(self) -> None:
        builder = GraphBuilder(NAMES, OntologySettings())
        a = builder.entity("Acme Security, Inc.", "organization", ["Acme"])
        b = builder.entity("ACME SECURITY", "organization", ["Acme Group"])
        assert a == b == "organization:acme security"
        assert builder.entities[a].aliases == ["acme", "acme group"]
        assert builder.find("Acme") == a

    def test_unusable_names_are_refused(self) -> None:
        builder = GraphBuilder(NAMES, OntologySettings())
        for name in ("", "  ", "the", "a", "12345", "!!!"):
            assert builder.entity(name, "term") is None

    def test_entity_relation_link_and_alias_caps(self) -> None:
        settings = OntologySettings(max_entities=2, max_relations=1, max_links=1, max_aliases=1)
        builder = GraphBuilder(NAMES, settings)
        a = builder.entity("Alpha One", "term", ["A1", "A2"])
        b = builder.entity("Bravo Two", "term")
        assert builder.entity("Charlie Three", "term") is None
        assert builder.entities[str(a)].aliases == ["a1"]
        builder.relate(a, "co_occurs_with", b, RelationMethod.COOCCURRENCE)
        builder.relate(a, "part_of", b, RelationMethod.HEADING)
        assert builder.link(HOME, MSSP, "x") and not builder.link(HOME, MSSP, "y")
        draft = builder.draft()
        # Stated facts win over co-occurrence when relations are cut.
        assert [r.method for r in draft.relations] == [RelationMethod.HEADING]
        assert len(draft.links) == 1

    def test_relations_to_self_or_unknown_entities_are_ignored(self) -> None:
        builder = GraphBuilder(NAMES, OntologySettings())
        a = builder.entity("Alpha One", "term")
        builder.relate(a, "related_to", a, RelationMethod.JSON_LD)
        builder.relate(a, "related_to", None, RelationMethod.JSON_LD)
        builder.relate(a, "related_to", "term:ghost", RelationMethod.JSON_LD)
        assert builder.draft().relations == []

    def test_co_occurrence_weight_grows_and_mentions_are_capped(self) -> None:
        builder = GraphBuilder(NAMES, OntologySettings(max_mentions_per_entity=2))
        a = builder.entity("Alpha One", "term")
        b = builder.entity("Bravo Two", "term")
        for ordinal in range(3):
            builder.relate(a, "co_occurs_with", b, RelationMethod.COOCCURRENCE, ordinal)
            builder.mention(a, ordinal, count=ordinal + 1)
        draft = builder.draft()
        assert draft.relations[0].weight == 3.0 and draft.relations[0].chunk_ordinal == 0
        assert entity(draft, str(a)).mentions == {1: 2, 2: 3}


# ---------------------------------------------------------------- extraction


class TestExtraction:
    def test_pages_and_anchor_aliases(self) -> None:
        _, graph = crawl()
        home = entity(graph, "page:acme")
        mssp = entity(graph, "page:managed security")
        assert home.page_url == HOME and mssp.page_url == MSSP
        assert home.mentions == {0: 1, 1: 1} and mssp.mentions == {2: 1, 3: 1, 4: 1}
        # The anchor names the target page; "Read more" says nothing and is no alias.
        assert "managed security mssp" in mssp.aliases
        assert "mssp" in mssp.aliases  # from the URL slug
        assert "read more" not in mssp.aliases
        assert ("page:acme", "links_to", "page:managed security") in relations(
            graph, RelationMethod.LINK
        )

    def test_only_same_site_links_are_kept_with_normalised_targets(self) -> None:
        _, graph = crawl()
        links = {(link.source_url, link.target_key, link.text) for link in graph.links}
        assert (HOME, MSSP, "Managed security (MSSP)") in links
        assert (HOME, MSSP, "Read more") in links  # fragment dropped
        assert (HOME, "https://acme.test/contact", "Contact") in links
        assert not any("elsewhere" in target for _, target, _ in links)

    def test_headings_form_a_part_of_tree(self) -> None:
        _, graph = crawl()
        tree = relations(graph, RelationMethod.HEADING)
        assert ("section:welcome", "part_of", "page:acme") in tree
        assert ("section:detection", "part_of", "page:managed security") in tree
        assert ("section:response", "part_of", "page:managed security") in tree
        # "Managed Security" heading is the page title again: no separate section.
        assert "section:managed security" not in {e.key for e in graph.entities}
        assert entity(graph, "section:detection").mentions == {2: 1}

    def test_heading_under_several_parents_is_generic(self) -> None:
        chunks = [
            chunk(0, "Alpha text here.", ["Product A", "Overview"]),
            chunk(1, "Bravo text here.", ["Product B", "Overview"]),
        ]
        graph = OntologyExtractor().extract(ConvertedSource(chunks=chunks, title="guide.md"))
        keys = {e.key for e in graph.entities}
        assert "section:overview" not in keys
        assert {"section:product a", "section:product b", "document:guide"} <= keys
        assert ("section:product a", "part_of", "document:guide") in relations(
            graph, RelationMethod.HEADING
        )

    def test_json_ld_entities_and_relations(self) -> None:
        _, graph = crawl()
        org = entity(graph, "organization:acme security")
        assert org.aliases == ["acme"]
        facts = relations(graph, RelationMethod.JSON_LD)
        # The nameless Offer is skipped over: the organisation offers the service.
        assert (
            "organization:acme security",
            "has_offer",
            "service:managed detection and response",
        ) in facts
        assert ("service:managed detection and response", "has_brand", "brand:acme shield") in (
            facts
        )
        assert (
            "page:managed security",
            "about",
            "question:do you offer 24 7 monitoring",
        ) in facts
        # FAQPage names the page itself; breadcrumbs chain pages in position order.
        assert "mssp questions" in entity(graph, "page:managed security").aliases
        assert ("page:managed security", "part_of", "page:acme") in facts
        assert "start" in entity(graph, "page:acme").aliases

    def test_terms_acronyms_and_mentions(self) -> None:
        _, graph = crawl()
        mssp = entity(graph, "term:managed security service provider")
        assert mssp.aliases == ["mssp"]
        assert entity(graph, "term:security operations centre").mentions == {0: 1, 1: 1}
        assert entity(graph, "term:siem").mentions == {1: 1, 2: 1}
        assert entity(graph, "term:edr").mentions == {2: 1, 3: 1}
        # The question is found in its FAQ chunk.
        assert entity(graph, "question:do you offer 24 7 monitoring").mentions == {4: 1}
        # One-word topics are not looked for in text ("Security" would be everywhere).
        assert not any(e.norm_name == "security" and e.mentions for e in graph.entities)

    def test_co_occurrence_is_weighted_by_shared_chunks(self) -> None:
        _, graph = crawl()
        weights = {
            (r.subject, r.object): r.weight
            for r in graph.relations
            if r.method is RelationMethod.COOCCURRENCE
        }
        assert weights[("term:security operations centre", "term:siem")] == 1.0
        assert weights[("term:edr", "term:siem")] == 1.0

    def test_a_term_in_one_chunk_only_is_not_an_entity(self) -> None:
        chunks = [
            chunk(0, "Alpha Bravo Charlie is mentioned once. Delta Echo twice.", []),
            chunk(1, "Delta Echo again, with plain words.", []),
        ]
        graph = OntologyExtractor().extract(ConvertedSource(chunks=chunks))
        keys = {e.key for e in graph.entities}
        assert "term:delta echo" in keys and "term:alpha bravo charlie" not in keys

    def test_ubiquitous_names_lose_their_text_mentions(self) -> None:
        chunks = [chunk(i, f"Acme Cloud does thing number {i} well.", []) for i in range(10)]
        chunks.append(chunk(10, "Rare Widget is here. A Rare Widget again.", []))
        chunks.append(chunk(11, "Rare Widget once more.", []))
        settings = OntologySettings(ubiquitous_share=0.5, ubiquitous_min_chunks=10)
        graph = OntologyExtractor(settings).extract(ConvertedSource(chunks=chunks))
        assert entity(graph, "term:acme cloud").mentions == {}
        assert entity(graph, "term:rare widget").mentions == {10: 2, 11: 1}

    def test_entity_cap_holds_for_a_term_flood(self) -> None:
        text = " ".join(f"Name{i} Thing{i}." for i in range(400))
        chunks = [chunk(0, text, []), chunk(1, text, [])]
        graph = OntologyExtractor(OntologySettings(max_entities=25)).extract(
            ConvertedSource(chunks=chunks)
        )
        assert len(graph.entities) == 25

    def test_disabled_and_empty_sources_give_an_empty_graph(self) -> None:
        source, _ = crawl()
        assert OntologyExtractor(OntologySettings(enabled=False)).extract(source) == GraphDraft()
        assert OntologyExtractor().extract(ConvertedSource()) == GraphDraft()

    def test_hostile_json_ld_does_not_break_extraction(self) -> None:
        nested: dict[str, Any] = {"@type": "Organization", "name": "Deep Org"}
        node = nested
        for i in range(50):
            child = {"@type": "Organization", "name": f"Level {i} Org"}
            node["subOrganization"] = child
            node = child
        page = PageMeta(
            url=HOME,
            title="Home page",
            json_ld=[
                nested,
                {"@type": ["Product", 3, None], "name": ["Gadget Pro", {"x": 1}], "brand": 7},
                {"@type": "BreadcrumbList", "itemListElement": "not a list"},
                {"@type": "Offer", "price": {"bad": True}},
                {"@type": None, "name": None},
                {"@type": "Thing", "name": "x" * 5000},
            ],
        )
        source = ConvertedSource(chunks=[chunk(0, "Gadget Pro text.", [], HOME)], pages=[page])
        graph = OntologyExtractor(OntologySettings(max_json_ld_depth=3)).extract(source)
        keys = {e.key for e in graph.entities}
        assert "product:gadget pro" in keys
        assert "organization:level 3 org" not in keys  # depth cap
        assert all(len(e.name) <= 200 for e in graph.entities)

    def test_mention_scanner_matches_whole_word_runs_only(self) -> None:
        builder = GraphBuilder(NAMES, OntologySettings())
        key = builder.entity("Cloud Backup", "term", ["CB"])
        found = MentionScanner(NAMES).scan(
            builder.entities,
            [(0, "Cloud backup, cloud BACKUP and CB."), (1, "Cloudy backups are not it."), (2, "")],
        )
        assert found == {0: {key: 3}}


# ---------------------------------------------------------------- model step


class FakeRelations(RelationExtractor):
    def __init__(self, facts: list[ExtractedRelation], fail_on: int | None = None) -> None:
        self.facts = facts
        self.fail_on = fail_on
        self.requests: list[RelationRequest] = []

    async def extract(self, request: RelationRequest) -> list[ExtractedRelation]:
        self.requests.append(request)
        if self.fail_on is not None and len(self.requests) == self.fail_on:
            raise RuntimeError("model down")
        return self.facts


class TestLlmRelations:
    FACT = ExtractedRelation(subject="SIEM", predicate="Feeds Alerts To", object="Analyst Desk")

    async def test_off_by_default_and_without_an_extractor(self) -> None:
        source, graph = crawl()
        source.graph = graph
        fake = FakeRelations([self.FACT])
        assert await LlmRelations(OntologyExtractor(), fake).apply(source) == 0
        on = LlmRelationSettings(enabled=True)
        assert await LlmRelations(OntologyExtractor(), None, on).apply(source) == 0
        assert fake.requests == [] and source.graph == graph

    async def test_adds_relations_within_caps_and_survives_failures(self) -> None:
        source, graph = crawl()
        source.graph = graph
        fake = FakeRelations([self.FACT, *[self.FACT] * 20], fail_on=1)
        settings = LlmRelationSettings(enabled=True, max_chunks=3, max_relations_per_chunk=2)
        added = await LlmRelations(OntologyExtractor(), fake, settings).apply(source)
        assert len(fake.requests) == 3 and added == 4
        # Known names are passed in, so the model can reuse them.
        assert any("SIEM" in r.known for r in fake.requests)
        llm = [r for r in source.graph.relations if r.method is RelationMethod.LLM]
        assert {(r.subject, r.predicate, r.object) for r in llm} == {
            ("term:siem", "feeds_alerts_to", "term:analyst desk")
        }

    async def test_input_cap_stops_early_with_a_warning(self) -> None:
        source, graph = crawl()
        source.graph = graph
        settings = LlmRelationSettings(enabled=True, max_input_chars=10)
        fake = FakeRelations([self.FACT])
        assert await LlmRelations(OntologyExtractor(), fake, settings).apply(source) == 0
        assert fake.requests == []
        assert any("input cap" in w for w in source.warnings)


# ---------------------------------------------------------------- processor hook


class BrokenOntology(OntologyExtractor):
    def extract(self, source: ConvertedSource) -> GraphDraft:
        raise RuntimeError("bug")


def small_site() -> Site:
    site = Site()
    site.add("example.com", "/robots.txt", "", "text/plain", status=404)
    org = {"@context": "https://schema.org", "@type": "Organization", "name": "Acme Security"}
    head = f'<script type="application/ld+json">{json.dumps(org)}</script>'
    site.add(
        "example.com",
        "/",
        f"<html><head><title>Home</title>{head}</head><body><main>"
        "<h1>Acme</h1><p>Acme Security protects small firms around the clock, every day.</p>"
        '<p>Read about <a href="/mdr">Managed detection</a> for details on what we do.</p>'
        "</main></body></html>",
    )
    site.add(
        "example.com",
        "/mdr",
        "<html><head><title>Managed detection | Acme</title></head><body><main>"
        "<h1>Managed detection</h1><h2>Triage</h2>"
        "<p>Analysts triage every alert within fifteen minutes and call you.</p>"
        "</main></body></html>",
    )
    return site


class TestProcessorBuildsTheGraph:
    @pytest.fixture(scope="class")
    def converter(self) -> SourceConverter:
        return SourceConverter()

    async def test_crawl_result_carries_its_graph(self, converter: SourceConverter) -> None:
        processor = SourceProcessor(
            converter=converter,
            chunker=KnowledgeChunker(counter=WordCounter()),
            crawler=small_site().crawler(FakeResolver()),
        )
        result = await processor.process_url(
            "https://example.com/", CrawlSettings(delay_s=0, crawl=True, max_depth=1)
        )
        keys = {e.key for e in result.graph.entities}
        assert {"page:home", "page:managed detection", "organization:acme security"} <= keys
        mdr = entity(result.graph, "page:managed detection")
        assert mdr.page_url == "https://example.com/mdr"
        assert ("section:triage", "part_of", "page:managed detection") in relations(
            result.graph, RelationMethod.HEADING
        )
        assert any(link.target_key == "https://example.com/mdr" for link in result.graph.links)

    async def test_a_failing_graph_never_fails_the_source(self, converter: SourceConverter) -> None:
        processor = SourceProcessor(
            converter=converter,
            chunker=KnowledgeChunker(counter=WordCounter()),
            crawler=small_site().crawler(FakeResolver()),
            ontology=BrokenOntology(),
        )
        result = await processor.process_url("https://example.com/", CrawlSettings(delay_s=0))
        assert result.chunks and result.graph == GraphDraft()
        assert any("knowledge graph" in w for w in result.warnings)


def test_relation_draft_round_trips_through_json() -> None:
    draft = GraphDraft(
        relations=[
            RelationDraft(subject="a:x", predicate="p", object="b:y", method=RelationMethod.LLM)
        ]
    )
    assert GraphDraft.model_validate_json(draft.model_dump_json()) == draft

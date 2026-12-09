# ruff: noqa: RUF012, RUF059
"""Knowledge sources, review queue, test sets and runs on the real stack."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from scb_api.admin import AdminAppFactory
from scb_core.bots import BotConfig, BotModels, BotView, ModelRef
from scb_core.db.enums import ItemState, MediaKind, SourceKind, SourceStatus, TestRunStatus
from scb_core.db.models import (
    ChunkImage,
    KnowledgeChunk,
    KnowledgeImage,
    KnowledgeSource,
    Media,
    StageUsage,
    TestRun,
)
from scb_core.testing import BotFactory
from sqlalchemy import func, select

from .conftest import RealHarness

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.7\n%%EOF"
PASSAGE = "Acme Shield encrypts all customer data at rest with AES-256 and rotates keys."
ANSWER = "Acme Shield encrypts all customer data at rest with AES-256."


async def seed_source(
    h: RealHarness,
    bot: BotView,
    *,
    chunks: int = 3,
    images: int = 1,
    status: SourceStatus = SourceStatus.NEEDS_REVIEW,
) -> tuple[UUID, list[UUID], list[UUID]]:
    """A source with held chunks and held images, as the worker would leave it."""
    async with h.database.session() as s:
        src = KnowledgeSource(
            bot_id=bot.id, kind=SourceKind.URL, origin="https://docs.test", status=status
        )
        s.add(src)
        await s.flush()
        made = [
            KnowledgeChunk(
                bot_id=bot.id,
                source_id=src.id,
                ordinal=i,
                text=f"chunk number {i} about widgets",
                state=ItemState.HELD,
                screen_reasons=["looks like a secret"] if i == 0 else [],
            )
            for i in range(chunks)
        ]
        s.add_all(made)
        imgs = []
        for i in range(images):
            media = Media(
                bot_id=bot.id,
                kind=MediaKind.KNOWLEDGE_IMAGE,
                path=f"images/{src.id}/{i}.png",
                mime="image/png",
                bytes=len(PNG),
                sha256="0" * 64,
            )
            s.add(media)
            await s.flush()
            img = KnowledgeImage(
                bot_id=bot.id,
                source_id=src.id,
                media_id=media.id,
                caption=f"fig {i}",
                ocr_text="ocr",
                state=ItemState.HELD,
            )
            s.add(img)
            imgs.append(img)
        await s.flush()
        if imgs and made:
            s.add(ChunkImage(chunk_id=made[0].id, image_id=imgs[0].id))
        await s.commit()
        return src.id, [c.id for c in made], [i.id for i in imgs]


class TestSources:
    async def test_file_upload_is_stored_and_queued(self, admin: RealHarness, bot: BotView) -> None:
        r = await admin.post(
            f"/bots/{bot.id}/sources/files",
            files=[("files", ("../guide.pdf", PDF, "application/pdf"))],
        )
        assert r.status_code == 202, r.text
        (item,) = r.json()["items"]
        assert (
            item["kind"] == "file"
            and item["filename"] == "guide.pdf"
            and item["status"] == "queued"
        )
        sid = UUID(item["id"])
        assert admin.queue.enqueued == [sid]
        stored = admin.settings.media_dir / "sources" / str(sid) / "original"
        assert stored.read_bytes() == PDF
        async with admin.database.session() as s:
            row = await s.get(KnowledgeSource, sid)
            assert row is not None
            media = await s.get(Media, UUID(row.settings["media_id"]))
        assert media is not None and media.kind is MediaKind.SOURCE_FILE
        assert row.settings == {"media_id": str(media.id)}
        assert (media.path, media.mime, media.bytes, media.bot_id) == (
            f"sources/{sid}/original",
            "application/pdf",
            len(PDF),
            bot.id,
        )

    async def test_url_and_crawl(self, admin: RealHarness, bot: BotView) -> None:
        one = (
            await admin.post(f"/bots/{bot.id}/sources/urls", json={"url": "https://docs.test/a"})
        ).json()
        crawl = (
            await admin.post(
                f"/bots/{bot.id}/sources/urls",
                json={"url": "https://docs.test", "crawl": {"max_depth": 2, "max_pages": 10}},
            )
        ).json()
        assert one["kind"] == "url" and crawl["kind"] == "crawl"
        assert crawl["settings"]["max_depth"] == 2 and crawl["settings"]["max_pages"] == 10
        assert admin.queue.enqueued == [UUID(one["id"]), UUID(crawl["id"])]
        assert (await admin.get(f"/bots/{bot.id}/sources")).json()["items"][0]["id"] == crawl["id"]

    async def test_unknown_bot(self, admin: RealHarness) -> None:
        r = await admin.post(f"/bots/{uuid4()}/sources/urls", json={"url": "https://docs.test"})
        assert r.status_code == 404
        r = await admin.post(
            f"/bots/{uuid4()}/sources/files", files=[("files", ("a.txt", b"x", "text/plain"))]
        )
        assert r.status_code == 404 and not admin.queue.enqueued

    async def test_reingest_and_delete(self, admin: RealHarness, bot: BotView) -> None:
        sid, chunk_ids, _ = await seed_source(admin, bot, status=SourceStatus.FAILED)
        async with admin.database.session() as s:
            (await s.get(KnowledgeSource, sid)).error = "boom"  # type: ignore[union-attr]
            await s.commit()
        r = await admin.post(f"/sources/{sid}/reingest")
        assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["error"] is None
        assert admin.queue.enqueued == [sid]
        counts = r.json()["counts"]
        assert counts["chunks"] == 3 and counts["held"] == 4 and counts["images"] == 1
        assert (await admin.delete(f"/sources/{sid}")).status_code == 204
        async with admin.database.session() as s:
            assert await s.scalar(select(func.count()).select_from(KnowledgeChunk)) == 0
            assert await s.scalar(select(func.count()).select_from(KnowledgeImage)) == 0
            assert await s.scalar(select(func.count()).select_from(Media)) == 0
        assert (await admin.get(f"/sources/{sid}")).status_code == 404
        assert (await admin.delete(f"/sources/{sid}")).status_code == 404

    async def test_deleting_a_file_source_removes_its_file(
        self, admin: RealHarness, bot: BotView
    ) -> None:
        item = (
            await admin.post(
                f"/bots/{bot.id}/sources/files",
                files=[("files", ("g.pdf", PDF, "application/pdf"))],
            )
        ).json()["items"][0]
        folder = admin.settings.media_dir / "sources" / item["id"]
        assert folder.exists()
        await admin.delete(f"/sources/{item['id']}")
        assert not folder.exists()
        async with admin.database.session() as s:
            assert await s.scalar(select(func.count()).select_from(Media)) == 0


class TestBrowserAndReview:
    async def test_chunk_filters(self, admin: RealHarness, bot: BotView) -> None:
        sid, chunk_ids, image_ids = await seed_source(admin, bot)
        everything = (await admin.get(f"/bots/{bot.id}/chunks")).json()["items"]
        assert [c["ordinal"] for c in everything] == [0, 1, 2]
        assert everything[0]["image_ids"] == [str(image_ids[0])] and everything[0]["screen_reasons"]
        assert len((await admin.get(f"/bots/{bot.id}/chunks?state=approved")).json()["items"]) == 0
        assert len((await admin.get(f"/bots/{bot.id}/chunks?q=NUMBER 2")).json()["items"]) == 1
        assert (await admin.get(f"/bots/{bot.id}/chunks?q=%25")).json()["items"] == []
        assert (
            len((await admin.get(f"/bots/{bot.id}/chunks?source_id={sid}&limit=2")).json()["items"])
            == 2
        )
        assert (await admin.get(f"/bots/{uuid4()}/chunks")).json()["items"] == []
        imgs = (await admin.get(f"/bots/{bot.id}/images?state=held")).json()["items"]
        assert (
            imgs[0]["url"] == f"/api/v1/images/{image_ids[0]}/file"
            and imgs[0]["caption"] == "fig 0"
        )

    async def test_image_file_is_served_locked_down(self, admin: RealHarness, bot: BotView) -> None:
        _, _, image_ids = await seed_source(admin, bot)
        async with admin.database.session() as s:
            media = await s.scalar(select(Media))
        await admin.services.knowledge._files.write(media.path, PNG)  # type: ignore[attr-defined,union-attr]
        r = await admin.get(f"/images/{image_ids[0]}/file")
        assert r.content == PNG and r.headers["content-type"] == "image/png"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert (await admin.get(f"/images/{uuid4()}/file")).status_code == 404

    async def test_image_with_a_missing_file_is_404(self, admin: RealHarness, bot: BotView) -> None:
        _, _, image_ids = await seed_source(admin, bot)
        assert (await admin.get(f"/images/{image_ids[0]}/file")).status_code == 404

    async def test_review_queue_and_bulk_decisions(self, admin: RealHarness, bot: BotView) -> None:
        sid, chunk_ids, image_ids = await seed_source(admin, bot)
        queue = (await admin.get(f"/bots/{bot.id}/review")).json()
        assert {i["type"] for i in queue["items"]} == {"chunk", "image"} and len(
            queue["items"]
        ) == 4
        only_images = (await admin.get(f"/bots/{bot.id}/review?type=image")).json()["items"]
        assert [i["type"] for i in only_images] == ["image"]
        page = (await admin.get(f"/bots/{bot.id}/review?limit=3")).json()
        assert len(page["items"]) == 3 and page["next_cursor"]
        stranger = uuid4()
        body = {
            "items": [
                {"type": "chunk", "id": str(chunk_ids[0])},
                {"type": "chunk", "id": str(chunk_ids[1])},
                {"type": "image", "id": str(image_ids[0])},
                {"type": "chunk", "id": str(stranger)},
            ],
            "action": "approve",
        }
        r = await admin.post(f"/bots/{bot.id}/review/decisions", json=body)
        assert r.json() == {"updated": 3, "missing": [str(stranger)]}
        assert (await admin.get(f"/sources/{sid}")).json()[
            "status"
        ] == "needs_review"  # one chunk still held
        r = await admin.post(
            f"/bots/{bot.id}/review/decisions",
            json={"items": [{"type": "chunk", "id": str(chunk_ids[2])}], "action": "exclude"},
        )
        assert r.json()["updated"] == 1
        assert (await admin.get(f"/sources/{sid}")).json()["status"] == "ready"
        assert (await admin.get(f"/bots/{bot.id}/review")).json()["items"] == []
        states = {
            c["ordinal"]: c["state"]
            for c in (await admin.get(f"/bots/{bot.id}/chunks")).json()["items"]
        }
        assert states == {0: "approved", 1: "approved", 2: "excluded"}

    async def test_decisions_cannot_touch_another_bots_items(
        self, admin: RealHarness, bot: BotView, bot_factory: BotFactory
    ) -> None:
        other = await bot_factory()
        _, chunk_ids, _ = await seed_source(admin, other)
        r = await admin.post(
            f"/bots/{bot.id}/review/decisions",
            json={"items": [{"type": "chunk", "id": str(chunk_ids[0])}], "action": "approve"},
        )
        assert r.json() == {"updated": 0, "missing": [str(chunk_ids[0])]}
        async with admin.database.session() as s:
            assert (await s.get(KnowledgeChunk, chunk_ids[0])).state is ItemState.HELD  # type: ignore[union-attr]

    async def test_single_item_state_changes(self, admin: RealHarness, bot: BotView) -> None:
        _, chunk_ids, image_ids = await seed_source(admin, bot)
        r = await admin.patch(f"/chunks/{chunk_ids[0]}", json={"state": "approved"})
        assert r.json()["state"] == "approved" and r.json()["image_ids"] == [str(image_ids[0])]
        assert (await admin.patch(f"/chunks/{chunk_ids[0]}", json={"state": "excluded"})).json()[
            "state"
        ] == "excluded"
        assert (await admin.patch(f"/images/{image_ids[0]}", json={"state": "approved"})).json()[
            "state"
        ] == "approved"
        for bad in ({"state": "deleted"}, {}, {"state": "approved", "x": 1}):
            assert (await admin.patch(f"/chunks/{chunk_ids[0]}", json=bad)).status_code == 422
        assert (
            await admin.patch(f"/chunks/{uuid4()}", json={"state": "approved"})
        ).status_code == 404
        assert (
            await admin.patch(f"/images/{uuid4()}", json={"state": "approved"})
        ).status_code == 404


class TestPreview:
    async def test_preview_is_the_bots_own_search_with_both_ranks(
        self, admin: RealHarness, bot: BotView, bot_factory: BotFactory
    ) -> None:
        seed = admin.seeder
        image = await seed.image(bot.id, caption="Widget diagram")
        held_image = await seed.image(bot.id, state=ItemState.HELD)
        target = await seed.chunk(
            bot.id, "Widgets are blue gadgets sold in packs of ten.", image_ids=[image, held_image]
        )
        await seed.chunk(bot.id, "Widgets secret internal notes.", state=ItemState.HELD)
        other = await bot_factory()
        await seed.chunk(other.id, "Widgets are blue gadgets sold in packs of ten.")
        r = await admin.post(
            f"/bots/{bot.id}/retrieval-preview", json={"question": "what are widgets?", "top_k": 4}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert [p["chunk"]["id"] for p in body["passages"]] == [str(target)]
        first = body["passages"][0]
        assert first["rank_vector"] == 1 and first["rank_text"] == 1 and first["score"] > 0
        assert [i["id"] for i in body["images"]] == [str(image)]
        assert body["images"][0]["caption"] == "Widget diagram"

    async def test_preview_falls_back_to_text_when_embedding_fails(
        self, admin: RealHarness, bot: BotView
    ) -> None:
        target = await admin.seeder.chunk(bot.id, "Refunds are possible within 30 days.")
        admin.embedding_model.fail = True
        body = (
            await admin.post(f"/bots/{bot.id}/retrieval-preview", json={"question": "refunds?"})
        ).json()
        assert [(p["chunk"]["id"], p["rank_vector"]) for p in body["passages"]] == [
            (str(target), None)
        ]

    @pytest.mark.parametrize(
        "question",
        ["'; DROP TABLE knowledge_chunks; --", "‮​", "!!! & | ! <-> :*", "x", "the of"],
    )
    async def test_hostile_or_empty_questions_find_nothing_safely(
        self, admin: RealHarness, bot: BotView, question: str
    ) -> None:
        await admin.seeder.chunk(bot.id, "Widgets are blue.")
        admin.embedding_model.fail = True  # text search only, so nothing matches by accident
        r = await admin.post(f"/bots/{bot.id}/retrieval-preview", json={"question": question})
        assert r.status_code == 200 and r.json()["passages"] == []

    async def test_preview_needs_a_bot_and_a_valid_question(
        self, admin: RealHarness, bot: BotView
    ) -> None:
        r = await admin.post(f"/bots/{uuid4()}/retrieval-preview", json={"question": "hi"})
        assert r.status_code == 404
        for body in ({"question": ""}, {"question": "x" * 501}, {"question": "a", "top_k": 0}):
            r = await admin.post(f"/bots/{bot.id}/retrieval-preview", json=body)
            assert r.status_code == 422


class TestLab:
    async def make_set(self, h: RealHarness, bot: BotView) -> str:
        r = await h.post(f"/bots/{bot.id}/test-sets", json={"name": "Smoke"})
        assert r.status_code == 201, r.text
        set_id: str = r.json()["id"]
        return set_id

    CASE = {"question": "What is X?", "expected": "answered", "must_mention": ["X"]}

    async def test_sets_and_cases(self, admin: RealHarness, bot: BotView) -> None:
        set_id = await self.make_set(admin, bot)
        case = await admin.post(
            f"/test-sets/{set_id}/cases",
            json={**self.CASE, "history": [{"role": "user", "text": "hi"}]},
        )
        assert case.status_code == 201, case.text
        assert case.json()["history"] == [{"role": "user", "text": "hi"}]
        sets = (await admin.get(f"/bots/{bot.id}/test-sets")).json()["items"]
        assert sets[0]["case_count"] == 1
        upd = await admin.patch(
            f"/test-cases/{case.json()['id']}",
            json={"expected": "refused", "must_not_mention": ["secret"]},
        )
        assert upd.json()["expected"] == "refused" and upd.json()["must_not_mention"] == ["secret"]
        assert upd.json()["question"] == "What is X?" and upd.json()["must_mention"] == ["X"]
        renamed = await admin.patch(f"/test-sets/{set_id}", json={"name": "Renamed"})
        assert renamed.json()["name"] == "Renamed" and renamed.json()["case_count"] == 1
        assert len((await admin.get(f"/test-sets/{set_id}/cases")).json()["items"]) == 1
        assert (await admin.delete(f"/test-cases/{case.json()['id']}")).status_code == 204
        assert (await admin.delete(f"/test-sets/{set_id}")).status_code == 204
        assert (await admin.get(f"/test-sets/{set_id}/cases")).status_code == 404

    async def test_unknown_ids(self, admin: RealHarness, bot: BotView) -> None:
        assert (
            await admin.post(f"/bots/{uuid4()}/test-sets", json={"name": "x"})
        ).status_code == 404
        assert (await admin.post(f"/test-sets/{uuid4()}/cases", json=self.CASE)).status_code == 404
        assert (
            await admin.patch(f"/test-cases/{uuid4()}", json={"question": "x"})
        ).status_code == 404
        assert (await admin.delete(f"/test-cases/{uuid4()}")).status_code == 404
        assert (await admin.patch(f"/test-sets/{uuid4()}", json={"name": "x"})).status_code == 404
        assert (await admin.post(f"/test-sets/{uuid4()}/runs", json={})).status_code == 404

    async def test_case_limit(self, admin: RealHarness, bot: BotView) -> None:
        set_id = await self.make_set(admin, bot)
        for _ in range(200):
            await admin.services.test_lab.create_case(
                UUID(set_id),
                __import__("scb_api.admin.schemas.lab", fromlist=["TestCaseIn"]).TestCaseIn(
                    **self.CASE
                ),
            )
        r = await admin.post(f"/test-sets/{set_id}/cases", json=self.CASE)
        assert r.status_code == 409

    async def answering_bot(self, h: RealHarness, bot_factory: BotFactory) -> BotView:
        """A bot whose saved models answer from one approved, captioned passage."""
        provider = await h.seeder.provider()
        ref = ModelRef(provider_id=provider, model_name="test-model")
        bot = await bot_factory(config=BotConfig(models=BotModels(answer=ref, judge=ref)))
        image = await h.seeder.image(bot.id, caption="Shield diagram")
        await h.seeder.chunk(bot.id, PASSAGE, image_ids=[image])
        h.script.answer = {
            "label": "answered",
            "language": "en",
            "answer": ANSWER,
            "cited_passage_ids": ["P1"],
            "image_ids": ["I1"],
        }
        return bot

    async def usage_rows(self, h: RealHarness) -> list[StageUsage]:
        async with h.database.session() as s:
            return list(await s.scalars(select(StageUsage).order_by(StageUsage.id)))

    async def test_run_executes_every_case_and_grades_it(
        self, admin: RealHarness, bot_factory: BotFactory
    ) -> None:
        bot = await self.answering_bot(admin, bot_factory)
        set_id = await self.make_set(admin, bot)
        empty = await admin.post(f"/test-sets/{set_id}/runs", json={})
        assert empty.status_code == 400  # nothing to run
        cases = [
            {"question": "How is data encrypted?", "expected": "answered", "must_mention": ["AES"]},
            {"question": "How is data encrypted?", "expected": "refused"},
            {"question": "hello!", "expected": "pleasantry"},
            {
                "question": "And at rest?",
                "expected": "answered",
                "must_not_mention": ["aes-256"],  # matched without regard to case
                "history": [
                    {"role": "user", "text": "Tell me about security"},
                    {"role": "assistant", "text": "Sure."},
                ],
            },
        ]
        for case in cases:
            assert (await admin.post(f"/test-sets/{set_id}/cases", json=case)).status_code == 201
        run = await admin.post(f"/test-sets/{set_id}/runs", json={})
        assert run.status_code == 202, run.text
        assert run.json()["status"] == "queued"
        run_id = UUID(run.json()["id"])
        await admin.executor.wait(run_id)

        light = (await admin.get(f"/test-runs/{run_id}?include_results=false")).json()
        assert light["status"] == "done" and light["results"] == []
        totals = light["totals"]
        assert (totals["cases"], totals["passed"], totals["failed"]) == (4, 2, 2)
        assert totals["input_tokens"] > 0 and totals["avg_input_tokens"] > 0
        assert Decimal(totals["cost_usd"]) > 0

        full = (await admin.get(f"/test-runs/{run_id}")).json()
        results = full["results"]
        assert [r["passed"] for r in results] == [True, False, True, False]
        assert [r["label"] for r in results] == ["answered", "answered", "pleasantry", "answered"]
        trace = results[0]["trace"]
        assert trace["reply"] == ANSWER and trace["language"] == "en"
        assert [i["caption"] for i in trace["images"]] == ["Shield diagram"]
        assert trace["searches"][0]["passages"][0]["text"].startswith("Acme Shield")
        assert trace["checks"] == {"grounding": "passed", "judge_verdict": None}
        assert {s["stage"] for s in trace["stages"]} == {"answer", "embed_query"}
        assert all(s["is_test"] for s in trace["stages"])
        assert results[2]["trace"]["stages"][0]["provider_kind"] == "none"

        rows = await self.usage_rows(admin)
        result_ids = {UUID(r["id"]) for r in results}
        assert rows and all(r.is_test and r.request_id is None for r in rows)
        assert {r.test_run_result_id for r in rows} == result_ids
        spend = admin.runtime.assembly.spend
        assert await spend.spent_today(bot, is_test=True) > 0
        assert await spend.spent_today(bot, is_test=False) == 0

        listing = (await admin.get(f"/test-runs?test_set_id={set_id}")).json()["items"]
        assert [r["id"] for r in listing] == [str(run_id)]
        assert (await admin.get(f"/test-runs?bot_id={uuid4()}")).json()["items"] == []

    async def test_run_stops_at_the_test_spend_cap(
        self, admin: RealHarness, bot_factory: BotFactory
    ) -> None:
        bot = await self.answering_bot(admin, bot_factory)
        set_id = await self.make_set(admin, bot)
        await admin.post(f"/test-sets/{set_id}/cases", json=self.CASE)
        await admin.patch("/settings", json={"test_spend_cap_usd": "0"})
        run_id = UUID((await admin.post(f"/test-sets/{set_id}/runs", json={})).json()["id"])
        await admin.executor.wait(run_id)
        done = (await admin.get(f"/test-runs/{run_id}")).json()
        assert done["status"] == "failed" and done["results"] == []
        assert admin.script.model.calls == 0

    async def test_a_bot_without_usable_models_answers_unavailable(
        self, admin: RealHarness, bot: BotView
    ) -> None:
        set_id = await self.make_set(admin, bot)
        await admin.post(f"/test-sets/{set_id}/cases", json=self.CASE)
        run_id = UUID((await admin.post(f"/test-sets/{set_id}/runs", json={})).json()["id"])
        await admin.executor.wait(run_id)
        done = (await admin.get(f"/test-runs/{run_id}")).json()
        assert done["status"] == "done"
        assert [(r["label"], r["passed"]) for r in done["results"]] == [("unavailable", False)]

    async def test_a_crash_inside_the_pipeline_fails_the_run(
        self, admin: RealHarness, bot_factory: BotFactory
    ) -> None:
        bot = await self.answering_bot(admin, bot_factory)
        set_id = await self.make_set(admin, bot)
        await admin.post(f"/test-sets/{set_id}/cases", json=self.CASE)

        class Exploding:
            async def respond(self, turn: object) -> object:
                raise RuntimeError("boom")

        admin.executor._runner._pipeline = Exploding()  # type: ignore[assignment]
        run_id = UUID((await admin.post(f"/test-sets/{set_id}/runs", json={})).json()["id"])
        await admin.executor.wait(run_id)
        assert (await admin.get(f"/test-runs/{run_id}")).json()["status"] == "failed"

    async def test_cancelled_runs_never_start(self, admin: RealHarness, bot: BotView) -> None:
        set_id = await self.make_set(admin, bot)
        await admin.post(f"/test-sets/{set_id}/cases", json=self.CASE)
        async with admin.database.session() as s:
            row = TestRun(test_set_id=UUID(set_id), bot_id=bot.id, overrides={}, totals={})
            s.add(row)
            await s.commit()
            run_id = row.id
        r = await admin.post(f"/test-runs/{run_id}/cancel")
        assert r.json()["status"] == "cancelled"
        await admin.executor.start(run_id)
        await admin.executor.wait(run_id)
        after = (await admin.get(f"/test-runs/{run_id}")).json()
        assert after["status"] == "cancelled" and after["results"] == []
        again = await admin.post(f"/test-runs/{run_id}/cancel")
        assert again.json()["status"] == "cancelled"
        assert (await admin.post(f"/test-runs/{uuid4()}/cancel")).status_code == 404
        assert (await admin.get(f"/test-runs/{uuid4()}")).status_code == 404

    async def test_cannot_cancel_a_finished_run(self, admin: RealHarness, bot: BotView) -> None:
        set_id = await self.make_set(admin, bot)
        await admin.post(f"/test-sets/{set_id}/cases", json=self.CASE)
        run_id = UUID((await admin.post(f"/test-sets/{set_id}/runs", json={})).json()["id"])
        await admin.executor.wait(run_id)
        assert (await admin.post(f"/test-runs/{run_id}/cancel")).json()["status"] == "done"
        async with admin.database.session() as s:
            assert (await s.get(TestRun, run_id)).status is TestRunStatus.COMPLETED  # type: ignore[union-attr]


class TestPlayground:
    MESSAGES = [{"role": "user", "text": "How is customer data encrypted?"}]

    async def test_run_returns_the_full_trace_and_stores_test_usage(
        self, admin: RealHarness, bot_factory: BotFactory
    ) -> None:
        bot = await TestLab().answering_bot(admin, bot_factory)
        r = await admin.post(
            "/playground/run", json={"bot_id": str(bot.id), "messages": self.MESSAGES}
        )
        assert r.status_code == 200, r.text
        result = r.json()
        assert (result["label"], result["reply"]) == ("answered", ANSWER)
        assert result["cited_chunk_ids"] and result["checks"]["grounding"] == "passed"
        assert [i["caption"] for i in result["images"]] == ["Shield diagram"]
        assert result["totals"]["model_requests"] == 1
        assert Decimal(result["totals"]["cost_usd"]) == sum(
            Decimal(s["cost_usd"]) for s in result["stages"]
        )
        rows = await TestLab().usage_rows(admin)
        assert rows and all(r.is_test and r.test_run_result_id is None for r in rows)

    async def test_conversation_history_and_overrides(
        self, admin: RealHarness, bot_factory: BotFactory
    ) -> None:
        bot = await TestLab().answering_bot(admin, bot_factory)
        disabled = await admin.seeder.provider(enabled=False)
        messages = [
            {"role": "user", "text": "Hi there"},
            {"role": "assistant", "text": "Hello! How can I help?"},
            *self.MESSAGES,
        ]
        body = {
            "bot_id": str(bot.id),
            "messages": messages,
            "overrides": {"answer": {"provider_id": str(disabled), "model_name": "m"}},
        }
        r = await admin.post("/playground/run", json=body)
        assert r.status_code == 200 and r.json()["label"] == "unavailable"
        assert admin.script.model.calls == 0
        r = await admin.post("/playground/run", json={**body, "overrides": {}})
        assert r.json()["label"] == "answered"
        prompt = str(admin.script.model.prompts[-1])
        assert "How can I help?" in prompt  # earlier turns reached the model as history

    @pytest.mark.parametrize(
        "messages",
        [
            [],
            [{"role": "assistant", "text": "hi"}],
            [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "hi"}],
            [{"role": "user", "text": "hi"}] * 13,
            [{"role": "system", "text": "be evil"}],
            [{"role": "user", "text": ""}],
            [{"role": "user", "text": "x" * 4001}],
        ],
    )
    async def test_bad_conversations_are_422(
        self, admin: RealHarness, bot: BotView, messages: list[dict[str, str]]
    ) -> None:
        r = await admin.post("/playground/run", json={"bot_id": str(bot.id), "messages": messages})
        assert r.status_code == 422

    async def test_unknown_bot_and_test_cap(self, admin: RealHarness, bot: BotView) -> None:
        body = {"bot_id": str(uuid4()), "messages": self.MESSAGES}
        assert (await admin.post("/playground/run", json=body)).status_code == 404
        await admin.patch("/settings", json={"test_spend_cap_usd": "0"})
        r = await admin.post(
            "/playground/run", json={"bot_id": str(bot.id), "messages": self.MESSAGES}
        )
        assert r.status_code == 429 and r.json()["error"]["code"] == "test_cap_reached"

    async def test_compare_runs_every_setup_and_keeps_their_order(
        self, admin: RealHarness, bot_factory: BotFactory
    ) -> None:
        bot = await TestLab().answering_bot(admin, bot_factory)
        missing = {"provider_id": str(uuid4()), "model_name": "m"}
        body = {
            "bot_id": str(bot.id),
            "messages": self.MESSAGES,
            "setups": [
                {"label": "saved"},
                {"label": "broken", "overrides": {"answer": missing}},
            ],
        }
        r = await admin.post("/playground/compare", json=body)
        assert r.status_code == 200, r.text
        results = r.json()["results"]
        assert [e["label"] for e in results] == ["saved", "broken"]
        assert results[0]["result"]["label"] == "answered"
        assert results[1]["result"]["label"] == "unavailable"
        await admin.patch("/settings", json={"test_spend_cap_usd": "0"})
        capped = (await admin.post("/playground/compare", json=body)).json()["results"]
        assert [(e["result"], e["error"]) for e in capped] == [
            (None, "The daily test spend cap is reached.")
        ] * 2
        too_many = {**body, "setups": [{"label": str(i)} for i in range(5)]}
        assert (await admin.post("/playground/compare", json=too_many)).status_code == 422


@pytest.mark.parametrize(
    "path", ["/bots", "/providers", "/settings", "/admins", "/bans", "/requests", "/overview"]
)
async def test_every_list_works_on_an_empty_install(admin: RealHarness, path: str) -> None:
    r = await admin.get(path)
    assert r.status_code == 200, r.text


async def test_the_app_still_builds_from_runtime(real: RealHarness) -> None:
    assert AdminAppFactory(real.runtime.config(), real.runtime.services()).build() is not None

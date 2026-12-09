# ruff: noqa: RUF012, RUF059
"""Knowledge sources, review queue, test sets and runs on the real stack."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from scb_api.admin import AdminAppFactory
from scb_api.admin.ports import RetrievedPassage
from scb_core.bots import BotView
from scb_core.db.enums import ItemState, MediaKind, SourceKind, SourceStatus, TestRunStatus
from scb_core.db.models import (
    ChunkImage,
    KnowledgeChunk,
    KnowledgeImage,
    KnowledgeSource,
    Media,
    TestRun,
    TestRunResult,
)
from scb_core.testing import BotFactory
from sqlalchemy import func, select

from .conftest import RealHarness

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.7\n%%EOF"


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
        assert (
            row.settings["stored_path"] == f"sources/{sid}/original"
            and row.settings["mime"] == "application/pdf"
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


class FakeRetrieval:
    def __init__(self) -> None:
        self.calls: list[tuple[UUID, str, int]] = []
        self.passages: list[RetrievedPassage] = []
        self.images: list[UUID] = []

    async def search(
        self, bot_id: UUID, question: str, top_k: int
    ) -> tuple[list[RetrievedPassage], list[UUID]]:
        self.calls.append((bot_id, question, top_k))
        return self.passages, self.images


class TestPreview:
    async def test_preview_joins_retrieval_with_stored_rows(
        self, admin: RealHarness, bot: BotView, bot_factory: BotFactory
    ) -> None:
        _, chunk_ids, image_ids = await seed_source(admin, bot)
        foreign_bot = await bot_factory()
        _, foreign_chunks, _ = await seed_source(admin, foreign_bot)
        fake = FakeRetrieval()
        fake.passages = [
            RetrievedPassage(chunk_ids[1], 0.9, 1, 2),
            RetrievedPassage(foreign_chunks[0], 0.8, 2, 1),  # must be ignored
            RetrievedPassage(uuid4(), 0.7, None, 3),
        ]
        fake.images = [image_ids[0]]
        admin.services.knowledge._retrieval = fake  # type: ignore[attr-defined]
        r = await admin.post(
            f"/bots/{bot.id}/retrieval-preview", json={"question": "what are widgets?", "top_k": 4}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert [p["chunk"]["id"] for p in body["passages"]] == [str(chunk_ids[1])]
        assert body["passages"][0]["score"] == 0.9 and body["passages"][0]["rank_vector"] == 1
        assert [i["id"] for i in body["images"]] == [str(image_ids[0])]
        assert fake.calls == [(bot.id, "what are widgets?", 4)]

    async def test_preview_needs_the_retrieval_layer_and_a_bot(
        self, admin: RealHarness, bot: BotView
    ) -> None:
        r = await admin.post(f"/bots/{bot.id}/retrieval-preview", json={"question": "hi"})
        assert r.status_code == 503
        r = await admin.post(f"/bots/{uuid4()}/retrieval-preview", json={"question": "hi"})
        assert r.status_code == 404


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

    async def test_run_lifecycle(self, admin: RealHarness, bot: BotView) -> None:
        set_id = await self.make_set(admin, bot)
        empty = await admin.post(f"/test-sets/{set_id}/runs", json={})
        assert empty.status_code == 400  # nothing to run
        await admin.post(f"/test-sets/{set_id}/cases", json=self.CASE)
        run = await admin.post(f"/test-sets/{set_id}/runs", json={})
        assert run.status_code == 202, run.text
        run_id = UUID(run.json()["id"])
        assert run.json()["status"] == "queued" and admin.executor.started == [run_id]
        # The pipeline would now fill in results; do it here.
        async with admin.database.session() as s:
            row = await s.get(TestRun, run_id)
            row.status = TestRunStatus.COMPLETED  # type: ignore[union-attr]
            row.totals = {"cases": 1, "passed": 1, "failed": 0, "cost_usd": "0.0123"}  # type: ignore[union-attr]
            s.add(
                TestRunResult(
                    test_run_id=run_id,
                    question="What is X?",
                    reply="X is x",
                    label="answered",
                    passed=True,
                    trace={},
                )
            )
            await s.commit()
        light = (await admin.get(f"/test-runs/{run_id}?include_results=false")).json()
        assert (
            light["status"] == "done" and light["results"] == [] and light["totals"]["passed"] == 1
        )
        assert light["totals"]["cost_usd"] == "0.0123"
        full = (await admin.get(f"/test-runs/{run_id}")).json()
        assert [r["question"] for r in full["results"]] == ["What is X?"] and full["results"][0][
            "trace"
        ] is None
        listing = (await admin.get(f"/test-runs?test_set_id={set_id}")).json()["items"]
        assert [r["id"] for r in listing] == [str(run_id)]
        assert (await admin.get(f"/test-runs?bot_id={uuid4()}")).json()["items"] == []

    async def test_cancel(self, admin: RealHarness, bot: BotView) -> None:
        set_id = await self.make_set(admin, bot)
        await admin.post(f"/test-sets/{set_id}/cases", json=self.CASE)
        run_id = (await admin.post(f"/test-sets/{set_id}/runs", json={})).json()["id"]
        r = await admin.post(f"/test-runs/{run_id}/cancel")
        assert r.json()["status"] == "cancelled" and admin.executor.cancelled == [UUID(run_id)]
        again = await admin.post(f"/test-runs/{run_id}/cancel")
        assert again.json()["status"] == "cancelled"
        assert (await admin.post(f"/test-runs/{uuid4()}/cancel")).status_code == 404
        assert (await admin.get(f"/test-runs/{uuid4()}")).status_code == 404

    async def test_cannot_cancel_a_finished_run(self, admin: RealHarness, bot: BotView) -> None:
        set_id = await self.make_set(admin, bot)
        await admin.post(f"/test-sets/{set_id}/cases", json=self.CASE)
        run_id = UUID((await admin.post(f"/test-sets/{set_id}/runs", json={})).json()["id"])
        async with admin.database.session() as s:
            (await s.get(TestRun, run_id)).status = TestRunStatus.COMPLETED  # type: ignore[union-attr]
            await s.commit()
        assert (await admin.post(f"/test-runs/{run_id}/cancel")).json()["status"] == "done"

    async def test_playground_needs_the_pipeline(self, admin: RealHarness, bot: BotView) -> None:
        body = {"bot_id": str(bot.id), "messages": [{"role": "user", "text": "hi"}]}
        assert (await admin.post("/playground/run", json=body)).status_code == 503
        compare = {**body, "setups": [{"label": "a"}]}
        assert (await admin.post("/playground/compare", json=compare)).status_code == 503


@pytest.mark.parametrize(
    "path", ["/bots", "/providers", "/settings", "/admins", "/bans", "/requests", "/overview"]
)
async def test_every_list_works_on_an_empty_install(admin: RealHarness, path: str) -> None:
    r = await admin.get(path)
    assert r.status_code == 200, r.text


async def test_the_app_still_builds_from_runtime(real: RealHarness) -> None:
    assert AdminAppFactory(real.runtime.config(), real.runtime.services()).build() is not None

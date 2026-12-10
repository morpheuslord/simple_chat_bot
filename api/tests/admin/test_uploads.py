"""Upload limits, type checks and signature spoofing."""

from __future__ import annotations

import dataclasses
import hashlib
import io
import tempfile
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import UploadFile
from scb_api.admin.errors import BadRequest, PayloadTooLarge, UnsupportedMedia
from scb_api.admin.security.limits import BodyLimitMiddleware
from scb_api.admin.security.uploads import (
    GB,
    KNOWLEDGE_POLICY,
    MAX_REQUEST_BYTES,
    MB,
    MEDIA_POLICY,
    UploadPolicy,
    UploadValidator,
)
from scb_api.admin.services.bots import MediaFiles
from starlette.types import Message, Receive, Scope, Send

from .conftest import Harness


def staged_leftovers(h: Harness) -> list[str]:
    """Anything still sitting in the staging folder after a request."""
    staging = h.media_dir / UploadValidator.STAGING_DIR
    return sorted(p.name for p in staging.iterdir()) if staging.exists() else []


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 32
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF"
TIFF_LE = b"II*\x00" + b"\x00" * 32
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def ooxml(part: str, extra: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr(part, "<x/>")
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def files(*items: tuple[str, bytes, str]) -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", (name, data, ctype)) for name, data, ctype in items]


@pytest.fixture
async def bot_id(signed_in: Harness) -> str:
    created: str = (await signed_in.post("/bots", json={"name": "b"})).json()["id"]
    return created


class TestKnowledgeFiles:
    @pytest.mark.parametrize(
        "name,data",
        [
            ("guide.pdf", PDF),
            ("shot.png", PNG),
            ("photo.JPG", JPEG),
            ("photo.jpeg", JPEG),
            ("pic.webp", WEBP),
            ("scan.tiff", TIFF_LE),
            ("scan.tif", b"MM\x00*" + b"\x00" * 16),
            ("notes.txt", "plain text é ü".encode()),
            ("readme.md", b"# Title\n\nBody"),
            ("table.csv", b"a,b\n1,2\n"),
            ("page.html", b"<html><body>hi</body></html>"),
            ("bom.txt", b"\xef\xbb\xbfhello"),
            ("doc.docx", ooxml("word/document.xml")),
            ("deck.pptx", ooxml("ppt/presentation.xml")),
            ("sheet.xlsx", ooxml("xl/workbook.xml")),
        ],
    )
    async def test_valid_files_are_accepted(
        self, signed_in: Harness, bot_id: str, name: str, data: bytes
    ) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files((name, data, "application/octet-stream"))
        )
        assert r.status_code == 202, r.text
        assert r.json()["items"][0]["status"] == "queued"
        stored = signed_in.knowledge.files[-1]
        assert stored[3] == data

    @pytest.mark.parametrize(
        "name,data",
        [
            ("fake.pdf", PNG),
            ("fake.png", PDF),
            ("fake.png", SVG),
            ("fake.jpg", PNG),
            ("fake.webp", PNG),
            ("fake.tiff", PNG),
            ("fake.docx", PDF),
            ("fake.docx", ooxml("ppt/presentation.xml")),
            ("fake.xlsx", ooxml("word/document.xml")),
            ("fake.docx", b"PK\x03\x04 not really a zip"),
            ("fake.txt", b"MZ\x90\x00 this is an exe"),
            ("fake.txt", b"\x7fELF\x02\x01\x01"),
            ("fake.txt", b"#!/bin/sh\nrm -rf /"),
            ("fake.txt", b"hello\x00world"),
            ("fake.txt", b"\xff\xfe\xfa invalid utf8 \xc3\x28"),
            ("fake.csv", PNG),
            ("fake.html", PDF),
        ],
    )
    async def test_content_must_match_the_extension(
        self, signed_in: Harness, bot_id: str, name: str, data: bytes
    ) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files((name, data, "image/png"))
        )
        assert r.status_code == 415, r.text
        assert r.json()["error"]["code"] == "unsupported_media_type"
        assert not signed_in.knowledge.files

    @pytest.mark.parametrize(
        "name",
        [
            "logo.svg",
            "run.exe",
            "a.sh",
            "a.php",
            "a.js",
            "noext",
            ".pdf.",
            "a.pdf.exe",
            "a.PDF.",
            "a.zip",
            "a.tar.gz",
            "",
            "x.svgz",
            "a.html.exe",
        ],
    )
    async def test_disallowed_names(self, signed_in: Harness, bot_id: str, name: str) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files((name or "x", PNG, "image/png"))
        )
        assert r.status_code == 415, (name, r.text)

    async def test_the_claimed_content_type_is_ignored(
        self, signed_in: Harness, bot_id: str
    ) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files(("a.pdf", PDF, "text/html"))
        )
        assert r.status_code == 202
        assert signed_in.knowledge.files[-1][2] == "application/pdf"

    async def test_path_tricks_in_filename_are_flattened(
        self, signed_in: Harness, bot_id: str
    ) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files",
            files=files(
                ("../../etc/passwd.txt", b"hello", "text/plain"),
                ("C:\\dir\\evil.txt", b"hi", "text/plain"),
            ),
        )
        assert r.status_code == 202
        assert [f[1] for f in signed_in.knowledge.files] == ["passwd.txt", "evil.txt"]

    async def test_empty_file(self, signed_in: Harness, bot_id: str) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files(("a.txt", b"", "text/plain"))
        )
        assert r.status_code == 400

    async def test_exactly_at_the_limit_and_just_over(
        self, signed_in: Harness, bot_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The real cap is 1 GB; a 2 MB stand-in exercises the same code without
        # moving a gigabyte through the test client.
        small = dataclasses.replace(KNOWLEDGE_POLICY, max_bytes=2 * MB)
        monkeypatch.setattr("scb_api.admin.routes.knowledge.KNOWLEDGE_POLICY", small)
        ok = PDF + b"0" * (2 * MB - len(PDF))
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files(("big.pdf", ok, "application/pdf"))
        )
        assert r.status_code == 202
        over = ok + b"0"
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files(("big.pdf", over, "application/pdf"))
        )
        assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
        assert "2 MB" in r.json()["error"]["message"]
        assert len(signed_in.knowledge.files) == 1
        assert staged_leftovers(signed_in) == []

    def test_knowledge_cap_is_one_gigabyte(self) -> None:
        assert KNOWLEDGE_POLICY.max_bytes == GB
        assert KNOWLEDGE_POLICY.size_label == "1 GB"
        assert MEDIA_POLICY.size_label == "1 MB"
        # One request carries at most 1 GB of files plus multipart framing.
        assert MAX_REQUEST_BYTES == GB + MB

    async def test_size_and_hash_come_from_the_streamed_copy(
        self, signed_in: Harness, bot_id: str
    ) -> None:
        data = b"line\n" * 300_000  # about 1.4 MB, so it spans several chunks
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files(("big.txt", data, "text/plain"))
        )
        assert r.status_code == 202
        staged = signed_in.knowledge.staged[-1]
        assert staged.size == len(data)
        assert staged.sha256 == hashlib.sha256(data).hexdigest()
        assert signed_in.knowledge.files[-1][3] == data
        assert staged_leftovers(signed_in) == []

    @pytest.mark.parametrize(
        ("name", "data", "status"),
        [
            # A NUL byte past the first chunk still marks the file as binary.
            ("late-nul.txt", b"a" * (MB + 10) + b"\x00tail", 415),
            # Invalid UTF-8 at the very end is still caught.
            ("late-bad.md", b"a" * (2 * MB) + b"\xff", 415),
            # A two-byte character split across the chunk boundary is fine.
            ("split.txt", b"a" * (MB - 1) + "é".encode() + b"z", 202),
            # A BOM followed by plenty of text is fine.
            ("bom.csv", b"\xef\xbb\xbf" + b"a,b\n" * 400_000, 202),
        ],
    )
    async def test_text_checks_cover_the_whole_file(
        self, signed_in: Harness, bot_id: str, name: str, data: bytes, status: int
    ) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files((name, data, "text/plain"))
        )
        assert r.status_code == status
        assert staged_leftovers(signed_in) == []

    @pytest.mark.parametrize(
        "batch",
        [
            [("a.txt", b"fine"), ("b.txt", b"")],  # empty
            [("a.txt", b"fine"), ("b.pdf", PNG)],  # wrong signature
            [("a.txt", b"fine"), ("b.exe", b"MZ")],  # refused type
            [("a.txt", b"fine"), ("b.txt", b"\x00\x01")],  # binary text
        ],
    )
    async def test_a_refused_batch_leaves_nothing_staged(
        self, signed_in: Harness, bot_id: str, batch: list[tuple[str, bytes]]
    ) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files",
            files=files(*[(n, d, "text/plain") for n, d in batch]),
        )
        assert r.status_code in (400, 415)
        assert not signed_in.knowledge.files
        assert staged_leftovers(signed_in) == []

    async def test_one_bad_file_rejects_the_batch(self, signed_in: Harness, bot_id: str) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files",
            files=files(("good.txt", b"fine", "text/plain"), ("bad.pdf", PNG, "application/pdf")),
        )
        assert r.status_code == 415
        assert not signed_in.knowledge.files

    async def test_file_count_limits(self, signed_in: Harness, bot_id: str) -> None:
        many = files(*[(f"f{i}.txt", b"x", "text/plain") for i in range(11)])
        assert (
            await signed_in.post(f"/bots/{bot_id}/sources/files", files=many)
        ).status_code == 400
        none = await signed_in.post(
            f"/bots/{bot_id}/sources/files",
            data={"x": "y"},
            files=[("other", ("a.txt", b"x", "text/plain"))],
        )
        assert none.status_code == 422
        ten = files(*[(f"f{i}.txt", b"x", "text/plain") for i in range(10)])
        assert (await signed_in.post(f"/bots/{bot_id}/sources/files", files=ten)).status_code == 202

    async def test_zip_bomb_is_refused(self, signed_in: Harness, bot_id: str) -> None:
        bomb = ooxml("word/document.xml", {"big.bin": b"\x00" * (60 * MB)})
        assert len(bomb) < 1 * MB
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files(("bomb.docx", bomb, "application/zip"))
        )
        assert r.status_code == 415

    async def test_needs_auth_and_csrf(self, harness: Harness) -> None:
        r = await harness.client.post(  # type: ignore[union-attr]
            f"/api/v1/bots/{uuid4()}/sources/files", files=files(("a.txt", b"x", "text/plain"))
        )
        assert r.status_code == 401


class TestLogos:
    async def test_valid_logo(self, signed_in: Harness, bot_id: str) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/media",
            data={"kind": "logo"},
            files={"file": ("logo.png", PNG, "image/png")},
        )
        assert r.status_code == 201
        assert r.json()["url"].startswith("/api/v1/media/")
        assert signed_in.bots.media[0][1:3] == ("logo", "image/png")

    @pytest.mark.parametrize(
        "name,data",
        [
            ("logo.svg", SVG),
            ("logo.png", SVG),
            ("logo.pdf", PDF),
            ("logo.png", PDF),
            ("logo.gif", b"GIF89a...."),
        ],
    )
    async def test_only_real_raster_images(
        self, signed_in: Harness, bot_id: str, name: str, data: bytes
    ) -> None:
        r = await signed_in.post(
            f"/bots/{bot_id}/media",
            data={"kind": "logo"},
            files={"file": (name, data, "image/png")},
        )
        assert r.status_code == 415
        assert not signed_in.bots.media

    async def test_one_megabyte_cap(self, signed_in: Harness, bot_id: str) -> None:
        ok = PNG + b"0" * (1 * MB - len(PNG))
        assert (
            await signed_in.post(
                f"/bots/{bot_id}/media",
                data={"kind": "logo"},
                files={"file": ("a.png", ok, "image/png")},
            )
        ).status_code == 201
        r = await signed_in.post(
            f"/bots/{bot_id}/media",
            data={"kind": "logo"},
            files={"file": ("a.png", ok + b"0", "image/png")},
        )
        assert r.status_code == 413

    async def test_bad_kind_and_missing_parts(self, signed_in: Harness, bot_id: str) -> None:
        f = {"file": ("a.png", PNG, "image/png")}
        assert (
            await signed_in.post(f"/bots/{bot_id}/media", data={"kind": "favicon"}, files=f)
        ).status_code == 422
        assert (await signed_in.post(f"/bots/{bot_id}/media", files=f)).status_code == 422
        assert (
            await signed_in.post(f"/bots/{bot_id}/media", data={"kind": "logo"})
        ).status_code == 422

    async def test_unknown_bot(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            f"/bots/{uuid4()}/media",
            data={"kind": "logo"},
            files={"file": ("a.png", PNG, "image/png")},
        )
        assert r.status_code == 404


class TestBodyLimit:
    """The middleware on its own, with small limits so the tests stay quick."""

    async def run(
        self, body_chunks: list[bytes], headers: list[tuple[bytes, bytes]], limit: int = 10
    ) -> list[Message]:
        calls: list[Message] = []

        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            while True:
                msg = await receive()
                if not msg.get("more_body"):
                    break
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        mw = BodyLimitMiddleware(app, json_limit=limit, upload_limit=limit * 10)
        queue = [
            {"type": "http.request", "body": c, "more_body": i < len(body_chunks) - 1}
            for i, c in enumerate(body_chunks)
        ]

        async def receive() -> Message:
            return queue.pop(0)

        async def send(m: Message) -> None:
            calls.append(m)

        await mw({"type": "http", "headers": headers, "method": "POST", "path": "/"}, receive, send)
        return calls

    async def test_declared_length_too_big(self) -> None:
        calls = await self.run([b"x"], [(b"content-length", b"999")])
        assert calls[0]["status"] == 413

    async def test_streamed_body_without_length_is_cut_off(self) -> None:
        calls = await self.run([b"x" * 6, b"x" * 6], [])
        assert calls[0]["status"] == 413

    async def test_lying_content_length_is_cut_off(self) -> None:
        calls = await self.run([b"x" * 20], [(b"content-length", b"3")])
        assert calls[0]["status"] == 413

    async def test_garbage_content_length(self) -> None:
        calls = await self.run([b"x"], [(b"content-length", b"-5")])
        assert calls[0]["status"] == 413

    async def test_multipart_gets_the_larger_cap(self) -> None:
        calls = await self.run([b"x" * 50], [(b"content-type", b"multipart/form-data; boundary=x")])
        assert calls[0]["status"] == 200

    async def test_small_body_passes(self) -> None:
        calls = await self.run([b"x" * 5], [])
        assert calls[0]["status"] == 200


class TestStaging:
    """The validator and media store on their own, without the HTTP layer."""

    TINY = UploadPolicy("tiny", 10, {"txt": "text/plain"})

    @staticmethod
    def upload(name: str, data: bytes) -> UploadFile:
        return UploadFile(file=io.BytesIO(data), filename=name)

    async def test_checked_file_is_staged_then_removed(self, tmp_path: Path) -> None:
        validator = UploadValidator(tmp_path / ".staging")
        async with validator.stage(self.upload("a.txt", b"hello"), self.TINY) as checked:
            assert checked.path.parent == tmp_path / ".staging"
            assert checked.path.read_bytes() == b"hello"
            assert (checked.filename, checked.ext, checked.mime) == ("a.txt", "txt", "text/plain")
            assert await checked.read() == b"hello"
        assert not checked.path.exists()

    async def test_an_error_in_the_caller_still_cleans_up(self, tmp_path: Path) -> None:
        validator = UploadValidator(tmp_path / ".staging")
        with pytest.raises(RuntimeError):
            async with validator.stage(self.upload("a.txt", b"hello"), self.TINY) as checked:
                raise RuntimeError("database fell over")
        assert not checked.path.exists()

    @pytest.mark.parametrize(
        ("name", "data", "error"),
        [
            ("a.txt", b"x" * 11, PayloadTooLarge),
            ("a.txt", b"", BadRequest),
            ("a.pdf", b"x", UnsupportedMedia),
            ("no-extension", b"x", UnsupportedMedia),
            ("", b"x", UnsupportedMedia),
            ("a.txt", b"\x7fELF", UnsupportedMedia),
        ],
    )
    async def test_refusals_leave_no_file(
        self, tmp_path: Path, name: str, data: bytes, error: type[Exception]
    ) -> None:
        staging = tmp_path / ".staging"
        with pytest.raises(error):
            async with UploadValidator(staging).stage(self.upload(name, data), self.TINY):
                pytest.fail("a refused upload must not be yielded")
        assert not staging.exists() or list(staging.iterdir()) == []

    async def test_too_large_message_names_the_cap(self, tmp_path: Path) -> None:
        policy = UploadPolicy("t", 2 * MB, {"txt": "text/plain"})
        with pytest.raises(PayloadTooLarge, match="at most 2 MB"):
            async with UploadValidator(tmp_path).stage(
                self.upload("a.txt", b"x" * (2 * MB + 1)), policy
            ):
                pass

    @pytest.mark.parametrize(
        ("max_bytes", "label"),
        [
            (GB, "1 GB"),
            (3 * GB, "3 GB"),
            (GB + MB, "1025 MB"),
            (25 * MB, "25 MB"),
            (MB, "1 MB"),
            (512 * 1024, "512 KB"),
            (10, "10 bytes"),
        ],
    )
    def test_size_labels(self, max_bytes: int, label: str) -> None:
        assert UploadPolicy("p", max_bytes, {}).size_label == label

    def test_prepare_creates_staging_and_leaves_the_global_temp_dir_alone(
        self, tmp_path: Path
    ) -> None:
        before = tempfile.gettempdir()
        staging = tmp_path / "media" / ".staging"
        UploadValidator(staging).prepare()
        assert staging.is_dir()
        # Changing it would leak into every later tempfile user in the process.
        assert tempfile.gettempdir() == before
        assert not tempfile.gettempdir().startswith(str(tmp_path))
        # Running it twice is harmless.
        UploadValidator(staging).prepare()

    async def test_adopt_moves_a_staged_file_into_place(self, tmp_path: Path) -> None:
        media = MediaFiles(tmp_path)
        staged = tmp_path / ".staging" / "x.part"
        staged.parent.mkdir()
        staged.write_bytes(b"data")
        await media.adopt(staged, "sources/abc/original")
        assert not staged.exists()
        assert (tmp_path / "sources" / "abc" / "original").read_bytes() == b"data"

    async def test_adopt_refuses_paths_outside_media(self, tmp_path: Path) -> None:
        media = MediaFiles(tmp_path / "media")
        staged = tmp_path / "x.part"
        staged.write_bytes(b"data")
        with pytest.raises(ValueError, match="escapes"):
            await media.adopt(staged, "../outside")
        assert staged.exists()

    async def test_adopt_of_a_missing_file_fails_loudly(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            await MediaFiles(tmp_path).adopt(tmp_path / "gone.part", "sources/a/original")

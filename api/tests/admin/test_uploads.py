"""Upload limits, type checks and signature spoofing."""

from __future__ import annotations

import io
import zipfile
from uuid import uuid4

import pytest
from scb_api.admin.security.limits import BodyLimitMiddleware
from scb_api.admin.security.uploads import MB
from starlette.types import Message, Receive, Scope, Send

from .conftest import Harness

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
        self, signed_in: Harness, bot_id: str
    ) -> None:
        ok = PDF + b"0" * (25 * MB - len(PDF))
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files(("big.pdf", ok, "application/pdf"))
        )
        assert r.status_code == 202
        over = ok + b"0"
        r = await signed_in.post(
            f"/bots/{bot_id}/sources/files", files=files(("big.pdf", over, "application/pdf"))
        )
        assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
        assert len(signed_in.knowledge.files) == 1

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

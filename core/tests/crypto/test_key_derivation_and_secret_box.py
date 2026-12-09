import pytest
from scb_core.crypto import DecryptionError, KeyDerivation, SecretBox
from scb_core.settings import AppSettings

MASTER = bytes(range(32))


class TestKeyDerivation:
    def test_same_label_gives_same_key(self) -> None:
        assert KeyDerivation(MASTER).derive("a") == KeyDerivation(MASTER).derive("a")

    def test_labels_are_independent(self) -> None:
        keys = KeyDerivation(MASTER)
        assert keys.derive("scb/one") != keys.derive("scb/two")
        assert keys.derive("scb/one") != keys.derive("scb/One")

    def test_master_keys_are_independent(self) -> None:
        other = bytes(reversed(MASTER))
        assert KeyDerivation(MASTER).derive("x") != KeyDerivation(other).derive("x")

    def test_length(self) -> None:
        keys = KeyDerivation(MASTER)
        assert len(keys.derive("x")) == 32
        assert len(keys.derive("x", 64)) == 64
        assert len(keys.derive("x", 16)) == 16

    def test_known_answer(self) -> None:
        # Matches a hand-rolled RFC 5869 HKDF with our salt, so the scheme cannot drift.
        assert KeyDerivation(MASTER).derive("scb/secret-box/v1").hex() == (
            "dc79e939379a6bd3c55f8aaca386b5d35d835d3cab3a1695e7f326ee1b26a7e2"
        )

    def test_from_settings(self, settings: AppSettings) -> None:
        assert KeyDerivation.from_settings(settings).derive("x") == KeyDerivation(
            settings.master_key
        ).derive("x")

    @pytest.mark.parametrize("master", [b"", b"x" * 31, b"x" * 33, "x" * 32, None])
    def test_rejects_bad_master_keys(self, master: object) -> None:
        with pytest.raises(ValueError):
            KeyDerivation(master)  # type: ignore[arg-type]

    @pytest.mark.parametrize("label", ["", " ", "has space", "tab\t", "é", "x" * 129, None, b"x"])
    def test_rejects_bad_labels(self, label: object) -> None:
        with pytest.raises(ValueError):
            KeyDerivation(MASTER).derive(label)  # type: ignore[arg-type]

    @pytest.mark.parametrize("length", [0, -1, 15, 1025, 10**9])
    def test_rejects_bad_lengths(self, length: int) -> None:
        with pytest.raises(ValueError):
            KeyDerivation(MASTER).derive("x", length)

    def test_repr_hides_the_key(self) -> None:
        assert MASTER.hex() not in repr(KeyDerivation(MASTER))
        assert str(MASTER) not in repr(KeyDerivation(MASTER))


@pytest.fixture
def box() -> SecretBox:
    return SecretBox.from_key_derivation(KeyDerivation(MASTER))


class TestSecretBox:
    @pytest.mark.parametrize("plaintext", [b"", b"x", b"api-key-123", bytes(range(256)) * 4096])
    def test_round_trip(self, box: SecretBox, plaintext: bytes) -> None:
        assert box.open(box.seal(plaintext)) == plaintext

    def test_layout_is_versioned(self, box: SecretBox) -> None:
        sealed = box.seal(b"abc")
        assert sealed[0] == 1
        assert len(sealed) == 1 + 12 + 3 + 16

    def test_nonces_are_random(self, box: SecretBox) -> None:
        sealed = {box.seal(b"same") for _ in range(50)}
        assert len(sealed) == 50
        assert len({value[1:13] for value in sealed}) == 50

    def test_ciphertext_hides_plaintext(self, box: SecretBox) -> None:
        assert b"super-secret" not in box.seal(b"super-secret")

    def test_every_flipped_byte_is_detected(self, box: SecretBox) -> None:
        sealed = box.seal(b"provider credentials")
        for index in range(len(sealed)):
            tampered = bytearray(sealed)
            tampered[index] ^= 0x01
            with pytest.raises(DecryptionError):
                box.open(bytes(tampered))

    @pytest.mark.parametrize("keep", [0, 1, 12, 13, 28, -1])
    def test_truncation_is_detected(self, box: SecretBox, keep: int) -> None:
        sealed = box.seal(b"abc")
        with pytest.raises(DecryptionError):
            box.open(sealed[:keep])

    def test_appended_bytes_are_detected(self, box: SecretBox) -> None:
        with pytest.raises(DecryptionError):
            box.open(box.seal(b"abc") + b"\x00")

    def test_wrong_key_fails(self, box: SecretBox) -> None:
        other = SecretBox(KeyDerivation(MASTER).derive("another/purpose"))
        with pytest.raises(DecryptionError):
            other.open(box.seal(b"abc"))

    def test_context_binds_the_value(self, box: SecretBox) -> None:
        sealed = box.seal(b"abc", b"providers:1")
        assert box.open(sealed, b"providers:1") == b"abc"
        with pytest.raises(DecryptionError):
            box.open(sealed, b"providers:2")
        with pytest.raises(DecryptionError):
            box.open(sealed)

    def test_unknown_version_fails(self, box: SecretBox) -> None:
        sealed = bytearray(box.seal(b"abc"))
        sealed[0] = 2
        with pytest.raises(DecryptionError, match="version"):
            box.open(bytes(sealed))

    @pytest.mark.parametrize("junk", [b"\x01" + b"\x00" * 40, b"\xff" * 100, b"\x01" * 10_000])
    def test_random_junk_fails(self, box: SecretBox, junk: bytes) -> None:
        with pytest.raises(DecryptionError):
            box.open(junk)

    @pytest.mark.parametrize("value", ["text", None, 123, bytearray(b"abc"), memoryview(b"abc")])
    def test_non_bytes_are_refused(self, box: SecretBox, value: object) -> None:
        with pytest.raises(TypeError):
            box.seal(value)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            box.open(value)  # type: ignore[arg-type]

    @pytest.mark.parametrize("key", [b"", b"k" * 16, b"k" * 31, b"k" * 64, "k" * 32])
    def test_rejects_bad_keys(self, key: object) -> None:
        with pytest.raises(ValueError):
            SecretBox(key)  # type: ignore[arg-type]

    def test_error_messages_never_contain_data(self, box: SecretBox) -> None:
        sealed = box.seal(b"secret-value")
        with pytest.raises(DecryptionError) as caught:
            box.open(sealed, b"wrong")
        assert "secret-value" not in str(caught.value)
        assert sealed.hex() not in str(caught.value)

    def test_repr_hides_the_key(self, box: SecretBox) -> None:
        assert repr(box) == "SecretBox(<hidden>)"

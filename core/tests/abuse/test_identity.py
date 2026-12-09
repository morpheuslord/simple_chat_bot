from __future__ import annotations

import pytest
from scb_core.abuse.identity import ClientIdentity, IdentityResolver, InvalidClientAddress

KEY = b"0123456789abcdef0123456789abcdef"


@pytest.fixture
def resolver() -> IdentityResolver:
    return IdentityResolver(KEY)


class TestGoodInputs:
    def test_ipv4_is_scored_per_address(self, resolver: IdentityResolver) -> None:
        identity = resolver.resolve(["203.0.113.7"], "Mozilla/5.0", "DE")
        assert identity.ip == "203.0.113.7"
        assert identity.network == "203.0.113.7/32"
        assert identity.country == "DE"
        assert len(identity.ip_hash) == 32
        assert "203.0.113.7" not in identity.ip_hash

    def test_ipv6_is_grouped_per_slash_64(self, resolver: IdentityResolver) -> None:
        a = resolver.resolve(["2001:db8:1:2::1"])
        b = resolver.resolve(["2001:db8:1:2:ffff:ffff:ffff:ffff"])
        c = resolver.resolve(["2001:db8:1:3::1"])
        assert a.network == "2001:db8:1:2::/64"
        assert a.ip_hash == b.ip_hash
        assert a.ip != b.ip
        assert a.ip_hash != c.ip_hash

    def test_ipv4_mapped_ipv6_is_normalised(self, resolver: IdentityResolver) -> None:
        mapped = resolver.resolve(["::ffff:198.51.100.4"])
        plain = resolver.resolve(["198.51.100.4"])
        assert mapped.ip == "198.51.100.4"
        assert mapped.ip_hash == plain.ip_hash

    def test_surrounding_whitespace_is_tolerated(self, resolver: IdentityResolver) -> None:
        assert resolver.resolve(["  198.51.100.4 "]).ip == "198.51.100.4"

    def test_ipv6_case_does_not_change_hash(self, resolver: IdentityResolver) -> None:
        assert (
            resolver.resolve(["2001:DB8::1"]).ip_hash == resolver.resolve(["2001:db8::1"]).ip_hash
        )

    def test_user_agent_changes_ua_hash_only(self, resolver: IdentityResolver) -> None:
        a = resolver.resolve(["198.51.100.4"], "agent-a")
        b = resolver.resolve(["198.51.100.4"], "agent-b")
        assert a.ip_hash == b.ip_hash
        assert a.ua_hash != b.ua_hash

    def test_missing_user_agent_still_hashes(self, resolver: IdentityResolver) -> None:
        assert resolver.resolve(["198.51.100.4"], None).ua_hash

    def test_hashes_are_keyed(self) -> None:
        other = IdentityResolver(b"another-key-that-is-long-enough!")
        mine = IdentityResolver(KEY)
        assert other.resolve(["198.51.100.4"]).ip_hash != mine.resolve(["198.51.100.4"]).ip_hash

    def test_ip_and_ua_hash_domains_are_separate(self, resolver: IdentityResolver) -> None:
        identity = resolver.resolve(["198.51.100.4"], "198.51.100.4/32")
        assert identity.ip_hash != identity.ua_hash

    def test_identity_is_immutable(self, resolver: IdentityResolver) -> None:
        identity = resolver.resolve(["198.51.100.4"])
        with pytest.raises(ValueError):
            identity.ip = "1.1.1.1"  # type: ignore[misc]
        assert isinstance(identity, ClientIdentity)

    def test_network_of_matches_resolve(self, resolver: IdentityResolver) -> None:
        assert resolver.network_of("2001:db8::5") == "2001:db8::/64"
        assert resolver.hash_network("2001:db8::/64") == resolver.resolve(["2001:db8::9"]).ip_hash


class TestHostileAddresses:
    @pytest.mark.parametrize(
        "values",
        [
            [],
            [""],
            ["   "],
            ["198.51.100.4, 10.0.0.1"],
            ["198.51.100.4,10.0.0.1"],
            ["198.51.100.4", "198.51.100.5"],
            ["not-an-ip"],
            ["999.1.1.1"],
            ["198.51.100"],
            ["198.51.100.4:8080"],
            ["[2001:db8::1]"],
            ["fe80::1%eth0"],
            ["198.51.100.4/32"],
            ["0.0.0.0"],  # noqa: S104
            ["::"],
            ["224.0.0.1"],
            ["ff02::1"],
            ["1" * 100],
            ["\uff11\uff19\uff18.51.100.4"],
            ["198.51.100.4\x00"],
            ["198.51.100.4\r\nX-Evil: 1"],
            ["0x7f.0.0.1"],
            ["unknown"],
        ],
    )
    def test_rejected(self, resolver: IdentityResolver, values: list[str]) -> None:
        with pytest.raises(InvalidClientAddress):
            resolver.resolve(values)

    def test_short_key_is_refused(self) -> None:
        with pytest.raises(ValueError):
            IdentityResolver(b"short")


class TestCountry:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("us", "US"),
            ("XX", "XX"),
            ("T1", "T1"),
            ("", None),
            ("USA", None),
            ("<script>", None),
            ("Ü1", None),
            (None, None),
        ],
    )
    def test_country_is_sanitised(
        self, resolver: IdentityResolver, raw: str | None, expected: str | None
    ) -> None:
        assert resolver.resolve(["198.51.100.4"], "ua", raw).country == expected

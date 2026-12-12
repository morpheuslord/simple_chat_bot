from __future__ import annotations

from ipaddress import ip_network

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


class TestPeerTrust:
    """CF-Connecting-IP counts only when cloudflared (a trusted peer) sent the request."""

    def test_trusted_peer_uses_the_cloudflare_headers(self, resolver: IdentityResolver) -> None:
        identity = resolver.resolve_from_peer("172.18.0.5", ["203.0.113.7"], "ua", "DE")
        assert identity.ip == "203.0.113.7" and identity.country == "DE"

    def test_untrusted_peer_cannot_choose_its_address(self, resolver: IdentityResolver) -> None:
        identity = resolver.resolve_from_peer("198.51.100.9", ["203.0.113.7"], "ua", "DE")
        assert identity.ip == "198.51.100.9"
        assert identity.ip_hash == resolver.resolve(["198.51.100.9"]).ip_hash
        assert identity.country is None  # its country header is just as untrusted

    def test_untrusted_peer_without_the_header_is_still_identified(
        self, resolver: IdentityResolver
    ) -> None:
        assert resolver.resolve_from_peer("198.51.100.9", []).ip == "198.51.100.9"

    @pytest.mark.parametrize("values", [[], ["garbage"], ["203.0.113.7", "203.0.113.8"]])
    def test_trusted_peer_must_send_one_clean_address(
        self, resolver: IdentityResolver, values: list[str]
    ) -> None:
        with pytest.raises(InvalidClientAddress):
            resolver.resolve_from_peer("10.0.0.2", values)

    def test_missing_peer_is_refused(self, resolver: IdentityResolver) -> None:
        with pytest.raises(InvalidClientAddress):
            resolver.resolve_from_peer(None, ["203.0.113.7"])

    def test_ipv4_mapped_peer_is_matched_as_ipv4(self, resolver: IdentityResolver) -> None:
        assert resolver.resolve_from_peer("::ffff:10.1.2.3", ["203.0.113.7"]).ip == "203.0.113.7"

    def test_trusted_networks_are_configurable(self) -> None:
        resolver = IdentityResolver(KEY, (ip_network("192.0.2.0/24"),))
        assert resolver.resolve_from_peer("192.0.2.10", ["203.0.113.7"]).ip == "203.0.113.7"
        assert resolver.resolve_from_peer("10.0.0.2", ["203.0.113.7"]).ip == "10.0.0.2"

    def test_no_trusted_networks_means_the_header_is_never_read(self) -> None:
        resolver = IdentityResolver(KEY, ())
        assert resolver.resolve_from_peer("127.0.0.1", ["203.0.113.7"]).ip == "127.0.0.1"

    @pytest.mark.parametrize("peer", [None, "", "not-an-ip", "1" * 100])
    def test_odd_peers_are_not_trusted(self, resolver: IdentityResolver, peer: str | None) -> None:
        assert resolver.is_trusted_peer(peer) is False


class TestForwardedFor:
    """X-Forwarded-For is a fallback for a trusted peer that sent no CF-Connecting-IP."""

    def test_cf_connecting_ip_wins_over_forwarded_for(self, resolver: IdentityResolver) -> None:
        identity = resolver.resolve_from_peer(
            "172.18.0.5", ["203.0.113.7"], forwarded_for=["198.51.100.1"]
        )
        assert identity.ip == "203.0.113.7"

    def test_trusted_peer_falls_back_to_forwarded_for(self, resolver: IdentityResolver) -> None:
        identity = resolver.resolve_from_peer(
            "172.18.0.5", [], "ua", "FR", forwarded_for=["203.0.113.7"]
        )
        assert (identity.ip, identity.country) == ("203.0.113.7", "FR")

    def test_right_most_untrusted_hop_is_the_visitor(self, resolver: IdentityResolver) -> None:
        # The visitor may prepend anything; only hops added by our own proxies count.
        identity = resolver.resolve_from_peer(
            "172.18.0.5", [], forwarded_for=["1.2.3.4, 203.0.113.7", "10.0.0.3"]
        )
        assert identity.ip == "203.0.113.7"

    def test_all_trusted_hops_use_the_left_most(self, resolver: IdentityResolver) -> None:
        identity = resolver.resolve_from_peer(
            "172.18.0.5", [], forwarded_for=["192.168.1.20, 10.0.0.3"]
        )
        assert identity.ip == "192.168.1.20"

    def test_untrusted_peer_cannot_use_forwarded_for(self, resolver: IdentityResolver) -> None:
        identity = resolver.resolve_from_peer(
            "198.51.100.9", [], "ua", "DE", forwarded_for=["203.0.113.7"]
        )
        assert (identity.ip, identity.country) == ("198.51.100.9", None)

    @pytest.mark.parametrize(
        "values",
        [
            [""],
            ["203.0.113.7,"],
            ["203.0.113.7, , 10.0.0.3"],
            ["garbage"],
            ["203.0.113.7:443"],
            ["unknown, 10.0.0.3"],
            [", ".join(["10.0.0.1"] * 40)],
            ["1" * 2000],
        ],
    )
    def test_hostile_forwarded_for_is_refused(
        self, resolver: IdentityResolver, values: list[str]
    ) -> None:
        with pytest.raises(InvalidClientAddress):
            resolver.resolve_from_peer("10.0.0.2", [], forwarded_for=values)

    def test_hops_left_of_the_visitor_are_not_inspected(self, resolver: IdentityResolver) -> None:
        # Junk the visitor wrote before the real hop does not stop the request.
        identity = resolver.resolve_from_peer(
            "10.0.0.2", [], forwarded_for=["not-an-ip, 203.0.113.7"]
        )
        assert identity.ip == "203.0.113.7"

    def test_default_trusts_docker_private_ranges(self, resolver: IdentityResolver) -> None:
        for peer in ("172.17.0.2", "172.31.255.1", "10.5.0.4", "192.168.0.9", "127.0.0.1"):
            assert resolver.is_trusted_peer(peer), peer
        assert not resolver.is_trusted_peer("172.32.0.1")
        assert not resolver.is_trusted_peer("203.0.113.7")

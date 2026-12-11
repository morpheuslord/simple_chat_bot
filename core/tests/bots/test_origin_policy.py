import pytest
from scb_core.bots import InvalidOrigin, OriginPolicy

POLICY = OriginPolicy(
    [
        "https://www.company.com",
        "https://*.example.com",
        "https://shop.partner.io:8443",
    ]
)


class TestExactOrigins:
    @pytest.mark.parametrize(
        "origin",
        [
            "https://www.company.com",
            "https://WWW.Company.COM",
            "https://www.company.com:443",
            "https://shop.partner.io:8443",
        ],
    )
    def test_allows_listed_origins(self, origin: str) -> None:
        assert POLICY.allows(origin)

    @pytest.mark.parametrize(
        "origin",
        [
            "http://www.company.com",
            "https://company.com",
            "https://www.company.com/",
            "https://www.company.com/path",
            "https://www.company.com:8443",
            "https://www.company.com.evil.com",
            "https://evil.www.company.com",
            "https://www.company.co",
            "https://wwwXcompany.com",
            "https://shop.partner.io",
            "https://shop.partner.io:443",
            "https://user@www.company.com",
            "https://www.company.com?x=1",
            "https://www.company.com#x",
            "https://www.company.com.",
            "wss://www.company.com",
            "//www.company.com",
            "www.company.com",
        ],
    )
    def test_rejects_near_misses(self, origin: str) -> None:
        assert not POLICY.allows(origin)


class TestWildcardOrigins:
    @pytest.mark.parametrize(
        "origin",
        ["https://a.example.com", "https://deep.sub.example.com", "https://A.EXAMPLE.com"],
    )
    def test_allows_subdomains(self, origin: str) -> None:
        assert POLICY.allows(origin)

    @pytest.mark.parametrize(
        "origin",
        [
            "https://example.com",
            "https://evilexample.com",
            "https://a.evilexample.com",
            "https://example.com.evil.net",
            "https://a.example.com.evil.net",
            "https://.example.com",
            "https://a..example.com",
            "http://a.example.com",
            "https://a.example.com:8443",
            "https://xn--exmple-cua.com",
            "https://a.xn--exmple-cua.com",
            "https://a.exаmple.com",
            "https://a.example.com​",
        ],
    )
    def test_rejects_apex_lookalikes_and_other_ports(self, origin: str) -> None:
        assert not POLICY.allows(origin)

    def test_wildcard_with_port_matches_that_port_only(self) -> None:
        policy = OriginPolicy(["https://*.example.com:8443"])
        assert policy.allows("https://a.example.com:8443")
        assert not policy.allows("https://a.example.com")


class TestMissingAndHostileOrigins:
    @pytest.mark.parametrize(
        "origin",
        [
            None,
            "",
            "null",
            "NULL",
            " ",
            "https://",
            "https://*",
            "https://*.example.com",
            "javascript:alert(1)",
            "data:text/html,hi",
            "file:///etc/passwd",
            "https://www.company.com\r\nX-Injected: 1",
            "https://www.company.com\x00",
            " https://www.company.com",
            "https://www.company.com ",
            "https://[::1]",
            "https://127.0.0.1",
            "https://www.company.com:0",
            "https://www.company.com:65536",
            "https://www.company.com:99999999999999999999",
            "https://www.company.com:-1",
            "https://www.company.com:0443",
            "https://" + "a." * 200 + "company.com",
            "https://" + "a" * 10_000,
            "ｈttps://www.company.com",
            "https://ｗｗｗ.company.com",
        ],
    )
    def test_never_allows(self, origin: str | None) -> None:
        assert not POLICY.allows(origin)

    def test_unicode_that_lowercases_to_ascii_is_refused(self) -> None:
        policy = OriginPolicy(["https://kiosk.example"])
        assert policy.allows("https://kiosk.example")
        assert not policy.allows("https://\u212aiosk.example")
        with pytest.raises(InvalidOrigin):
            OriginPolicy(["https://\u212aiosk.example"])

    def test_non_string_is_refused(self) -> None:
        assert not POLICY.allows(42)  # type: ignore[arg-type]


class TestLocalhost:
    def test_localhost_is_off_by_default(self) -> None:
        policy = OriginPolicy(["http://localhost:5173"])
        assert not policy.allows("http://localhost:5173")
        assert policy.frame_ancestors() == "'none'"

    def test_localhost_when_allowed(self) -> None:
        policy = OriginPolicy(["http://localhost:5173", "http://localhost"], True)
        assert policy.allows("http://localhost:5173")
        assert policy.allows("http://localhost")
        assert policy.allows("http://localhost:80")
        assert not policy.allows("http://localhost:3000")
        assert not policy.allows("http://127.0.0.1:5173")
        assert not policy.allows("http://localhost.evil.com:5173")
        assert not policy.allows("https://localhost:5173")

    def test_listed_counts_inactive_localhost(self) -> None:
        policy = OriginPolicy(["https://www.company.com", "http://localhost:5173"])
        assert not policy.allows("http://localhost:5173")
        assert policy.listed("http://localhost:5173")
        assert policy.listed("https://www.company.com")
        assert not policy.listed("http://localhost:3000")
        assert not policy.listed("http://localhost.evil.com:5173")

    @pytest.mark.parametrize("entry", ["http://example.com", "http://127.0.0.1", "http://*.lan"])
    def test_plain_http_is_only_for_localhost(self, entry: str) -> None:
        with pytest.raises(InvalidOrigin):
            OriginPolicy([entry], allow_http_localhost=True)


class TestListed:
    @pytest.mark.parametrize(
        "origin",
        ["https://www.company.com", "https://a.example.com", "https://shop.partner.io:8443"],
    )
    def test_true_for_covered_origins(self, origin: str) -> None:
        assert POLICY.listed(origin)

    @pytest.mark.parametrize(
        "origin",
        [
            None,
            "",
            "https://company.com",
            "https://example.com",
            "https://www.company.com/path",
            "https://evilexample.com",
            "https://*.example.com",
            "javascript:alert(1)",
            "https://www.company.com\r\nX: 1",
        ],
    )
    def test_false_for_everything_else(self, origin: str | None) -> None:
        assert not POLICY.listed(origin)

    def test_matches_allows_when_all_entries_active(self) -> None:
        policy = OriginPolicy(["http://localhost:5173", "https://a.io"], True)
        for origin in ["http://localhost:5173", "https://a.io", "https://b.io"]:
            assert policy.listed(origin) == policy.allows(origin)


class TestConfiguredEntries:
    @pytest.mark.parametrize(
        "entry",
        [
            "",
            "www.company.com",
            "https://",
            "https://www.company.com/",
            "https://www.company.com/path",
            "https://www.company.com?x",
            "https://user:pw@www.company.com",
            "https://*",
            "https://*.com",
            "https://*.*.example.com",
            "https://a.*.example.com",
            "https://*example.com",
            "https://w*w.example.com",
            "https://www.company.com:*",
            "*://www.company.com",
            "ftp://www.company.com",
            "https://www.company.com:0",
            "https://www.company.com:70000",
            "https://bücher.example",
            "https://www.company.com; script-src *",
            "https://www.company.com 'unsafe-inline'",
            "https://www.company.com\n",
            "'self'",
            "*",
            "null",
            "https://" + "a" * 300 + ".com",
        ],
    )
    def test_rejects_malformed_entries(self, entry: str) -> None:
        with pytest.raises(InvalidOrigin):
            OriginPolicy([entry])

    def test_normalises_entries(self) -> None:
        policy = OriginPolicy(
            ["HTTPS://WWW.Company.com:443", "https://*.Example.com", "https://www.company.com"]
        )
        assert policy.origins == ["https://www.company.com", "https://*.example.com"]

    def test_punycode_entries_are_accepted(self) -> None:
        policy = OriginPolicy(["https://xn--bcher-kva.example"])
        assert policy.allows("https://xn--bcher-kva.example")
        assert not policy.allows("https://bücher.example")

    def test_empty_policy_allows_nothing(self) -> None:
        policy = OriginPolicy([])
        assert not policy.allows("https://www.company.com")
        assert policy.frame_ancestors() == "'none'"


class TestFrameAncestors:
    def test_lists_sources_in_order(self) -> None:
        assert POLICY.frame_ancestors() == (
            "https://www.company.com https://*.example.com https://shop.partner.io:8443"
        )

    def test_includes_localhost_only_when_allowed(self) -> None:
        entries = ["https://www.company.com", "http://localhost:5173"]
        assert OriginPolicy(entries).frame_ancestors() == "https://www.company.com"
        assert (
            OriginPolicy(entries, allow_http_localhost=True).frame_ancestors()
            == "https://www.company.com http://localhost:5173"
        )

    def test_output_has_no_csp_metacharacters(self) -> None:
        for source in POLICY.frame_ancestors().split(" "):
            assert ";" not in source
            assert "'" not in source
            assert "," not in source

"""Content-Security-Policy values for each kind of page the gateway serves."""

from __future__ import annotations


class ContentSecurityPolicy:
    """Builds the CSP header strings.

    API responses get a policy that allows nothing. The embed page may load
    only our own widget files and Turnstile, and may be framed only by the
    bot's allowed origins. The unavailable page holds nothing worth
    protecting, so any site may frame it and it may use inline styles.
    """

    TURNSTILE = "https://challenges.cloudflare.com"

    def default(self) -> str:
        return "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"

    def embed(self, frame_ancestors: str) -> str:
        return "; ".join(
            [
                "default-src 'none'",
                f"script-src 'self' {self.TURNSTILE}",
                "style-src 'self'",
                "img-src 'self'",
                "connect-src 'self'",
                f"frame-src {self.TURNSTILE}",
                "base-uri 'none'",
                "form-action 'none'",
                f"frame-ancestors {frame_ancestors}",
            ]
        )

    def unavailable(self) -> str:
        return (
            "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors *"
        )

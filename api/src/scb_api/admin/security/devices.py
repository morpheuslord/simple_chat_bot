"""A short "Browser on OS" label for a session, read from its user agent.

Deliberately small and dependency-free: it names the common browsers and
systems and says "Unknown" for the rest. It is a hint for people looking at
their own sessions, never a security decision.
"""

from __future__ import annotations

# First match wins, so the browsers that also claim to be Chrome or Safari come first.
_BROWSERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("edg/", "edga/", "edgios/"), "Edge"),
    (("opr/", "opios/", "opera"), "Opera"),
    (("samsungbrowser/",), "Samsung Internet"),
    (("vivaldi/",), "Vivaldi"),
    (("firefox/", "fxios/"), "Firefox"),
    (("chromium/",), "Chromium"),
    (("chrome/", "crios/"), "Chrome"),
    (("safari/",), "Safari"),
    (("curl/",), "curl"),
    (("python-httpx/", "python-requests/"), "Python"),
)
_SYSTEMS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("iphone",), "iPhone"),
    (("ipad",), "iPad"),
    (("android",), "Android"),
    # "cros " with its space: a bare "cros" is also inside "Microsoft".
    (("cros ",), "ChromeOS"),
    (("windows",), "Windows"),
    (("macintosh", "mac os x"), "macOS"),
    (("linux", "x11"), "Linux"),
)
MAX_LENGTH = 512


def _first(ua: str, table: tuple[tuple[tuple[str, ...], str], ...]) -> str | None:
    return next((name for needles, name in table if any(n in ua for n in needles)), None)


def device_label(user_agent: str | None) -> str:
    """E.g. "Firefox on Linux", "Safari on iPhone", or "Unknown browser"."""
    ua = (user_agent or "")[:MAX_LENGTH].lower()
    browser = _first(ua, _BROWSERS)
    system = _first(ua, _SYSTEMS)
    if browser and system:
        return f"{browser} on {system}"
    if browser:
        return browser
    if system:
        return f"Unknown browser on {system}"
    return "Unknown browser"

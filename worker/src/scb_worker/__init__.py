"""scb_worker package."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("scb-worker")
except PackageNotFoundError:  # running from a source tree without install
    __version__ = "0.1.3"

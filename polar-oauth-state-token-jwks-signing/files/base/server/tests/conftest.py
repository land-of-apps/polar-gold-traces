import os

os.environ["POLAR_ENV"] = "testing"

if os.environ.get("APPMAP"):
    import appmap_bootstrap  # noqa: F401


from tests.fixtures import *  # noqa
import pytest


def pytest_configure(config: pytest.Config) -> None:
    """Register custom markers."""
    config.addinivalue_line(
        "markers",
        "keep_session_state: Disable automatic session clearing before HTTP requests (for old tests only)",
    )

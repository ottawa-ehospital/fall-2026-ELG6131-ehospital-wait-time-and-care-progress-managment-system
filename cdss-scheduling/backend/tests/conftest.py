import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Tests are offline, so a fresh clone with no .env must still run them.
# Placeholders only: the network guard below stops any real call.
os.environ.setdefault("JWT_SECRET", "test-only-secret-not-used-outside-tests-0123456789")
os.environ.setdefault("OPENAI_API_KEY", "test-only-no-real-key")

import ehospital  # noqa: E402


class _NoNetwork:
    def __getattr__(self, name):
        raise AssertionError("A test tried to call the real eHospital API; replace that function with a fake.")


@pytest.fixture(autouse=True)
def no_ehospital_calls(monkeypatch):
    # The eHospital database is shared with other teams: tests must never write to it
    monkeypatch.setattr(ehospital, "_client", _NoNetwork())

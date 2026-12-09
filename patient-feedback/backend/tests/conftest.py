import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ehospital  # noqa: E402


class _NoNetwork:
    def __getattr__(self, name):
        raise AssertionError("A test tried to call the real eHospital API; replace that function with a fake.")


@pytest.fixture(autouse=True)
def no_ehospital_calls(monkeypatch):
    # The eHospital database is shared with other teams: tests must never write to it
    monkeypatch.setattr(ehospital, "_client", _NoNetwork())

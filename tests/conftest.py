import pytest

from pharos.wired import reader


@pytest.fixture(autouse=True)
def quick_scan(monkeypatch):
    """Silent addresses on the fake line need no patience."""
    monkeypatch.setattr(reader, "SCAN_TIMEOUT", 0.02)

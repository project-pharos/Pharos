import pytest

from pharos.wired import reader


@pytest.fixture(autouse=True)
def quick_scan(monkeypatch):
    """Silent addresses on the fake line need no patience."""
    monkeypatch.setattr(reader, "SCAN_TIMEOUT", 0.02)


@pytest.fixture(autouse=True)
def no_real_sticks(monkeypatch):
    """A stick plugged into the computer that runs the tests is left alone."""
    from pharos.air import stick
    listed = stick._usb_devices
    monkeypatch.setattr(stick, "_usb_devices",
                        lambda sys_usb=stick.SYS_USB: () if sys_usb == stick.SYS_USB else listed(sys_usb))

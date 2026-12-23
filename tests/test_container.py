"""Running in a container: ports under other names, and what only the host can do."""
import os

import pytest

from pharos.air import stick
from pharos.system import update

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def host(tmp_path, monkeypatch):
    """/sys of a host with a Sonoff stick on ttyUSB0; /dev is empty.  /dev/null and /dev/zero stand in for ports."""
    port = tmp_path / "usb" / "1-1" / "1-1:1.0" / "ttyUSB0"
    port.mkdir(parents=True)
    for name, text in (("idVendor", "10c4"), ("idProduct", "ea60"), ("product", "Sonoff Zigbee 3.0 USB Dongle Plus")):
        (tmp_path / "usb" / "1-1" / name).write_text(text + "\n")
    (tmp_path / "tty" / "ttyUSB0").mkdir(parents=True)
    (tmp_path / "tty" / "ttyUSB0" / "dev").write_text(stick._number("/dev/null") + "\n")
    (tmp_path / "dev").mkdir()
    monkeypatch.setattr(stick, "SYS_TTY", str(tmp_path / "tty"))
    monkeypatch.setattr(stick, "DEV", str(tmp_path / "dev"))
    return tmp_path


def port_of(host):
    return stick.find(sys_usb=str(host / "usb"), probe_serial=False)["tty"]


def test_the_name_of_the_host_is_used_when_it_is_the_right_port(host):
    (host / "dev" / "another").symlink_to("/dev/null")
    (host / "dev" / "ttyUSB0").symlink_to("/dev/null")
    assert port_of(host) == str(host / "dev" / "ttyUSB0")


def test_a_port_passed_under_another_name_is_found(host):
    (host / "dev" / "pharos-radio").symlink_to("/dev/null")
    assert port_of(host) == str(host / "dev" / "pharos-radio")


def test_another_port_under_the_name_of_the_stick_is_not_taken_for_it(host):
    (host / "dev" / "ttyUSB0").symlink_to("/dev/zero")          # e.g. the RS485 adapter
    (host / "dev" / "pharos-radio").symlink_to("/dev/null")
    assert port_of(host) == str(host / "dev" / "pharos-radio")


def test_a_port_that_was_not_passed_keeps_its_name(host):
    assert port_of(host) == str(host / "dev" / "ttyUSB0")


def test_a_stick_that_was_not_passed_is_not_offered_for_flashing(host):
    assert stick.find(sys_usb=str(host / "usb"))["state"] == "no_access"
    (host / "dev" / "ttyUSB0").symlink_to("/dev/null")
    assert stick.find(sys_usb=str(host / "usb"), probe_serial=False)["state"] == "serial"


def test_a_container_does_not_install_packages(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "DIR", str(tmp_path))
    monkeypatch.setattr(update, "REQUEST_FILE", str(tmp_path / "request.json"))
    monkeypatch.setenv("PHAROS_CONTAINER", "1")
    assert update.apply("v9.9.9")["error"] == "container"
    assert update.overview(do_check=False)["container"] is True
    assert not os.listdir(tmp_path)
    monkeypatch.delenv("PHAROS_CONTAINER")
    assert update.overview(do_check=False)["container"] is False


def test_a_stick_with_a_bootloader_drive_is_left_alone_in_a_container(monkeypatch):
    monkeypatch.setenv("PHAROS_CONTAINER", "1")
    monkeypatch.setattr(stick, "_enter_bootloader", lambda tty: pytest.fail("the stick would be stuck there"))
    with pytest.raises(stick.StickError, match="UF2BOOT"):
        stick.flash(finder=lambda: {"state": "pharos", "tty": "/dev/pharos-radio", "board": "mdk_nrf52840"})


def test_the_image_contains_the_notices_of_the_firmware():
    text = open(os.path.join(ROOT, "packaging", "docker", "Dockerfile"), encoding="utf-8").read()
    ignore = open(os.path.join(ROOT, ".dockerignore"), encoding="utf-8").read().split()
    assert "COPY LICENSES LICENSES" in text and "COPY LICENSE THIRD_PARTY_NOTICES.md ./" in text
    assert {"!LICENSE", "!LICENSES", "!THIRD_PARTY_NOTICES.md"} <= set(ignore)

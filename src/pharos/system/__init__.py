"""The computer Pharos runs on: network, clock, updates."""
import os


def in_container():
    """The container image says so itself; there the image is replaced, not the installed package."""
    return os.environ.get("PHAROS_CONTAINER") == "1"

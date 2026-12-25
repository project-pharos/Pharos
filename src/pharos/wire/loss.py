"""The setting inside every module that decides what it does when the radio network disappears.

A module either switches its output off by itself when it hears no coordinator any more (rapid shutdown
after the loss of AC power, which silences the coordinator as well) or stays on.  It keeps the setting
without power.  Asked with a text command, it answers with a line of fields; see docs/PROTOCOL.md.
"""
from collections import namedtuple

QUERY = "Smrt"
_ANSWER = "!Smrt"
_STORED, _VALUE = 10, 11                # positions of the two fields in the answer that matter here

# shuts_down: the module switches off without a network; stored: it has saved the setting for good
Setting = namedtuple("Setting", "shuts_down stored")


def command(shuts_down):
    """Change this one setting; a dot leaves the value at its place as it is."""
    return "Smrt_........S%04X...." % (0 if shuts_down else 1)


def read(text):
    """The setting in the answer of a module, or None if the text is something else or was cut off."""
    fields = text.split()
    if len(fields) <= _VALUE or fields[0] != _ANSWER:
        return None
    if len(fields) == _VALUE + 1 and len(fields[_VALUE]) < 2:
        return None                     # the line ends inside the value
    try:
        value = int(fields[_VALUE], 16)
    except ValueError:
        return None
    return Setting(value == 0, fields[_STORED] == "S")

"""Command and reply values shared by the live command-line interface."""

from dataclasses import dataclass
from enum import Enum

from .live_external_types import EXTERNAL_ATTACH_COMMAND
from .live_input import InputKind


class LiveCommand(str, Enum):
    """Commands accepted from the live-mode caller."""

    START = "start"
    RELOAD = "reload"
    SCREENS = "screens"
    SHOT = "shot"
    HOME = "home"
    GESTURE = "gesture"
    READ_TEXT = InputKind.READ_TEXT.value
    TAP_TEXT = InputKind.TAP_TEXT.value
    TAP_KEY = InputKind.TAP_KEY.value
    TYPE_TEXT = InputKind.TYPE_TEXT.value
    PRESS_KEY = InputKind.PRESS_KEY.value
    REATTACH = "reattach"
    REATTACH_EXTERNAL = EXTERNAL_ATTACH_COMMAND
    RESET = "reset"
    STOP = "stop"


@dataclass(frozen=True)
class LiveReply:
    """One response and whether the command loop should continue."""

    response: dict[str, object]
    keep_going: bool

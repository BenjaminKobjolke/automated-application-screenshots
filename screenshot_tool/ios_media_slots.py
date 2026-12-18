"""App Store screenshot slots that iOS media batches can fill.

Mirrors the consumer contract of the App Store updater (``docs/MEDIA_CONTRACT.md``,
``store/media.py``): Apple's "Screenshot specifications", reviewed at ``LOOKUP_VERSION``.
The updater's ``lint --media`` stays the authority; this copy lets a batch refuse a
wrong-sized capture before an export is written.
"""

from __future__ import annotations

LOOKUP_VERSION = "2026-12-18"
SETS_SCHEMA = 1
MAX_FILES_PER_SET = 10
MAX_FILE_BYTES = 30 * 1024 * 1024

# Portrait sizes; a landscape capture of the same size is accepted as well.
SLOT_SIZES: dict[str, tuple[tuple[int, int], ...]] = {
    "APP_IPHONE_67": ((1260, 2736), (1290, 2796), (1320, 2868)),
    "APP_IPHONE_61": ((1179, 2556), (1206, 2622)),
    "APP_IPAD_PRO_3GEN_129": ((2064, 2752), (2048, 2732)),
}


def size_fits(slot: str, size: tuple[int, int]) -> bool:
    """Whether ``size`` (width, height) is an accepted size for ``slot``."""
    width, height = size
    accepted = SLOT_SIZES[slot]
    return (width, height) in accepted or (height, width) in accepted

"""A static HTML gallery of one run for the owner's review.

It shows every capture at a glance with its checks. It records no approval: the owner
approves outside the tool, and an export is a separate, explicit command.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

from .ios_media_profile import MediaProfile
from .ios_media_run import RunRecord, load_run
from .ios_media_validate import validate_run

REVIEW_FILE = "review.html"

_STYLE = """
body{font-family:-apple-system,Helvetica,sans-serif;margin:24px;color:#222}
table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:8px;vertical-align:top}
img{width:220px;display:block;border:1px solid #999}
.meta{font-size:12px;color:#555;max-width:220px;word-break:break-all}
.bad{color:#b00020}.ok{color:#1b5e20}
"""


def write_review(profile: MediaProfile, run_directory: Path) -> Path:
    """Write ``review.html`` into the run directory and return its path."""
    record = load_run(run_directory)
    issues = validate_run(profile, run_directory)
    parts = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>Store media review {escape(record.run_id)}</title>",
        f"<style>{_STYLE}</style></head><body>",
        f"<h1>Store media review: version {escape(profile.version)}</h1>",
        f"<p>Run {escape(record.run_id)}, started {escape(record.started_at)}. "
        "Owner approval: <strong>not recorded by the tool</strong>. Check every image "
        "(content, language, cropping, private data) before exporting.</p>",
        _status(issues),
    ]
    for device in profile.devices:
        parts.append(f"<h2>{escape(device.slot)} ({escape(device.simulator)})</h2>")
        parts.append(_table(profile, record, device.slot))
    parts.append("</body></html>")
    target = run_directory / REVIEW_FILE
    target.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return target


def _status(issues: list[str]) -> str:
    if not issues:
        return "<p class='ok'>Validation: no problems found.</p>"
    items = "".join(f"<li>{escape(issue)}</li>" for issue in issues)
    return f"<p class='bad'>Validation found {len(issues)} problem(s):</p><ul>{items}</ul>"


def _table(profile: MediaProfile, record: RunRecord, slot: str) -> str:
    header = "".join(f"<th>{escape(locale.store_locale)}</th>" for locale in profile.locales)
    rows = []
    for scene in profile.scenes:
        cells = [
            f"<th>{escape(scene.name)}<br><span class='meta'>{escape(scene.screen)}</span></th>"
        ]
        for locale in profile.locales:
            receipt = record.receipt(locale.store_locale, slot, scene.name)
            if receipt is None:
                cells.append("<td class='bad'>not captured</td>")
                continue
            meta = (
                f"{receipt.width}x{receipt.height}, frame diff {receipt.frame_difference}<br>"
                f"text: {escape(', '.join(receipt.matched_text))}<br>"
                f"sha256 {escape(receipt.sha256[:16])}...<br>"
                f"{escape(receipt.simulator)} iOS {escape(receipt.runtime)}"
            )
            cells.append(
                f"<td><a href='{escape(receipt.file)}'><img src='{escape(receipt.file)}' "
                f"alt='{escape(scene.name)} {escape(locale.store_locale)}'></a>"
                f"<div class='meta'>{meta}</div></td>"
            )
        rows.append(f"<tr>{''.join(cells)}</tr>")
    return f"<table><tr><th>scene</th>{header}</tr>{''.join(rows)}</table>"

"""The durable legacy retirement receipt and its atomic, strictly checked file storage."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

RECEIPT_CONTRACT = "legacy_owned_retirement"
STAGE_PREPARED = "prepared"
STAGE_RETIRED = "retired"


@dataclass(frozen=True)
class LegacyRetirementReceipt:
    """Evidence usable only by the legacy retirement adapter contract, never as a generation handle."""

    schema_version: int
    request_digest: str
    evidence_digest: str
    owner: str
    app_generation: str
    slot: int
    folder: str
    avd: str
    authorization: str
    folder_device: int
    folder_inode: int
    journal_sha256: str
    provider_metadata_sha256: str
    contract: str = RECEIPT_CONTRACT
    upstream_generation: None = None


def write_receipt(path: Path, receipt: LegacyRetirementReceipt, *, stage: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {**receipt.__dict__, "stage": stage}
    descriptor, name = tempfile.mkstemp(prefix="legacy-retirement-", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_receipt(path: Path) -> tuple[LegacyRetirementReceipt, str] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as error:
        raise ValueError("legacy_receipt_corrupt") from error
    try:
        stage = data.pop("stage")
        receipt = LegacyRetirementReceipt(**data)
        valid = (
            receipt.schema_version == 1
            and receipt.contract == RECEIPT_CONTRACT
            and receipt.upstream_generation is None
            and stage in {STAGE_PREPARED, STAGE_RETIRED}
        )
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError("legacy_receipt_incomplete") from error
    if not valid:
        raise ValueError("legacy_receipt_incomplete")
    return receipt, stage

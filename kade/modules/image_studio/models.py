from dataclasses import dataclass
from pathlib import Path

@dataclass
class Capture:
    photo_id: str
    status: str
    raw_master: Path | None
    preview: Path | None

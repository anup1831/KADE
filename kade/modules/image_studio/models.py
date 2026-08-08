from dataclasses import dataclass
from pathlib import Path

@dataclass
class Capture:
    photo_id: str
    status: str
    raw_master: Path | None
    preview: Path | None

@dataclass
class ProcessResult:
    photo_id: str
    source: Path
    output: Path | None
    queue: str
    source_type: str
    size_kb: float | None
    status: str
    error: str = ""

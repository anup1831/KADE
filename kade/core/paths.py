from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
CONFIG = ROOT / "config"
REPORTS = DATA / "reports"

def ensure_directories():
    for rel in [
        "inbox",
        "backgrounds",
        "work/raw_converted",
        "work/processed",
        "work/review",
        "work/approved",
        "exports/website",
        "exports/instagram",
        "exports/facebook",
        "exports/marketplace",
        "reports",
    ]:
        (DATA / rel).mkdir(parents=True, exist_ok=True)

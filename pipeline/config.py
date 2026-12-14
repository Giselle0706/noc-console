"""Settings, column lookup and time parsing."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INTERVAL = 300  # seconds in one 5-minute slot


def load_config(path=None):
    with open(path or ROOT / "config.json", encoding="utf-8") as f:
        return json.load(f)


def find_column(header, names, required=True):
    """Return the position of the first matching column name, or None."""
    lower = [h.strip().lower() for h in header]
    for name in names:
        if name.lower() in lower:
            return lower.index(name.lower())
    if required:
        raise SystemExit(f"Missing column. Expected one of {names}, file has {header}. "
                         "Add your column name to config.json.")
    return None


def parse_time(text, naive_offset_minutes=0):
    """Text to epoch seconds (UTC). Accepts ISO 8601 or epoch numbers.

    A time without a zone is treated as UTC + naive_offset_minutes.
    """
    text = text.strip()
    if text.isdigit():
        return int(text)
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone(timedelta(minutes=naive_offset_minutes)))
    return int(dt.timestamp())


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def site_of(cell_id):
    """MH4471-2 is cell 2 of site MH4471."""
    return cell_id.rsplit("-", 1)[0]

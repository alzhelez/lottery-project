"""Read journal exports in place. Never extract or restore the backup."""

import json
from collections import Counter, defaultdict
from datetime import datetime
from zipfile import ZipFile

from .video_model import HOURS, validate


def audit(path):
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            item = archive.getinfo("journal/4x20.json")
            if item.file_size > 512 * 1024**2:
                raise ValueError("Journal over 512 MiB")
            journal = json.loads(archive.read(item))
    else:
        journal = json.loads(path.read_text(encoding="utf-8-sig"))
    if journal.get("game") != "4x20":
        raise ValueError("Expected 4x20 journal")
    counts = Counter()
    methods = defaultdict(list)
    entries = journal["entries"]
    ids = Counter(
        (e["source"], e["draw_no"]) for e in entries if e.get("status") == "checked"
    )
    for e in entries:
        source = e["source"]
        no = e["draw_no"]
        if e.get("status") != "checked":
            counts["not_checked"] += 1
            continue
        if ids[source, no] != 1:
            counts["duplicate"] += 1
            continue
        try:
            dt = datetime.strptime(e["draw_date"], "%d.%m.%Y %H:%M")
            made = datetime.fromisoformat(e["made_at"])
            if not (e.get("retro") or journal.get("retro")) and made >= dt:
                counts["late"] += 1
                continue
        except (ValueError, TypeError, KeyError):
            counts["date_error"] += 1
            continue
        if dt.hour not in HOURS or dt.minute or e.get("mechanism") == "R":
            counts["other_slot_or_rng"] += 1
            continue
        if not validate(e.get("numbers") or []) or not validate(e.get("actual") or []):
            counts["format"] += 1
            continue
        hits = sum(len(set(a) & set(b)) for a, b in zip(e["actual"], e["numbers"]))
        if hits != e.get("hits"):
            counts["incorrect_hits"] += 1
        kind = "retro" if e.get("retro") or journal.get("retro") else "live"
        methods[f"{kind}/{source}"].append(hits)
    return {
        "entries": len(entries),
        "checks": dict(counts),
        "methods": {
            k: {
                "n": len(v),
                "mean": sum(v) / len(v),
                "max": max(v),
                "histogram": dict(Counter(v)),
            }
            for k, v in methods.items()
        },
    }

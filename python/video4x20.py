"""Local video workflow, isolated from the web server and the text models."""

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from lottery.fsutil import write_text
from lottery.video_model import HOURS, MSK, fit, forecast, schedule_times, verified


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, data):
    write_text(path, json.dumps(data, ensure_ascii=False, allow_nan=False))


def batch(root, folder, cfg, limit, retry):
    import cv2
    from lottery.video_capture import process

    cv2.setNumThreads(1)
    if not shutil.which("ffmpeg") or (
        not cfg.get("studio") and not shutil.which(cfg["tesseract"])
    ):
        raise SystemExit("Check ffmpeg and tesseract paths")
    if folder.resolve() in (root.resolve(), (root / "clips").resolve()):
        raise SystemExit("Keep originals separate from output")
    (root / "clips").mkdir(exist_ok=True)
    files = {}
    for p in folder.iterdir():
        if (
            p.suffix.lower() in {".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v"}
            and p.stem.isdecimal()
        ):
            no = int(p.stem)
            if no in files:
                raise ValueError(f"Duplicate draw {no}")
            files[no] = p
    if not files:
        raise SystemExit("No numbered videos found")
    done = 0
    for no, path in sorted(files.items()):
        rec = root / "records" / f"{no}.json"
        clip = root / "clips" / f"{no}.mp4"
        stat = path.stat()
        key = [str(path.resolve()), stat.st_size, stat.st_mtime_ns, cfg, "game-v2"]
        if rec.exists():
            old = read(rec)
            if old.get("key") == key:
                if old.get("error") and not retry:
                    continue
                if (
                    not old.get("error")
                    and clip.exists()
                    and (old.get("numbers") or not retry)
                ):
                    continue
        if limit and done >= limit:
            break
        done += 1
        try:
            data = process(path, clip, cfg)
            if (
                path.stat().st_size != stat.st_size
                or path.stat().st_mtime_ns != stat.st_mtime_ns
            ):
                raise ValueError("File changed during scan")
            save(rec, dict(key=key, **data))
            print(
                no,
                data["start"],
                data["end"],
                data["numbers"] or "review OCR",
                flush=True,
            )
        except (OSError, ValueError, subprocess.SubprocessError, cv2.error) as exc:
            save(rec, {"error": str(exc), "key": key})
            print(no, "review", exc, flush=True)


def train(root, now, schedule):
    rows, issues = verified(root, schedule, now)
    save(root / "review.json", issues)
    if not rows:
        raise ValueError("No verified draws, check review.json")
    path = root / "model.json"
    state = fit(rows, read(path) if path.exists() else None)
    save(path, state)
    stats = {
        "verified": len(rows),
        "review": len(issues),
        "pairs": state["pairs"],
        "evaluated": len(state["metrics"]),
        "uniform_hits": 1.6,
        "uniform_mse": 0.16,
    }
    if state["metrics"]:
        _, hits, freq, mse, clock = np.mean(state["metrics"], axis=0)
        stats.update(hits=hits, frequency_hits=freq, mse=mse, clock_hits=clock)
    save(root / "report.json", stats)
    print(stats, flush=True)
    return state


def due(now):
    for hour in HOURS:
        dt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if 600 <= (dt - now).total_seconds() <= 900:
            return dt
    return None


def next_day_preview(state, now, schedule):
    day = now + timedelta(days=1)
    preview, skipped = [], []
    for hour in HOURS:
        target = day.replace(hour=hour, minute=0, second=0, microsecond=0)
        try:
            preview.append(forecast(state, target, schedule))
        except ValueError as exc:
            skipped.append({"target": target.isoformat(), "reason": str(exc)})
    return {"made_at": now.isoformat(), "preview": preview, "skipped": skipped}


def tick(root):
    now = datetime.now(MSK)
    dt = due(now)
    if not dt:
        return
    path = root / "forecasts" / f"{dt:%Y%m%d-%H%M}.json"
    if path.exists():
        return
    schedule = schedule_times()
    state = train(root, now, schedule)
    result = forecast(state, dt, schedule)
    made = datetime.now(MSK)
    if due(made) == dt:
        save(path, dict(made_at=made.isoformat(), **result))
        print(result, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    config = sub.add_parser("layout")
    config.add_argument("video", type=Path)
    config.add_argument("moving", type=float)
    config.add_argument("board", type=float)
    scan = sub.add_parser("scan")
    scan.add_argument("folder", type=Path)
    scan.add_argument("--limit", type=int)
    scan.add_argument("--retry", action="store_true")
    sub.add_parser("audit").add_argument("backup", type=Path)
    watch = sub.add_parser("watch")
    watch.add_argument("--folder", type=Path)
    for name in ("train", "tomorrow"):
        sub.add_parser(name)
    args = parser.parse_args()
    root = args.work
    root.mkdir(exist_ok=True, parents=True)
    cfg = root / "layout.json"
    if args.action in ("scan", "watch") and not cfg.exists():
        from lottery.studio import PROFILE

        save(cfg, PROFILE)
    if args.action == "audit":
        from lottery.video_audit import audit

        result = audit(args.backup)
        save(root / "journal-audit.json", result)
        print(result)
    elif args.action == "layout":
        from lottery.video_capture import layout

        save(cfg, layout(args.video, args.moving, args.board))
    elif args.action == "scan":
        batch(root, args.folder, read(cfg), args.limit, args.retry)
    elif args.action == "watch":
        if args.folder:
            if not cfg.exists() or not args.folder.is_dir():
                raise SystemExit("Check layout and folder")
            worker = None
            next_run = 0
        while True:
            try:
                if (
                    args.folder
                    and time.monotonic() >= next_run
                    and (worker is None or worker.poll() is not None)
                ):
                    worker = subprocess.Popen(
                        [
                            sys.executable,
                            __file__,
                            "--work",
                            str(root),
                            "scan",
                            str(args.folder),
                        ]
                    )
                    next_run = time.monotonic() + 300
                tick(root)
            except (ValueError, OSError) as exc:
                print(datetime.now(MSK), exc, flush=True)
            time.sleep(20)
    else:
        now = datetime.now(MSK)
        schedule = schedule_times()
        state = train(root, now, schedule)
        if args.action == "tomorrow":
            day = now + timedelta(days=1)
            report = next_day_preview(state, now, schedule)
            save(root / f"preview-{day:%Y%m%d}.json", report)
            print(report)


if __name__ == "__main__":
    main()

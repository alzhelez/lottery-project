"""One fixed camera layout per batch. Originals are never modified."""

import subprocess
from collections import Counter

import cv2
import numpy as np

from .video_model import validate
from . import studio

HZ = 8


def crop(frame, rect):
    h, w = frame.shape[:2]
    x, y, a, b = rect
    if not (0 <= x < x + a <= 1.00001 and 0 <= y < y + b <= 1.00001):
        raise ValueError("Invalid normalized rectangle")
    return frame[round(h * y) : round(h * (y + b)), round(w * x) : round(w * (x + a))]


def read_at(cap, seconds):
    cap.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000)
    ok, frame = cap.read()
    if not ok:
        raise ValueError(f"No frame at {seconds}s")
    return frame


def layout(path, moving, board):
    cap = cv2.VideoCapture(str(path))
    try:

        def choose(t, label):
            im = read_at(cap, t)
            h, w = im.shape[:2]
            scale = min(1, 1200 / w, 740 / h)
            im = cv2.resize(im, None, fx=scale, fy=scale)
            h, w = im.shape[:2]
            x, y, a, b = cv2.selectROI(label, im, False, False)
            cv2.destroyAllWindows()
            if not a * b:
                raise ValueError("Selection cancelled")
            return [x / w, y / h, a / w, b / h]

        return {
            "drum": choose(moving, "Balls only"),
            "cells": [
                choose(board, f"Field {i // 4 + 1} - digit cell {i % 4 + 1}")
                for i in range(8)
            ],
            "threshold": 0.035,
            "offsets": [-1, 0, 1, 2, 4, 6],
            "tesseract": "tesseract",
        }
    finally:
        cap.release()


def bounds(activity, threshold):
    active = np.array(activity) > threshold
    if len(active) < HZ * 3:
        raise ValueError("Too short")
    strong = np.flatnonzero(
        np.convolve(active.astype(int), np.ones(HZ), mode="valid") >= 6
    )
    if not len(strong):
        raise ValueError("No sustained motion")
    first = strong[0] + np.flatnonzero(active[strong[0] : strong[0] + HZ])[0]
    last = strong[-1] + np.flatnonzero(active[strong[-1] : strong[-1] + HZ])[-1]
    if first < HZ or last >= len(active) - HZ:
        raise ValueError("No stationary margin, check camera or ROI")
    return float((first - 1) / HZ), float(last / HZ)


def scan(cap, cfg, fps):
    prev = None
    activity = []
    i = 0
    while cap.grab():
        if i >= round(len(activity) * fps / HZ):
            ok, frame = cap.retrieve()
            if not ok:
                raise ValueError("Decode error")
            if cfg.get("studio"):
                current = studio.activity(frame)
                activity.append(0 if prev is None else studio.change(current, prev))
                prev = current
                i += 1
                continue
            gray = cv2.cvtColor(
                cv2.resize(crop(frame, cfg["drum"]), (160, 120)), cv2.COLOR_BGR2GRAY
            )
            diff = 0 if prev is None else np.mean(cv2.absdiff(gray, prev) > 24)
            activity.append(diff)
            prev = gray
        i += 1
    if i + 2 < cap.get(cv2.CAP_PROP_FRAME_COUNT):
        raise ValueError("Incomplete recording")
    if cfg.get("studio"):
        start, end = bounds(activity, 0.27)
        return studio.refine(cap, fps, start, True), studio.refine(
            cap, fps, end + 0.25, False
        )
    return bounds(activity, cfg["threshold"])


def motion(clip, rect):
    cap = cv2.VideoCapture(str(clip))
    prev = None
    series = []
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            gray = cv2.cvtColor(
                cv2.resize(crop(frame, rect), (128, 96)), cv2.COLOR_BGR2GRAY
            )
            if prev is not None:
                flow = cv2.calcOpticalFlowFarneback(
                    prev, gray, None, 0.5, 3, 15, 3, 5, 1.2, 0
                )
                speed = np.linalg.norm(flow, axis=2)
                series.append(
                    [
                        speed.mean(),
                        np.percentile(speed, 90),
                        np.mean(speed > 0.5),
                        flow[:, :, 0].mean(),
                        flow[:, :, 1].mean(),
                    ]
                )
            prev = gray
    finally:
        cap.release()
    if len(series) < 6 or not np.isfinite(series).all():
        raise ValueError("Insufficient flow")
    return np.concatenate(
        [np.mean(part, axis=0) for part in np.array_split(series, 3)]
    ).tolist()


def ocr(frame, cfg):
    # One Tesseract call for the eight normalized cells, in block order.
    cells = []
    for rect in cfg["cells"]:
        cell = cv2.cvtColor(crop(frame, rect), cv2.COLOR_BGR2GRAY)
        h, w = cell.shape
        cell = cv2.resize(cell, (max(1, round(w * 60 / h)), 60))
        _, bw = cv2.threshold(cell, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if bw.mean() < 128:
            bw = 255 - bw
        cells.append(
            cv2.copyMakeBorder(bw, 16, 16, 15, 15, cv2.BORDER_CONSTANT, value=255)
        )
    width = max(c.shape[1] for c in cells)
    sheet = np.vstack(
        [
            np.pad(c, ((0, 0), (0, width - c.shape[1])), constant_values=255)
            for c in cells
        ]
    )
    data = cv2.imencode(".png", sheet)[1].tobytes()
    out = (
        subprocess.run(
            [
                cfg["tesseract"],
                "stdin",
                "stdout",
                "--psm",
                "6",
                "-c",
                "tessedit_char_whitelist=0123456789",
            ],
            input=data,
            capture_output=True,
            check=True,
            timeout=20,
        )
        .stdout.decode()
        .split()
    )
    if len(out) == 8 and all(i.isdigit() for i in out):
        return tuple(map(int, out))


def process(path, clip, cfg):
    cap = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not HZ <= fps <= 240:
            raise ValueError("Unsupported FPS")
        duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps
        samples = [read_at(cap, duration * t) for t in (0.25, 0.65, 0.95)]
        if not all(studio.is_game(f) for f in samples):
            raise ValueError("review_game: unknown overlay, expected 4x20")
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        start, end = scan(cap, cfg, fps)
        tmp = clip.with_suffix(".part.mp4")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-ss",
                str(start),
                "-i",
                str(path),
                "-t",
                str(end - start),
                "-an",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-preset",
                "veryfast",
                "-crf",
                "19",
                str(tmp),
            ],
            check=True,
            timeout=1800,
        )
        flow = motion(tmp, cfg["drum"])
        tmp.replace(clip)
        votes = Counter()
        for offset in (
            [-8, -18, -28] if cfg.get("studio") else sorted(set(cfg["offsets"]))
        ):
            try:
                frame = read_at(cap, (duration if cfg.get("studio") else end) + offset)
            except ValueError:
                continue
            result = studio.result(frame) if cfg.get("studio") else ocr(frame, cfg)
            if result and validate([result[:4], result[4:]]):
                votes[result] += 1
        numbers = None
        if len(votes) == 1 and max(votes.values()) >= 2:
            result = next(iter(votes))
            numbers = [list(result[:4]), list(result[4:])]
        return {
            "game": "4x20",
            "start": start,
            "end": end,
            "motion": flow,
            "numbers": numbers,
            "votes": [(list(k), v) for k, v in votes.items()],
        }
    finally:
        cap.release()

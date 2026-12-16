"""Fixed full-HD broadcast, coordinates relative to a 1920 × 1080 frame."""

import cv2
import numpy as np

PROFILE = {"studio": 1, "drum": [0.02, 0.18, 0.96, 0.69]}


def is_game(frame):
    # Yellow 4 and 20 in the centre of the result bar, independent of title.
    bar = cv2.resize(frame, (1920, 1080))[855:925, 930:1080]
    yellow = cv2.inRange(bar, (0, 130, 165), (140, 255, 255))
    grid = cv2.resize(yellow, (15, 7), interpolation=cv2.INTER_AREA)
    expected = np.array(
        [
            [int(v) for v in row]
            for row in (
                "000000000000000",
                "000000000110000",
                "001000000021120",
                "011000000111010",
                "021210000211120",
                "022210000000100",
                "000100000000000",
            )
        ]
    )
    return np.mean(np.abs(grid // 100 - expected)) < 0.13


def glyphs(frame):
    bar = cv2.resize(frame, (1920, 1080))[760:, 400:1600]
    gray = cv2.cvtColor(bar, cv2.COLOR_BGR2GRAY)
    for x in (105, 202, 299, 396, 788, 885, 982, 1079):
        cell = gray[119:193, x - 37 : x + 37]
        flat = cv2.warpAffine(cell, cv2.getRotationMatrix2D((37, 37), 13, 1), (74, 74))
        mask = cv2.threshold(flat[20:54, 14:60], 145, 255, cv2.THRESH_BINARY)[1]
        parts = cv2.connectedComponentsWithStats(mask)[2][1:]
        yield [
            cv2.resize(
                mask[y : y + h, x : x + w], (10, 12), interpolation=cv2.INTER_AREA
            )
            for x, y, w, h, area in sorted(parts, key=lambda p: p[0])
            if h >= 18 and area >= 65
        ]


def result(frame):
    values = []
    for digits in glyphs(frame):
        if not 1 <= len(digits) <= 2:
            return None
        value = 0
        for glyph in digits:
            scores = sorted(
                (np.mean(np.abs(glyph.astype(float) / 255 - ref)), i)
                for i, ref in enumerate(DIGITS)
            )
            if scores[0][0] > 0.24 or scores[1][0] - scores[0][0] < 0.025:
                return None
            value = value * 10 + scores[0][1]
        values.append(int(value))
    return tuple(values)


def activity(frame):
    small = cv2.resize(frame, (480, 270))[50:255]
    b, _, r = cv2.split(small)
    return r.astype(np.int16) - b


def change(a, b):
    # Ignore common exposure shifts and graphics between the drums.
    diff = np.abs(a - b)
    left, right = (diff[:, x : x + 180].mean() for x in (20, 280))
    return abs(left - right)


# Binary 10 × 12 digit masks, 0 to 9. Six approximated by rotated nine.
DIGITS = np.unpackbits(
    np.frombuffer(
        bytes.fromhex(
            "1f1fe7ffcff1fc7f1fc7f3dfe3f878"
            "6fbffffc3e0f87e0f83e0f83e0fc3f"
            "3f3feff91e0781c1f0f8781ffffdff"
            "7fbfeff83c0e07e1fc0f03dffff9f8"
            "0e0381c060381cc773fefffff0701c"
            "7f9fe7f9c07e1fe7fc0f01dffff9fc"
            "1f8fe7fbc0f63fefffcff1dff7f8fc"
            "fffffffb8ec781c0f0381e0781c060"
            "3f1fefffcf7fdfe7fbc7f1fff7f8fc"
            "3f1feffb8ff3fff7fc6f03dfe7f1f8"
        ),
        dtype=np.uint8,
    )
).reshape(10, 12, 10)


def refine(cap, fps, edge, first):
    """Refine the coarse boundary using the left release and right settling."""
    start = max(0, round((edge - 0.8) * fps))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    lag = max(1, round(0.16 * fps))
    frames = []
    moving = []
    for i in range(round(2.4 * fps)):
        ok, frame = cap.read()
        if not ok:
            break
        x = 80 if first else 1080
        roi = cv2.resize(frame, (1920, 1080))[200:1060, x : x + 740]
        b, _, r = cv2.split(roi)
        signal = r.astype(np.int16) - b
        if len(frames) == lag:
            diff = np.abs(signal - frames.pop(0))
            if np.count_nonzero(diff > 32) > 650:
                moving.append(start + i)
        frames.append(signal)
    if not moving:
        raise ValueError("Uncertain motion boundary")
    return (moving[0] - 1 if first else moving[-1] + 1) / fps

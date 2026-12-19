"""Causal 4x20 method eligibility, tracked separately from the training history."""
from collections import Counter, defaultdict, deque
from datetime import datetime

from .binary_analysis import installation_for

WINDOW = 100
MIN_OBSERVATIONS = 30
SLOTS = {"10:00", "12:00", "14:00", "16:00", "18:00", "22:00"}


def segment(no, mechanism=None, date=""):
    if not mechanism and date:
        mechanism = "L" if date.split()[-1][:5] in SLOTS else "R"
    if mechanism == "R":
        return "R"
    return installation_for(no) if mechanism == "L" else None


class Selection:
    def __init__(self):
        self.samples = defaultdict(lambda: deque(maxlen=WINDOW))

    def observe(self, group, source, hits):
        if group and isinstance(hits, int) and 0 <= hits <= 8:
            self.samples[group, source].append(hits)

    def excluded(self, group, source):
        values = self.samples.get((group, source), ())
        return len(values) >= MIN_OBSERVATIONS and 2 * sum(values) <= 3 * len(values)

    def report(self):
        result = {}
        for (group, source), values in sorted(self.samples.items()):
            result.setdefault(group, {})[source] = {
                "n": len(values), "mean": sum(values) / len(values),
                "excluded": self.excluded(group, source),
            }
        return result

    @classmethod
    def from_entries(cls, entries, before):
        policy = cls()
        rows = [e for e in entries if e.get("status") == "checked" and not e.get("retro")
                and e["draw_no"] < before]
        counts = Counter((e["source"], e["draw_no"]) for e in rows)
        for e in sorted(rows, key=lambda e: e["draw_no"]):
            no, source = e["draw_no"], e["source"]
            if counts[source, no] != 1:
                continue
            try:
                dt = datetime.strptime(e["draw_date"], "%d.%m.%Y %H:%M")
                if datetime.fromisoformat(e["made_at"]) >= dt:
                    continue
                actual, picks = e["actual"], e["numbers"]
                if not all(len(pair) == 2 and all(len(b) == len(set(b)) == 4 and
                           all(type(n) is int and 1 <= n <= 20 for n in b) for b in pair)
                           for pair in (actual, picks)):
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            hits = sum(len(set(a) & set(b)) for a, b in zip(actual, picks))
            policy.observe(segment(no, e.get("mechanism"), e["draw_date"]), source, hits)
        return policy

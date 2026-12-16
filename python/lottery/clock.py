"""Naive Moscow wall time for the legacy journal and draw strings."""
from datetime import datetime, timedelta, timezone

MSK = timezone(timedelta(hours=3))


def moscow(timestamp=None):
    value = datetime.now(MSK) if timestamp is None else datetime.fromtimestamp(timestamp, MSK)
    return value.replace(tzinfo=None)

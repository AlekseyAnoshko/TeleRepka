"""Runtime snapshot contract shared by the workers and Flask."""

import json
import math
import time
from pathlib import Path

CACHE_DIR = Path("/run/telerepka-sensors")
FIELDS = {"bme280": ("temperature", "humidity", "pressure"), "mhz19b": ("co2",)}
MAX_AGE = 30


def read_snapshot(directory=CACHE_DIR):
    now = time.monotonic()
    result = {}
    for sensor, fields in FIELDS.items():
        result.update(dict.fromkeys(fields))
        try:
            with (directory / f"{sensor}.json").open() as stream:
                snapshot = json.loads(stream.read(4096))
            age = now - snapshot["sampled_at"]
            if snapshot["version"] == 1 and 0 <= age <= MAX_AGE:
                values = snapshot["values"]
                for field in fields:
                    value = values[field]
                    if type(value) in (int, float) and math.isfinite(value):
                        result[field] = value
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            continue
    return result

"""Poll exactly one physical sensor; supervised independently by systemd."""

import argparse
import json
import logging
import math
import os
import socket
import tempfile
import time
from pathlib import Path

import sensors
from sensor_cache import CACHE_DIR, FIELDS

READERS = {"bme280": sensors.read_bme280, "mhz19b": lambda: (sensors.read_mhz19b(),)}
LOGGER = logging.getLogger(__name__)


def notify(message):
    address = os.environ.get("NOTIFY_SOCKET")
    if address:
        if address.startswith("@"):
            address = "\0" + address[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
            client.settimeout(1)
            client.sendto(message.encode(), address)


def publish(sensor, snapshot):
    with tempfile.NamedTemporaryFile(mode="w", dir=CACHE_DIR, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(snapshot, stream, allow_nan=False)
            stream.flush()
            os.chmod(temporary, 0o644)
            temporary.replace(CACHE_DIR / f"{sensor}.json")
        finally:
            temporary.unlink(missing_ok=True)


def run(sensor, interval):
    snapshot = {"version": 1, "sampled_at": None, "values": {}, "failures": 0}
    notify("READY=1")
    while True:
        try:
            values = READERS[sensor]()
            valid = all(value is not None and math.isfinite(value) for value in values)
        except Exception as exc:
            LOGGER.debug("Sensor read failed: %s", type(exc).__name__)
            valid = False
        failures = snapshot["failures"]
        if valid:
            if failures:
                LOGGER.info("%s available again after %d failed reads", sensor, failures)
            snapshot.update(sampled_at=time.monotonic(), values=dict(zip(FIELDS[sensor], values)), failures=0)
        else:
            if not failures:
                LOGGER.warning("%s unavailable", sensor)
            snapshot["failures"] += 1
        snapshot["observed_at"] = time.monotonic()
        publish(sensor, snapshot)
        notify("WATCHDOG=1")
        delay = min(max(interval, 60), interval * 2 ** min(max(snapshot["failures"] - 1, 0), 6))
        time.sleep(delay)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sensor", choices=FIELDS)
    parser.add_argument("--interval", type=float, default=5)
    args = parser.parse_args()
    if not 1 <= args.interval <= 30:
        parser.error("--interval must be between 1 and 30 seconds")
    logging.basicConfig(level=logging.INFO)
    logging.getLogger(sensors.__name__).setLevel(logging.ERROR)
    run(args.sensor, args.interval)

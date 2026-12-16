"""Restore one checked snapshot and stage the same public JSON bytes for both branches."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import build_data as builder

# Geocoding inputs, local caches and any unexpected files must stay private.
PUBLIC = ("club_rides.json", "status.json", "races.json", "weather.json",
          "detailed_weather.json", "clubs.json")
REF = "refs/heads/data"


def invalid_number(_):
    raise ValueError("non-finite JSON number")


def verify(files, *, restoring=False):
    parsed = {name: json.loads(raw, parse_constant=invalid_number) for name, raw in files.items()}
    rides, status = parsed["club_rides.json"], parsed["status.json"]
    if not isinstance(rides, list) or not isinstance(status, dict) or status.get("rides_total") != len(rides):
        raise ValueError("inconsistent ride count")
    generated = builder.parse_iso(status["generated_at"]).timestamp()
    # The original data branch predates both per-club checks and content hashes.
    legacy = restoring and "rides_sha256" not in status and "sources" not in status
    if not legacy and hashlib.sha256(files["club_rides.json"]).hexdigest() != status.get("rides_sha256"):
        raise ValueError("ride digest mismatch")

    ids = set()
    counts, retained = Counter(), Counter()
    for ride in rides:
        # validate_ride sanitizes links in memory. Staging preserves the original bytes.
        links = {key: ride.get(key) for key in ("url", "signup_url")}
        builder.validate_ride(ride)
        if not ride.get("id") or ride["id"] in ids:
            raise ValueError("missing or duplicate ride ID")
        ids.add(ride["id"])
        if legacy:
            continue
        if any(ride.get(key) != original for key, original in links.items()):
            raise ValueError("unsafe event link")
        if builder.private_record(ride) or builder.cancelled(ride) or not builder.publishable(ride, generated):
            raise ValueError("nonpublic, expired or cancelled ride")
        if type(ride["unverified"]) is not bool or (ride["unverified"] and ride.get("route")):
            raise ValueError("invalid ride verification")
        counts[ride["feed_key"]] += 1
        retained[ride["feed_key"]] += int(ride["unverified"])

    if not legacy:
        if not isinstance(status["sources"], list) or status["rides_unverified"] != sum(retained.values()):
            raise ValueError("invalid source report")
        seen = set()
        for source in status["sources"]:
            key = source["key"]
            if (key in seen or source["state"] not in ("ok", "empty", "disabled", "failed")
                    or (source["state"] in ("empty", "disabled") and counts[key])
                    or source["count"] != counts[key] or source["retained"] != retained[key]
                    or retained[key] != (counts[key] if source["state"] == "failed" else 0)):
                raise ValueError("inconsistent source report")
            seen.add(key)
        if counts.keys() - seen:
            raise ValueError("ride without source report")


def git(*args):
    return subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL).stdout


def restore(root):
    try:
        git("ls-remote", "--exit-code", "--refs", "origin", REF)
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 2:  # server reachable, no matching ref
            return ""
        raise
    git("fetch", "--depth=1", "--no-tags", "origin", REF)
    revision = git("rev-parse", "--verify", "FETCH_HEAD").decode().strip()
    names = git("ls-tree", "--name-only", revision).decode().splitlines()
    files = {name: git("show", f"{revision}:{name}") for name in PUBLIC if name in names}
    verify(files, restoring=True)
    for name, raw in files.items():
        (root / "data" / name).write_bytes(raw)
    return revision


def stage(root):
    files = {name: (root / "data" / name).read_bytes() for name in PUBLIC}
    verify(files)
    # Never reuse staging directories that might contain additional files.
    (root / "_site").mkdir()
    for target in (root / "_data", root / "_site" / "data"):
        target.mkdir()
        for name, raw in files.items():
            (target / name).write_bytes(raw)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["restore"]:
            print("previous=" + restore(Path.cwd()))
        elif sys.argv[1:] == ["stage"]:
            stage(Path.cwd())
        else:
            sys.exit("Expected restore or stage")
    except (subprocess.CalledProcessError, KeyError, ValueError, TypeError, OSError,
            AttributeError, IndexError, OverflowError):
        # Never print branch URLs, raw payloads or provider errors in public logs.
        sys.exit("Snapshot check failed. Existing publications were left untouched.")

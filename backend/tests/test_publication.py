"""Local-only release checks. Git responses and all ride records are synthetic."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_publication as release  # noqa: E402


class Publication(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.ride = dict(id="one", source="Ride with GPS", club_name="Club", title="Café",
                         date="2026-12-16 10:00", starts_at="2026-12-16T10:00:00-07:00",
                         starting_location=[39.75, -105], route=[], has_route=False, feed_key="north",
                         verified_at="2026-12-15T17:00:00-07:00", unverified=False)

    def snapshot(self, rides, legacy=False):
        raw = json.dumps(rides, ensure_ascii=False).encode()
        status = dict(generated_at="2026-12-15T18:00:00-07:00", rides_total=len(rides))
        if not legacy:
            retained = sum(r["unverified"] for r in rides)
            source = dict(key="north", count=len(rides), retained=retained,
                          state="failed" if retained else "ok" if rides else "empty")
            status.update(rides_unverified=retained, sources=[source],
                          rides_sha256=hashlib.sha256(raw).hexdigest())
        return {"club_rides.json": raw, "status.json": json.dumps(status).encode()}

    def restore(self, files):
        revision = "a" * 40
        def fake_git(cmd, *args):
            if cmd == "rev-parse":
                return revision.encode()
            if cmd == "ls-tree":
                return "\n".join(files).encode()
            if cmd == "show":
                commit, name = args[0].split(":")
                self.assertEqual(commit, revision)
                return files[name]
            self.assertIn(cmd, ("ls-remote", "fetch"))
        with patch.object(release, "git", side_effect=fake_git):
            self.assertEqual(release.restore(self.root), revision)

    def test_cold_start_requires_a_confirmed_absent_ref(self):
        with patch.object(release, "git", side_effect=subprocess.CalledProcessError(2, "ls-remote")):
            self.assertEqual(release.restore(self.root), "")
        for results in ([subprocess.CalledProcessError(128, "ls-remote")],
                        [b"branch", subprocess.CalledProcessError(2, "fetch")]):
            with patch.object(release, "git", side_effect=results), self.assertRaises(subprocess.CalledProcessError):
                release.restore(self.root)

    def test_partial_or_mixed_restore_does_not_overwrite_any_file(self):
        target = self.data / "club_rides.json"
        target.write_bytes(b"keep")
        files = self.snapshot([self.ride])
        for partial in ({"club_rides.json": b"[]"}, {"status.json": b"{}"},
                        {**files, "club_rides.json": b"[]"},
                        {**files, "club_rides.json": files["club_rides.json"] + b" "},
                        {**files, "status.json": b"{"}):
            with self.assertRaises((KeyError, ValueError)):
                self.restore(partial)
            self.assertEqual(target.read_bytes(), b"keep")

    def test_legacy_can_seed_a_build_but_cannot_ship_as_a_new_release(self):
        files = self.snapshot([self.ride], legacy=True)
        self.restore({**files, "geocache.json": b"private"})
        self.assertEqual((self.data / "club_rides.json").read_bytes(), files["club_rides.json"])
        self.assertFalse((self.data / "geocache.json").exists())
        with self.assertRaises(ValueError):
            release.verify(files)

    def test_checked_empty_or_retained_ride_can_ship(self):
        release.verify(self.snapshot([]))
        release.verify(self.snapshot([dict(self.ride, unverified=True)]))

    def test_unsafe_link_rejects_original_bytes_before_staging(self):
        for name in ("races.json", "weather.json", "detailed_weather.json", "clubs.json"):
            (self.data / name).write_bytes(b"{}")
        for field in ("url", "signup_url"):
            for url in ("file:///private.ics", "https://name:secret@fixture.invalid/path",
                        "https://fixture.invalid/signup?token=secret"):
                files = self.snapshot([{**self.ride, field: url}])
                for name, raw in files.items():
                    (self.data / name).write_bytes(raw)
                with self.assertRaises(ValueError):
                    release.stage(self.root)
                self.assertFalse((self.root / "_site").exists())
                self.assertFalse((self.root / "_data").exists())
        safe = dict(self.ride, url="https://fixture.invalid/event", signup_url="https://fixture.invalid/form")
        release.verify(self.snapshot([safe]))

    def test_reject_inconsistent_history_and_invalid_new_records(self):
        for rides in ([self.ride, self.ride], [dict(self.ride, cancelled=True)], [dict(self.ride, private=True)],
                      [dict(self.ride, verified_at="2026-12-14T18:00:00-07:00")],
                      [dict(self.ride, unverified=True, route=[[39.75, -105]])],
                      [dict(self.ride, feed_key="wrong")]):
            with self.assertRaises(ValueError):
                release.verify(self.snapshot(rides))

    def test_cold_build_without_geocache_stages_a_real_empty_publication(self):
        config = self.root / "clubs.json"
        config.write_text(json.dumps({"days_ahead": 7, "clubs": [
            {"source": "rwgps", "id": 10, "name": "North"}]}))
        for filename in ("races.json", "weather.json", "detailed_weather.json"):
            (self.data / filename).write_bytes(b"[]" if filename == "races.json" else b"{}")
        builder = release.builder
        with patch.object(sys, "argv", ["build", "--out", str(self.data), "--config", str(config),
                                        "--only", "rides"]), \
             patch.object(builder, "_geocode_cache", {}), patch.object(builder, "strava_token", return_value=None), \
             patch.object(builder, "http_get", return_value={"groups": []}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(builder.main(), 0)
        self.assertFalse((self.data / "geocache.json").exists())
        release.stage(self.root)
        self.assertEqual((self.root / "_data/club_rides.json").read_bytes(), b"[]")
        status = json.loads((self.root / "_site/data/status.json").read_bytes())
        self.assertEqual(status["sources"][0]["state"], "empty")

    def test_both_publications_exclude_geocache_and_unexpected_files(self):
        files = {"races.json": b"[]", "weather.json": b"{}", "clubs.json": b"[]",
                 "detailed_weather.json": b"{}", **self.snapshot([self.ride])}
        for name, raw in {**files, "geocache.json": b"private", "extra.json": b"private"}.items():
            (self.data / name).write_bytes(raw)
        release.stage(self.root)
        for directory in (self.root / "_data", self.root / "_site" / "data"):
            self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()}, files)

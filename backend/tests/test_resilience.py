"""Offline refresh fixtures. Every URL, ride and provider response here is synthetic."""
import contextlib
import datetime as dt
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_data as b  # noqa: E402


class Refresh(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.start = dt.datetime(2026, 10, 31, 6, tzinfo=b.TZ)
        self.cfg = {"days_ahead": 7, "regions": {"denver": {"center": [39.75, -105], "radius_mi": 20}},
                    "clubs": [{"name": name, "id": i, "source": "rwgps"}
                              for i, name in enumerate(["North", "South"], start=1)]}

    def cycle(self, hours, north, south=()):
        (self.root / "config.json").write_text(json.dumps(self.cfg))
        def fetch(club, *args):
            result = north if club["name"] == "North" else south
            if isinstance(result, Exception):
                raise result
            return [b.make_ride("Ride with GPS", club, title, self.start + dt.timedelta(hours=offset),
                                "https://ridewithgps.com/events/" + title, [39.75, -105], None,
                                None, None, [], 17) for title, offset in result]
        now = (self.start.astimezone(dt.timezone.utc) + dt.timedelta(hours=hours)).astimezone(b.TZ)
        with patch.object(sys, "argv", ["build", "--config", str(self.root / "config.json"),
                                        "--out", str(self.root), "--only", "rides"]), \
             patch.object(b, "now_local", return_value=now), patch.object(b, "strava_token", return_value=None), \
             patch.object(b, "fetch_rwgps_club", side_effect=fetch), \
             patch.object(b, "http_get", side_effect=AssertionError("No network")), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(b.main(), 0)
        self.log = out.getvalue()
        self.status = json.loads((self.root / "status.json").read_text())
        return json.loads((self.root / "club_rides.json").read_text())

    def test_outage_and_recovery(self):
        first = self.cycle(0, [("Loop", 30)], [("Old", 32)])[0]
        missing = TimeoutError("https://private.invalid/?token=secret")
        rides = self.cycle(1, missing, [("Fresh", 32)])
        self.assertEqual([r["title"] for r in rides], ["Loop", "Fresh"])
        self.assertTrue(rides[0]["unverified"])
        self.assertFalse(rides[1]["unverified"])
        self.assertEqual(first["verified_at"], rides[0]["verified_at"])
        self.assertEqual(self.status["sources"][0]["state"], "failed")
        self.assertEqual(self.status["sources"][0]["retained"], 1)
        self.assertNotIn("secret", json.dumps(self.status) + self.log)
        moved = self.cycle(3, [("Loop", 55)])
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0]["id"], first["id"])
        self.assertFalse(moved[0]["unverified"])
        self.assertNotEqual(moved[0]["date"], first["date"])
        self.assertEqual(self.cycle(4, []), [])
        self.assertEqual(self.status["sources"][0]["state"], "empty")
        self.assertEqual(self.cycle(5, missing), [])

    def test_no_resurrection_or_ttl_extension_across_dst(self):
        self.cycle(0, [("Early", 1), ("Late", 50)])
        error = TimeoutError()
        self.assertEqual([r["title"] for r in self.cycle(2, error)], ["Late"])
        self.assertEqual(len(self.cycle(23, error)), 1)
        # Clocks have turned back. The cached 06:00 MDT entry expires at 05:00 MST.
        self.assertEqual(self.cycle(24, error), [])
        self.assertEqual(self.status["sources"][0]["retained"], 0)
        self.assertEqual(self.status["sources"][0]["last_success"], self.start.isoformat())

    def test_live_duplicate_beats_fallback(self):
        self.cycle(0, [("Same", 30)])
        rides = self.cycle(1, TimeoutError(), [("Same", 30)])
        self.assertEqual([r["club_name"] for r in rides], ["South"])

    def test_cancellation_and_disabled_sources(self):
        self.cycle(0, [("Loop", 40)])
        self.assertEqual(self.cycle(1, [("Cancelled ride", 40)]), [])
        self.cycle(2, [("Loop", 40)])
        self.cfg["clubs"][0]["enabled"] = False
        self.assertEqual(self.cycle(3, TimeoutError()), [])

    def test_malformed_payloads_are_not_empty_successes(self):
        day = self.start.date()
        for payload in ({}, {"error": "unavailable"}, {"groups": "bad"}):
            with patch.object(b, "http_get", return_value=payload), self.assertRaises(ValueError):
                b.fetch_rwgps_club(self.cfg["clubs"][0], self.cfg, day, day, {})
        with patch.object(b, "http_get", return_value=b"<html>maintenance</html>"), self.assertRaises(ValueError):
            b.fetch_meetup_group(self.cfg["clubs"][0], self.cfg, day, day, {})
        with patch.object(b, "http_get", return_value={"groups": []}):
            self.assertEqual(b.fetch_rwgps_club(self.cfg["clubs"][0], self.cfg, day, day, {}), [])

    def test_rwgps_start_pin_and_cancellation(self):
        event = {"starts_at": self.start.isoformat(), "slug": "45-test", "name": "Morning ride"}
        listing = {"groups": [{"name": "Upcoming", "items": [event]}]}
        details = {"computed_lat": 39.75, "computed_lng": -105, "routes": []}
        day = self.start.date()
        with patch.object(b, "http_get", side_effect=[listing, {"event": details}]):
            rides = b.fetch_rwgps_club(self.cfg["clubs"][0], self.cfg, day, day, {})
        self.assertEqual(len(rides), 1)
        self.assertEqual(rides[0]["route"], [])
        self.assertEqual(rides[0]["starting_location"], [39.75, -105])
        with patch.object(b, "http_get", side_effect=[listing, {"event": dict(details, status="canceled")}]):
            self.assertEqual(b.fetch_rwgps_club(self.cfg["clubs"][0], self.cfg, day, day, {}), [])

    def test_missing_provenance_never_extends_a_cached_ride(self):
        self.cycle(0, [("Loop", 32)])
        path = self.root / "club_rides.json"
        rides = json.loads(path.read_text())
        rides[0].pop("verified_at")
        path.write_text(json.dumps(rides))
        self.assertEqual(self.cycle(1, TimeoutError()), [])

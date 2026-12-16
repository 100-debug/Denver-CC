"""Offline refresh fixtures. Every URL, ride and provider response here is synthetic."""
import contextlib
import datetime as dt
import hashlib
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
        self.assertEqual(self.status["sources"][0]["reason"], "timeout")
        self.assertEqual(self.status["rides_sha256"],
                         hashlib.sha256((self.root / "club_rides.json").read_bytes()).hexdigest())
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
        original = self.cycle(0, [("Same", 30)])[0]
        rides = self.cycle(1, TimeoutError(), [("Same", 30)])
        self.assertEqual([r["club_name"] for r in rides], ["South"])
        self.assertEqual(original["id"], rides[0]["id"])
        self.assertEqual([s["count"] for s in self.status["sources"]], [0, 1])

    def test_expired_even_if_returned_by_healthy_feed(self):
        rides = self.cycle(2, [("Early", 1), ("Late", 30)])
        self.assertEqual([r["title"] for r in rides], ["Late"])

    def test_dst_repeated_hour_respects_original_offset(self):
        early = dt.datetime(2026, 11, 1, 1, 30, tzinfo=b.TZ)
        late = early.replace(fold=1)
        rides = [b.make_ride("Ride with GPS", self.cfg["clubs"][0], "Late ride", start,
                             "https://example.org/ride", [39.75, -105], None, None, None, [], None)
                 for start in [early, late]]
        for r in rides:
            r["verified_at"] = self.start.isoformat()
        now = early.replace(minute=45)
        kept = list(b.retain_upcoming(rides, now, now.date()))
        self.assertEqual([r["starts_at"] for r in kept], ["2026-11-01T01:30:00-07:00"])
        self.assertNotEqual(rides[0]["id"], rides[1]["id"])
        # A fabricated local time during spring forward must not be silently moved to 03:30.
        with self.assertRaises(ValueError):
            b.ride_start({"date": "2027-03-14 02:30"})

    def provider_cycle(self, responses, prior=(), hour=0):
        """Exercise real adapters while replacing only the HTTP boundary."""
        with patch.object(b, "now_local", return_value=self.start + dt.timedelta(hours=hour)), \
             patch.object(b, "strava_token", return_value="fixture"), \
             patch.object(b, "http_get", side_effect=responses), \
             patch.object(b, "osm_surfaces", return_value=None), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rides, _, failures, warnings, reports = b.build_rides(self.cfg, prior_rides=prior)
        self.log = out.getvalue() + json.dumps([failures, warnings, reports])
        self.reports = reports
        return rides

    def test_rwgps_mixed_cancellation_and_error_then_route_recovery(self):
        self.cfg["clubs"] = self.cfg["clubs"][:1]
        def listing(*items):
            return {"groups": [{"name": "Upcoming", "items": list(items)}]}
        first = {"starts_at": "2026-11-01T09:00:00-07:00", "slug": "42-loop", "name": "Loop"}
        second = dict(first, slug="53-park", name="Park")
        details = {"event": {"computed_lat": 39.75, "computed_lng": -105, "routes": [{"id": 7}]}}
        unavailable = TimeoutError("https://private.invalid/?token=secret")
        before = self.provider_cycle([listing(first, second), details, unavailable, details])
        self.assertEqual(len(before), 2)
        self.assertTrue(all(not r["has_route"] for r in before))
        self.assertNotIn("secret", self.log)
        for bad, reason in [(unavailable, "timeout"), ({"event": {}}, "malformed")]:
            partial = self.provider_cycle([listing(first, dict(second, status="canceled")), bad], before, 1)
            self.assertEqual([(r["title"], r["unverified"]) for r in partial], [("Loop", True)])
            self.assertEqual(self.reports[0]["reason"], reason)
            self.assertEqual(self.reports[0]["retained"], 1)
            self.assertNotIn("secret", self.log)
        # A malformed sibling row also cannot resurrect a cancellation.
        rows = self.provider_cycle([listing(None, dict(second, canceled=True))], before, 2)
        self.assertEqual([r["title"] for r in rows], ["Loop"])
        moved = dict(first, starts_at="2026-11-02T10:00:00-07:00")
        route = {"track_points": [{"y": 39.75, "x": -105}, {"y": 39.78, "x": -105}]}
        after = self.provider_cycle([listing(moved), details, route], rows, 3)
        self.assertEqual([r["id"] for r in after], [before[0]["id"]])
        self.assertEqual(after[0]["date"], "2026-11-02 10:00")
        self.assertTrue(after[0]["has_route"])
        self.assertFalse(after[0]["unverified"])
        outage = self.provider_cycle([TimeoutError()], after, 4)
        self.assertTrue(outage[0]["unverified"])
        self.assertFalse(outage[0]["has_route"])
        self.assertEqual(outage[0]["route"], [])
        self.assertEqual(outage[0]["starting_location"], after[0]["starting_location"])

    def test_ical_weekly_exception_and_cancellation(self):
        private = "https://calendar.invalid/secret.ics"
        self.cfg["clubs"] = [{"name": "Club", "source": "ical", "id": private, "url": "https://club.example/"}]
        def body(*entries):
            return ("BEGIN:VCALENDAR\r\n" + "".join(
                f"BEGIN:VEVENT\r\nUID:private-uid\r\n{entry}\r\nEND:VEVENT\r\n" for entry in entries)
                + "END:VCALENDAR").encode()
        info = f"SUMMARY:Park ride\r\nGEO:39.75;-105\r\nURL:{private}"
        master = f"DTSTART;TZID=America/Denver:20261025T090000\r\nRRULE:FREQ=WEEKLY\r\n{info}"
        original = "RECURRENCE-ID:20261101T160000Z"
        before = self.provider_cycle([body(master)])
        self.assertEqual([r["date"] for r in before], ["2026-11-01 09:00"])
        self.assertEqual(before[0]["url"], "https://club.example/")
        self.assertNotIn("secret", self.log + json.dumps(before))
        self.assertNotIn("private-uid", json.dumps(before))
        override = f"{original}\r\nDTSTART:20261102T173000Z\r\n{info}"
        after = self.provider_cycle([body(master, override)], before, 1)
        self.assertEqual([r["date"] for r in after], ["2026-11-02 10:30"])
        self.assertEqual(after[0]["id"], before[0]["id"])
        cancellation = original + "\r\nSTATUS:CANCELLED"
        self.assertEqual(self.provider_cycle([body(master, cancellation)], after, 2), [])
        self.assertEqual(self.reports[0]["state"], "empty")
        self.assertEqual(self.provider_cycle([body(master, cancellation, "DTSTART:garbage")], after, 3), [])
        self.assertEqual(self.reports[0]["reason"], "malformed")

    def test_strava_malformed_payload_vs_empty_and_private(self):
        self.cfg["clubs"] = [{"name": "Club", "source": "strava", "id": 13}]
        event = {"id": 9, "title": "Ride", "upcoming_occurrences": ["2026-11-01T16:00:00Z"],
                 "start_latlng": [39.75, -105]}
        before = self.provider_cycle([[event]])
        kept = self.provider_cycle([[{"error": "unavailable"}]], before, 1)
        self.assertTrue(kept[0]["unverified"])
        self.assertEqual(self.reports[0]["reason"], "malformed")
        self.assertEqual(self.provider_cycle([[dict(event, private=True), {}]], before, 1), [])
        self.assertEqual(self.provider_cycle([[dict(event, upcoming_occurrences=[])]], before, 2), [])
        self.assertEqual(self.reports[0]["state"], "empty")

    def test_provider_switch_across_rounding_boundary_preserves_identity(self):
        self.cfg["clubs"] = self.cfg["clubs"][:1] + [{"name": "Club", "source": "strava", "id": 13}]
        event = {"id": 9, "title": "Park Ride", "upcoming_occurrences": ["2026-11-01T16:00:00Z"],
                 "start_latlng": [39.75499, -105]}
        gps = {"starts_at": "2026-11-01T09:00:00-07:00", "slug": "42-ride", "name": "Park Ride"}
        listing = {"groups": [{"name": "Upcoming", "items": [gps]}]}
        details = {"event": {"computed_lat": 39.75501, "computed_lng": -105, "routes": []}}
        before = self.provider_cycle([listing, details, [event]])
        self.assertEqual(len(before), 1)
        self.assertEqual(before[0]["source"], "Ride with GPS")
        after = self.provider_cycle([TimeoutError(), [event]], before, 1)
        self.assertEqual([r["id"] for r in after], [before[0]["id"]])
        self.assertEqual(after[0]["source"], "Strava")
        self.assertFalse(after[0]["unverified"])
        restored = self.provider_cycle([listing, details, [event]], after, 2)
        self.assertEqual([r["id"] for r in restored], [before[0]["id"]])

    def test_boulder_cancellation_supersedes_cached_direct_listing(self):
        self.cfg["clubs"] = self.cfg["clubs"][:1]
        original = self.cycle(0, [("Loop", 30)])
        self.cfg["boulder_feed"] = "https://feed.example/"
        canceled = dict(original[0], status="cancelled", url=original[0]["url"] + "/")
        self.assertEqual(self.provider_cycle([TimeoutError(), [canceled], {}], original, 1), [])
        self.assertEqual(self.reports[0]["retained"], 0)
        self.assertEqual(self.reports[1]["state"], "empty")
        feed_ride = dict(original[0], title="Boulder ride", private_url="hidden", token="secret")
        rows = self.provider_cycle([TimeoutError(), [feed_ride], {}], original, 2)
        self.assertEqual([r["title"] for r in rows], ["Boulder ride"])
        self.assertNotIn("secret", self.log + json.dumps(rows))
        self.assertNotIn("hidden", json.dumps(rows))

    def test_rwgps_multi_route_event_keeps_ids_when_rescheduled(self):
        def choices(offset):
            return [b.make_ride("Ride with GPS", self.cfg["clubs"][0], f"Ride {variant}",
                                self.start + dt.timedelta(days=offset), "https://ridewithgps.com/events/12",
                                [39.75, -105], variant, None, None, [], None) for variant in (12, 17)]
        old, new = choices(1), choices(2)[::-1]
        b.reconcile_ids(new, old)
        self.assertEqual([r["id"] for r in new], [r["id"] for r in reversed(old)])

    def test_clock_rechecked_after_enrichment(self):
        self.cycle(0, [("Early", 1), ("Late", 30)])
        clock = [self.start + dt.timedelta(minutes=45)]
        def slow_weather(rides, details):
            clock[0] += dt.timedelta(minutes=30)
            return {"ride_count": len(rides), "rides": [{"title": r["title"]} for r in rides]}
        with patch.object(sys, "argv", ["build", "--config", str(self.root / "config.json"),
                                        "--out", str(self.root), "--only", "rides,detailed"]), \
             patch.object(b, "now_local", side_effect=lambda: clock[0]), \
             patch.object(b, "strava_token", return_value=None), \
             patch.object(b, "fetch_rwgps_club", side_effect=TimeoutError()), \
             patch.object(b, "build_detailed_weather", side_effect=slow_weather), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(b.main(), 0)
        status = json.loads((self.root / "status.json").read_text())
        weather = json.loads((self.root / "detailed_weather.json").read_text())
        self.assertEqual(status["rides_total"], 1)
        self.assertEqual(status["sources"][0]["retained"], 1)
        self.assertEqual(weather, {"ride_count": 1, "rides": [{"title": "Late"}]})

    def test_weather_only_preserves_ride_snapshot_and_last_success(self):
        self.cycle(0, [("Loop", 30)])
        def refresh(hours, data):
            with patch.object(sys, "argv", ["build", "--config", str(self.root / "config.json"),
                                            "--out", str(self.root), "--only", "weather"]), \
                 patch.object(b, "now_local", return_value=self.start + dt.timedelta(hours=hours)), \
                 patch.object(b, "build_weather", return_value=data), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(b.main(), 0)
            return json.loads((self.root / "status.json").read_text())
        good = refresh(1, {"2026-10-31": [{"time": "9 AM"}]})
        empty = refresh(2, {})
        self.assertEqual(good["weather_checked_at"], (self.start + dt.timedelta(hours=1)).isoformat())
        self.assertEqual(empty["weather_checked_at"], good["weather_checked_at"])
        self.assertEqual(empty["generated_at"], self.status["generated_at"])
        self.assertEqual(empty["rides_sha256"], self.status["rides_sha256"])
        self.assertEqual(empty["sources"], self.status["sources"])
        self.assertIn("weather unavailable", empty["problems"])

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

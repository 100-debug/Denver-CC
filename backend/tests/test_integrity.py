"""Offline mixed-response tests at the public event and route boundaries."""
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


class SourceIntegrity(unittest.TestCase):
    now = dt.datetime(2026, 12, 15, 6, tzinfo=b.TZ)
    start = "2026-12-16T09:00:00-07:00"
    pin = [39.75, -105.0]
    strava = {"source": "strava", "id": 13, "name": "West Club"}
    event = {"id": 7, "title": "Social Ride", "upcoming_occurrences": [start], "start_latlng": pin}
    boulder = {"source": "Meetup", "title": "Gravel Ride", "club_name": "Front Range",
               "date": "2026-12-16 10:30", "starting_location": pin, "url": "https://club.invalid/rides/42"}
    gps = {"source": "rwgps", "id": 22, "name": "East Club"}
    listing = {"groups": [{"name": "Upcoming", "items": [
        {"slug": "19-ride", "name": "Morning Ride", "starts_at": start}]}]}

    def build(self, clubs, responses, *, feed=False, prior=(), previous=None):
        cfg = {"days_ahead": 7, "regions": {"denver": {"center": self.pin, "radius_mi": 25}},
               "clubs": clubs}
        if feed:
            cfg["boulder_feed"] = "https://feed.invalid/"
        with patch.object(b, "now_local", return_value=self.now), \
             patch.object(b, "strava_token", return_value="fixture"), \
             patch.object(b, "http_get", side_effect=responses) as request, \
             patch.object(b, "osm_surfaces", return_value=None), \
             patch.object(b, "geocode", return_value=self.pin) as lookup, \
             contextlib.redirect_stdout(io.StringIO()) as logs:
            rows, _, failures, warnings, reports = b.build_rides(cfg, previous, prior_rides=prior)
        self.output = json.dumps([rows, failures, warnings, reports], allow_nan=False) + logs.getvalue()
        self.reports, self.requests, self.lookup = reports, request.call_count, lookup
        return rows

    def test_private_strava_with_malformed_sibling_cannot_be_restored(self):
        old = self.build([self.strava], [[self.event, dict(self.event, id=8, title="Park Ride")]])
        self.assertEqual(len(old), 2)
        for bad in (None, {"status": "canceled"}):
            with self.subTest(bad=bad):
                rows = self.build([self.strava], [[bad, {"id": 7, "private": True}]], prior=old)
                self.assertEqual([r["title"] for r in rows], ["Park Ride"])
                self.assertTrue(rows[0]["unverified"])
                self.assertEqual(self.reports[0]["retained"], 1)

    def test_private_boulder_event_with_malformed_sibling_is_withdrawn(self):
        old = self.build([], [[self.boulder], {}], feed=True)
        self.assertEqual(len(old), 1)
        hidden = {"url": self.boulder["url"], "private": True}
        rows = self.build([], [[{"date": "broken"}, hidden]], feed=True, prior=old)
        self.assertEqual(rows, [])
        self.assertEqual(self.reports[0]["state"], "failed")

    def test_private_calendar_withdrawal_precedes_geocoding_and_fallback(self):
        club = {"source": "ical", "name": "West Club", "id": "https://calendar.invalid/feed"}
        def calendar(privacy, extra=""):
            return (f"BEGIN:VCALENDAR\r\n{extra}BEGIN:VEVENT\r\nUID:one\r\nDTSTART:20261216T160000Z\r\n"
                    f"SUMMARY:Secret ride\r\nLOCATION:42 Test St\r\nCLASS:{privacy}\r\n"
                    "END:VEVENT\r\nEND:VCALENDAR").encode()
        old = self.build([club], [calendar("PUBLIC")])
        self.assertEqual(len(old), 1)
        for privacy in ("PRIVATE", "confidential"):
            for extra in ("", "BEGIN:VEVENT\r\nDTSTART:bad\r\nEND:VEVENT\r\n",
                          "BEGIN:VEVENT\r\nUID:two\r\nRECURRENCE-ID:bad\r\nEND:VEVENT\r\n"):
                with self.subTest(privacy=privacy, extra=extra):
                    self.assertEqual(self.build([club], [calendar(privacy, extra)], prior=old), [])
                    self.lookup.assert_not_called()
                    self.assertNotIn("Secret ride", self.output)

    def test_private_strava_route_never_uses_cached_geometry(self):
        previous = {"77": {"points": [self.pin + [None, None], [39.76, -105, None, None]], "needs_osm": False,
                           "distance": None, "gain": None}}
        for route in ({"id_str": "77", "private": True}, {"id_str": "77"}):
            with self.subTest(route=route):
                rows = self.build([self.strava], [[dict(self.event, route=route)], {"private": True}],
                                  previous=previous)
                self.assertEqual([(r["starting_location"], r["route"]) for r in rows], [(self.pin, [])])
                self.assertIsNone(rows[0]["route_id"])
                self.assertEqual(self.requests, 1 if route.get("private") else 2)
        event = dict(self.event, route_id=77)
        for unknown in ({}, TimeoutError()):
            rows = self.build([self.strava], [[event], unknown], previous=previous)
            self.assertEqual(rows[0]["route"], [])
        rows = self.build([self.strava], [[event], {"private": False}], previous=previous)
        self.assertEqual(rows[0]["route"], previous["77"]["points"])
        self.assertEqual(self.requests, 2)

    def test_private_ride_with_gps_event_has_no_meeting_pin(self):
        details = {"event": {"private": True, "computed_lat": 39.75, "computed_lng": -105}}
        self.assertEqual(self.build([self.gps], [self.listing, details]), [])
        hidden = {"slug": "19-ride", "visibility": "private"}
        self.assertEqual(self.build([self.gps], [{"groups": [{"name": "Upcoming", "items": [hidden]}]}]), [])
        self.assertEqual(self.requests, 1)
        self.assertEqual(self.reports[0]["state"], "empty")

    def test_meetup_discards_private_venues_and_profile_coordinates(self):
        club = {"source": "meetup", "id": "west", "name": "West Club"}
        calendar = (b"BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:11\nDTSTART:20261216T160000Z\n"
                    b"SUMMARY:Club Ride\nURL:https://club.invalid/events/11\nEND:VEVENT\nEND:VCALENDAR")
        venue = {"name": "Park", "lat": 39.75, "lng": -105}
        def page(event):
            data = {"props": {"organizer": dict(venue, name="secret"), "event": event}}
            return f'<script id="__NEXT_DATA__">{json.dumps(data)}</script>'.encode()
        old = self.build([club], [calendar, page({"venue": venue})])
        self.assertEqual([r["start_name"] for r in old], ["Park"])
        for event in ({"venue": None}, {"private": True, "venue": venue},
                      {"venue": dict(venue, private=True)}):
            self.assertEqual(self.build([club], [calendar, page(event)], prior=old), [])
            self.assertNotIn("secret", self.output)

    def test_tribe_private_venues_never_geocoded_or_retained(self):
        club = {"source": "tribe", "id": "https://club.invalid/", "name": "City Rides"}
        venue = {"venue": "Park", "address": "42 Test St", "city": "Denver"}
        event = {"title": "Club ride", "start_date": "2026-12-16 09:00:00",
                 "url": "https://club.invalid/events/11", "venue": venue}
        old = self.build([club], [{"events": [event]}])
        self.assertEqual(len(old), 1)
        for hidden in (dict(event, status="private"), dict(event, venue=dict(venue, private=True))):
            self.assertEqual(self.build([club], [{"events": [None, hidden]}], prior=old), [])
            self.lookup.assert_not_called()
            self.assertNotIn("42 Test St", self.output)

    def test_private_ride_with_gps_route_keeps_only_public_pin(self):
        for route in ({"id": 77, "private": True}, {"id": 77}):
            with self.subTest(route=route):
                details = {"event": {"routes": [route], "computed_lat": 39.75, "computed_lng": -105}}
                track = {"route": {"private": True, "track_points": [
                    {"y": 39.75, "x": -105}, {"y": 39.76, "x": -105}]}}
                rows = self.build([self.gps], [self.listing, details, track])
                self.assertEqual([(r["starting_location"], r["route"]) for r in rows], [(self.pin, [])])
                self.assertIsNone(rows[0]["route_id"])
                self.assertEqual(self.requests, 2 if route.get("private") else 3)

    def test_malformed_numeric_fields_do_not_invalidate_healthy_clubs(self):
        for fields in ({"pace_mph": True}, {"route": [[39.75, -105], [False, -105]]}):
            with self.subTest(fields=fields):
                rows = self.build([self.strava], [[self.event], [dict(self.boulder, **fields)], {}], feed=True)
                self.assertEqual([r["title"] for r in rows], ["Social Ride"])
                self.assertEqual(self.reports[0]["state"], "ok")
                self.assertEqual(self.reports[1]["reason"], "malformed")

    def test_public_fields_exclude_credentials_and_nested_extras(self):
        event = dict(self.boulder, signup_url="https://club.invalid/signup?access_token=secret",
                     description="Call 3035550198 for details", route=[[39.75, -105, None, 1, "secret"],
                                                                       [39.76, -105]])
        rows = self.build([], [[event], {}], feed=True)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("secret", self.output)
        self.assertNotIn("3035550198", self.output)
        for key in ("women_only", "club_id", "signup_label"):
            with self.subTest(key=key):
                self.build([], [[dict(self.boulder, **{key: {"extra": "secret"}})], {}], feed=True)
                self.assertNotIn("secret", self.output)


class WeatherIntegrity(unittest.TestCase):
    def setUp(self):
        self.ride = dict(SourceIntegrity.boulder, id="stable", route_id=77, dist_mi=0.7,
                         route=[[39.75, -105], [39.76, -105]])
        sample = {"timestamp": "2026-12-16T10:30:00-07:00", "dist_miles": 0,
                  "lat": 39.75, "lon": -105, "temp_F": 51, "feels_like_F": 50,
                  "wind_speed_mph": 6, "wind_dir": "N", "wind_gust_mph": 11, "rain_chance": 5,
                  "symbol": "☀️", "description": "Sunny", "unknown": "secret"}
        self.weather = {"ride_id": "upstream", "ride_title": self.ride["title"], "date": self.ride["date"],
                        "club_name": self.ride["club_name"], "dist_miles": 0.7, "average_speed_mph": 14,
                        "status": "available", "unknown": "secret", "samples": [
                            sample, dict(sample, timestamp="2026-12-16T10:33:00-07:00", dist_miles=0.7, lat=39.76)]}

    def forecasts(self, records, rides=None):
        day = dt.date(2026, 12, 16)
        with patch.object(b, "http_get", side_effect=[[self.ride], {"rides": records}]), \
             patch.object(b, "grid_forecast") as grid, contextlib.redirect_stdout(io.StringIO()):
            feed, details = b.fetch_boulder_feed({"boulder_feed": "https://feed.invalid/"}, day, day)
            out = b.build_detailed_weather(rides or feed, details)["rides"]
            grid.assert_not_called()
        self.assertNotIn("secret", json.dumps(out, allow_nan=False))
        return out

    def test_weather_uses_final_identity_and_public_schema(self):
        upstream = dict(self.ride, _feed=True)
        other = dict(self.ride, id="other", club_name="Other Club", _feed=True)
        direct = dict(self.ride, id="direct")
        rows = self.forecasts([self.weather], [direct, other, upstream])
        self.assertEqual([(r["ride_id"], r["status"]) for r in rows],
                         [("direct", "not available"), ("other", "not available"), ("stable", "available")])
        self.assertEqual(rows[-1]["samples"][0]["temp_F"], 51)
        self.assertEqual(rows[-1]["average_speed_mph"], 14)

    def test_direct_forecast_keeps_its_own_samples_and_canonical_id(self):
        direct = dict(self.ride, id="direct", _speed_mph=14)
        start = b.ride_start(direct)
        period = (start, start + dt.timedelta(hours=1))
        grid = {key: [] for key in ("feels", "wind", "gust", "dir", "pop", "text")}
        grid["temp"] = [(*period, 10)]
        with patch.object(b, "grid_forecast", return_value=grid), contextlib.redirect_stdout(io.StringIO()):
            forecasts = b.build_detailed_weather([direct], {})
        row, = forecasts["rides"]
        self.assertEqual((row["ride_id"], row["status"]), ("direct", "available"))
        self.assertEqual([s["temp_F"] for s in row["samples"]], [50, 50])

    def test_ambiguous_stale_or_malformed_forecasts_are_not_attached(self):
        bad_sample = self.weather["samples"][0]
        for changes in ({"lat": 40.6}, {"temp_F": {"raw": "secret"}}, {"wind_speed_mph": float("nan")}):
            with self.subTest(changes=changes):
                invalid = dict(self.weather, samples=[dict(bad_sample, **changes), self.weather["samples"][1]])
                self.assertEqual(self.forecasts([invalid])[0]["status"], "not available")
        for records in ([self.weather, self.weather], [dict(self.weather, private=True)],
                        [dict(self.weather, route_id=88)]):
            self.assertEqual(self.forecasts(records)[0]["status"], "not available")
        ride = dict(self.ride, _feed=True)
        for rides in ([ride, dict(ride, id="variant", route_id=78)], [dict(ride, unverified=True)],
                      [dict(ride, route=[])]):
            self.assertTrue(all(r["status"] == "not available" for r in self.forecasts([self.weather], rides)))

    def test_ride_refresh_cannot_leave_withdrawn_weather_behind(self):
        for mode in ("rides,detailed", "rides", "weather"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                config = root / "config.json"
                config.write_text(json.dumps({"clubs": [], "days_ahead": 7}))
                stamp = SourceIntegrity.now.isoformat()
                (root / "status.json").write_text(json.dumps({"forecast_checked_at": stamp}))
                path = root / "detailed_weather.json"
                saved = {"ride_count": 1, "rides": [self.weather]}
                path.write_text(json.dumps(saved))
                with patch.object(sys, "argv", ["build", "--config", str(config), "--out", directory,
                                                "--only", mode]), patch.object(b, "strava_token", return_value=None), \
                     patch.object(b, "build_weather", return_value={}), \
                     patch.object(b, "build_detailed_weather", side_effect=TimeoutError()), \
                     patch.object(b, "_geocode_cache", {}), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(b.main(), 0)
                weather = json.loads(path.read_text())
                status = json.loads((root / "status.json").read_text())
                if mode == "weather":
                    self.assertEqual(weather, saved)
                    self.assertEqual(status["forecast_checked_at"], stamp)
                else:
                    self.assertEqual(weather["rides"], [])
                    self.assertEqual(weather["ride_count"], 0)
                    self.assertIsNone(status["forecast_checked_at"])

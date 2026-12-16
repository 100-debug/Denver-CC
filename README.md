# Denver Group Rides

An interactive map of **cycling group rides across metro Denver, Boulder, Fort Collins and Colorado's mountain
towns**: all clubs, one map. It is the Front Range counterpart of [boulderrides.cc](https://boulderrides.cc),
built from that project's MIT-licensed frontend ([RBergua/boulderrides](https://github.com/RBergua/boulderrides))
plus a new, open backend.

As of November 2026 no equivalent existed for Denver: the closest things are hand-curated lists
(Bike Community, Holy Cow's "Denver Stampedes", Meetup, Bicycle Colorado's calendar), none of which
pull club rides onto a live map.

## Native app

[Denver CC for iPhone, iPad and Mac](Apple/README.md) includes a seven-day ride planner,
MapKit starts and route details, local bookmarks, calendar and GPX export, and an archived
sample week. Open the [Xcode project](Apple/DenverCC.xcodeproj) to run it.
The web planner remains available independently.

## Development team

[The team guide](AGENTS.md) routes work to six project agents for product decisions,
mobile implementation, data integrity, privacy, independent tests and releases.
For a full review, ask “Run the Denver CC team against this branch, reproduce the highest-impact
problems and report release risks.” [The product plan](docs/product.md) records the evidence
behind each priority and how to test it. The agent briefs apply during development sessions.
Pull requests run automated checks without an AI service, account or API key.

## Finding a ride

The seven days follow **America/Denver**, including when traveling. Phones start with
the day list. Choose **Map** for pins and routes. Tap a ride for directions, registration,
a waiver when posted, calendar options or the original event. Exported calendar events
have estimated end times. A schedule change preserves the UID when the event can be
identified uniquely. An imported calendar file does not subscribe you to future changes.

- **Filters** remembers area, club or meetup search, time, distance, ride type,
  surface, route availability, pace and climbing on this device. Surface uses the
  measured unpaved share. “Some unpaved” includes any nonzero share. Ride type is
  a separate classification. Missing measurements appear by default and are flagged
  when they affect a match. The list and filter preview separate confirmed matches
  from listings missing requested details. Hide those listings with one tap.
- **Saved** keeps a local shortlist across areas and filters. Opening a shared or saved
  ride temporarily reveals it. Closing restores your filters. The shortlist compares
  each current listing with the start time, coordinates and route ID, distance and gain
  saved on this device. A missing ride stays listed as unavailable without an actionable
  old schedule. Saved rides expire seven days after their original start. The app removes
  expired records from local storage while open or on the next visit.
  No account, notification service or cross-device sync is involved.
- **Ride updates** opens from the ride count at the top. It lists the last successful
  check for each source, outages and retained counts. If the map cannot load or tiles
  repeatedly fail, the list still works. Reload to retry the map.

## When a club goes offline

Healthy clubs update independently. A successful empty result clears that club.
On timeout, malformed data or an unavailable source, a previously checked upcoming
ride can remain **Unverified** for strictly less than 24 elapsed hours after the
original check. Expiration applies across daylight saving changes. The builder and
the phone both enforce it. If the entire schedule stops refreshing, the phone also
expires dated listings at 24 hours. Check directly with the organizer. Unverified listings
retain meetup pins but lose their route geometry and detailed forecasts. The GPX
page requires a future, explicitly verified ride checked within 24 hours. Legacy
snapshots without verification timestamps cannot seed fallback or GPX downloads.

An explicit cancellation, including a known calendar exception, suppresses a
matching cached event even if another record fails. On recovery the new source
listing replaces its previous set. Ambiguous series and alternate routes are
matched conservatively. Two providers that disagree on both identity and time
may still need organizer review.

The app reads the ride file and status together, checks the published SHA-256
digest when provided, and labels a backup or an unavailable refresh. An older
mirror cannot replace a newer checked schedule in an open session. A failed
check does not renew timestamps. Only public, unparameterized vector tiles are
eligible for the service worker cache. The site still needs a connection to load.

## What it does

- **7-day calendar** with a ride count per day; the first day with rides loads automatically
- **Routes on a map**, color-coded per ride, solid for paved and dashed for unpaved, with start pins and direction arrows
- **Area chips**: All, Denver, Boulder, Fort Collins, Mountains, each with the day's ride count
- **Day list**: every ride of the selected day, sorted by start time
- **Ride card**: club, time, distance, elevation gain, elevation profile, ride type, unpaved share, stated pace,
  meeting point, description, and a link to the organizer's event page
- **Share**: a link that opens the map on one specific ride (`#ride=<id>`) or day (`#day=YYYY-MM-DD`)
- **Directions** to the meeting point and **Add to calendar** (Apple Calendar / Outlook file, or Google Calendar), for rides and for races
- **Sign up**: the main button opens the organizer's own event page (Join on Strava, RSVP on Meetup, Sign up on Ride with GPS); a registration or waiver link found in the description gets its own button; races link to their registration page
- Rides with no posted route still appear, as a start pin marked "No route posted"
- **Races & Events** page and checkered pins, from BikeReg
- **Weather**: downtown Denver forecast per day, plus forecast along the route when the pace is known
- **GPX/List** page with one-tap GPX downloads
- **Metric/Imperial** toggle, installable as a phone home-screen app
- No analytics, no cookies, no tracking

## Where the rides come from

| Source | What | Credentials |
|---|---|---|
| Ride with GPS | Events of the organizations in `backend/config.json`, with route, elevation and surface | None |
| Meetup | Public group calendars (iCal) plus each event page for the meeting point; a Ride with GPS route link in the description is followed | None |
| Event calendars | WordPress "The Events Calendar" sites (Bicycle Colorado's "Group Rides" category) and plain iCal feeds | None |
| Boulder feed | Every ride published by boulderrides.cc (its public `data` branch) | None |
| Strava | Group events of the clubs in `backend/config.json` | Strava API app (see below) |
| BikeReg | Races and events in Colorado | None |
| National Weather Service | Hourly forecasts | None |
| OpenStreetMap | Paved/unpaved tagging (Overpass) and address lookup (Nominatim) | None |

**Most Denver clubs post their rides only on Strava**, and Strava shows club events only to logged-in members,
so those clubs need Strava API credentials (below). Until then they show as gray badges and contribute no rides.

### Accuracy checks applied to every ride

- The **area** comes from where the ride starts, not where the club is based
- **Distance** is re-measured from the route geometry; if the source's figure is missing or more than 10 % off, the measured value is used and the correction is logged
- **Unpaved share** is measured from the route's surface tags; **ride type** (road / gravel / MTB) is shown only when the event title or the route surface says so
- **Pace** is shown only when the organizer states exactly one pace
- Start points must be in Colorado; a start pin more than 2 miles from its own route is moved to the route start
- Implausible elevation gain is dropped rather than shown
- The same ride posted on two platforms is listed once (a fresh listing wins, then one with a route)
- Phone numbers and email addresses are removed from descriptions
- An address is only placed on the map when the geocoder finds that specific place, never just the town

Every run writes what it found and corrected to `status.json` on the `data` branch.

## How it stays current

The **Update ride data** workflow runs every hour, and on every push to the default branch. It rebuilds the data and force-pushes it as a single commit to the `data` branch,
so the repository does not grow. The site reads `https://raw.githubusercontent.com/100-debug/Denver-CC/data/`
directly, falling back to the snapshot in `data/`, so new rides appear without redeploying the site.

## Setup

### 1. Publish the site (GitHub Pages)

Every workflow run publishes the finished site to the `gh-pages` branch. To serve it at
`https://100-debug.github.io/Denver-CC/`: **Settings → Pages → Build and deployment → Source: Deploy from a branch →
`gh-pages` / root → Save**. This is a one-time step.

### 2. Connect Strava (needed for most Denver clubs)

1. Create an API application at <https://www.strava.com/settings/api>. Strava's June 2026 terms require an
   active Strava subscription for API access; read the current API agreement before publishing club data.
2. Authorize it once for your own account with the `read` scope and note the refresh token.
3. Add three repository secrets (**Settings → Secrets and variables → Actions**):
   `STRAVA_CLIENT_ID`, `STRAVA_CLIENT_SECRET`, `STRAVA_REFRESH_TOKEN`.

Never commit these values: this repository is public. The Strava code path follows the club group-events and
route endpoints but has **not been run against live Strava data yet**. Check the first run's log.

### 3. Optional

- **Map style**: the map uses OpenFreeMap (free, no key). For terrain-shaded MapTiler Outdoors, put a
  domain-locked key in `MAPTILER_API_KEY` in `index.html` and `detailed_weather/index.html`.
- **Custom domain**: add a `CNAME` file and configure it under Settings → Pages.
- **Banner**: `assets/banners/banner.json` shows an image over the map between two dates.

## Adding or removing a source

Edit `backend/config.json` (one line per source):

```json
{ "source": "rwgps",  "id": 3446, "name": "Denver Bicycle Touring Club (DBTC)" }
{ "source": "meetup", "id": "Rocky-Mountain-Cycling-Club-RMCC", "name": "Rocky Mountain Cycling Club RMCC" }
{ "source": "tribe",  "id": "https://bicyclecolorado.org", "name": "Bicycle Colorado calendar", "categories": ["Group Rides"] }
{ "source": "ical",   "id": "https://example.org/rides.ics", "name": "Example Club" }
{ "source": "strava", "id": 1059707, "name": "The Great Golden Gravel Grinder Group (5G)" }
```

Optional keys: `"women_only": true`, `"avg_speed_mph": 16` (enables along-the-route weather),
`"enabled": false`, `"url"`. Major events that are not on BikeReg go in `backend/extra_events.json`,
in the `races.json` format below.

## Run locally

```bash
python3 backend/build_data.py          # refresh data/ (Python 3.9+, no packages needed)
python3 -m unittest discover -s backend/tests
node --test backend/tests/*.test.cjs  # Node 22+, no package install
python3 -m http.server 8000            # then open http://localhost:8000
```

The pull request workflow also runs `node backend/tests/mobile.cjs` against
synthetic rides at 320 and 390 CSS pixels in Chrome with `playwright-core@1.56.1`.
A desktop fixture loads `maplibre-gl@5.24.0` with a local style and fails the tiles.
No production endpoints are used in those tests. Live provider access, native
calendar imports and real map tile performance should be verified separately.

## Data files

Same formats as boulderrides.cc, with added fields.

- `club_rides.json`: `id`, `starts_at` (offset-aware), `feed_key`, `verified_at`, `unverified`, `source`, `club_id`, `club_name`, `region` (`denver`, `boulder`, `foco`, `mountains`),
  `title`, `date` (`YYYY-MM-DD HH:MM`, Mountain time), `url`, `starting_location`, `start_name`, `start_address`,
  `description`, `signup_url`, `signup_label`, `women_only`, `route_id`, `has_route`, `dist_mi`, `elev_gain_ft`, `unpaved_pct`, `ride_type`,
  `pace_mph`, `route` (`[lat, lng, altitude_m, surface]`, surface `1` paved, `0` unpaved, `null` unknown; empty when no route was posted)
- `races.json`: `name`, `url`, `reg_link`, `location`, `latitude`, `longitude`, `region`, `type`, `date`
- `weather.json`: per date, two time slots with `temperature_F`, `description`, `symbol`
- `detailed_weather.json`: forecast samples every 20 minutes along the route, keyed by
  `ride_id`. Older forecasts require a unique club, title and time. The planner passes
  the matching samples and route directly to the weather frame in memory. A table
  shows the samples if the chart library fails to load.
- `status.json` includes `rides_sha256`, `generated_at`, `forecast_checked_at`, `weather_checked_at` and
  `sources` with opaque key, provider, club, state, last success, check time and counts.
  Failure reasons are restricted to timeout, malformed or unavailable.
- `clubs.json` lists public sources. `geocache.json` is a local address cache excluded from both publication targets.

## Known limits

- Strava clubs need credentials (above). Strava only lists the next occurrence of a recurring event.
  Each build rechecks visibility once per unique Strava route before reusing geometry.
  Monitor quota and pin-only counts during rollout. Hosted builds have no persistent geocoding cache.
- Sources with no machine-readable feed are not shown: clubs that publish rides only as text on their own
  site or on Facebook/Instagram (for example DBTC's monthly schedule page, Our Mutual Friend, Denver Cruiser
  Ride, and unofficial rides such as The Meridian or the FDR).
- Elevation gain is the source's own figure (Ride with GPS or Strava); it is sanity-checked, not re-derived.
- Ride with GPS surface tags are read from undocumented per-point codes and checked against each route's
  published unpaved percentage; when they disagree the route falls back to OpenStreetMap, and to "unknown"
  (drawn solid) if that is unreachable.
- Boulder rides depend on the boulderrides.cc data feed staying public.
- The weather widget is for downtown Denver, whichever area is selected.
- Ride details belong to the organizing clubs. Always confirm on the club's own event page.

## Credits

- Frontend: [Boulder Group Rides](https://github.com/RBergua/boulderrides) by Roger Bergua, MIT License
- [MapLibre GL JS](https://maplibre.org/), [OpenFreeMap](https://openfreemap.org/), © OpenStreetMap contributors
- Strava, Ride with GPS, BikeReg, National Weather Service

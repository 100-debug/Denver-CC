# Denver CC for iPhone, iPad and Mac

Open [DenverCC.xcodeproj](DenverCC.xcodeproj) in Xcode. Select the **DenverCC** scheme and **My Mac** or an installed iPhone or iPad simulator, then Run. The native SwiftUI application targets iOS and iPadOS 17 or newer and macOS 14 or newer. It uses system frameworks and the same ride publisher as the web planner.

## Find a ride

1. The first available day opens in Mountain Time. The number below each date counts rides that pass your filters. Choose an area, search for a club or meetup, or set ride criteria in **Filters**. The filter sheet shows a seven-day count. Each day separates known matches from rides missing a requested measurement.
2. Select a card or a start pin. On phones use **Map** for all starts. A wide window shows the list beside the map. At a shared pin, choose a ride from the menu. Use **All starts** to return to the map on a wide screen.
3. A bookmark keeps the ride on this device across days and filters. Check **Saved** for changed starts or unavailable listings. Bookmarks expire seven days after the start recorded at save time. An imported calendar event does not receive schedule changes.
4. A ride card includes directions and the organizer link when supplied. An Apple or Outlook calendar export uses an ICS file. Google Calendar opens a draft. Share sends the ride's web URL to the system share sheet. A direct link of the form `dccride://ride/<id>` opens the installed app.
5. Open **Ride updates** for the published time, reported outages, manual refresh and license. **View the sample week** shows an archived December 15–21, 2026 schedule. It omits exact locations, routes, organizer URLs, descriptions and original IDs. The sample cannot change bookmarks or start a ride export. **Exit sample** returns to the live schedule.

## Feed and privacy

The app checks the repository's public data branch and falls back to the Pages copy. It pairs status with rides from one mirror, verifies the digest when available and checks freshness in Denver time. While active it retries at fifteen-minute intervals. Pull to refresh on a phone. After a failed refresh, an eligible cached schedule can remain visible for under 24 hours.

Older publications have no per-club verification. On that feed, listings can show their posted maps and public events. GPX requires a current verified track, and the route weather link requires a forecast timestamp. The weather link opens the ride in the web planner. Check with the organizer before traveling.

The app has no account or background tracker. Public schedule requests contact GitHub. Map views use Apple Maps. Directions, event links and calendar links open external services when selected. The app does not request your position or direct calendar access. The cache stores validated public data. Preferences keep local filters and a shortlist with ride ID, title, original time and a fingerprint for detecting changes.

## Build and verify

Run from the repository root on a Mac with Xcode selected.

```sh
sh Apple/Tests/run.sh
bash Apple/build.sh macos
bash Apple/build.sh simulator
```

The helper produces a locally signed host-architecture Mac app in `Apple/build/Denver CC.app` and a simulator build in `Apple/build/iphonesimulator/Denver CC.app`. Open the Mac app from Finder. Use Xcode for a physical phone, selecting your Apple development team and a connected device. A simulator bundle cannot be installed on a phone. Distribution signing, notarization, TestFlight and App Store submission are outside these builds.

On pull requests the native job runs deterministic feed, filter and export tests with Tokyo and UTC device clocks. It builds both targets and boots a hosted iPhone simulator with `--preview-week`. The test checks visible text on the sample screen and discards the screenshot. It needs no club credentials. The build includes the repository [MIT license](../LICENSE).

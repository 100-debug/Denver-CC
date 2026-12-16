import CryptoKit
import Foundation

// Exercise the model through the same JSON boundary as the app. No live rides or user defaults.
@main
enum PlannerTests {
    typealias Row = [String: Any]
    static let stamp = "2026-11-01T06:10:00Z" // 00:10 in Denver before the fall transition
    static let now = instant(stamp)
    static func instant(_ value: String) -> Date { ISO8601DateFormatter().date(from: value)! }

    static func fail(_ message: String, line: Int) -> Never {
        print("PlannerTests.swift:\(line) failed: \(message)")
        exit(1)
    }

    static func check(_ condition: Bool, _ message: String, line: Int = #line) {
        if !condition { fail(message, line: line) }
    }

    static func rejects(_ message: String, line: Int = #line, _ decode: () throws -> Snapshot) {
        do { _ = try decode() } catch { return }
        fail(message, line: line)
    }

    static func row(_ changes: Row = [:]) -> Row {
        let ride: Row = [
            "id": "abc123de45", "title": "Coffee & Pastries, Club Loop", "club_name": "Test Wheelers",
            "source": "Meetup", "region": "denver", "date": "2026-11-01 10:30",
            "starts_at": "2026-11-01T10:30:00-07:00", "verified_at": stamp, "unverified": false,
            "start_name": "River Park", "starting_location": [39.75, -105.0],
            "url": "https://example.org/event/123", "women_only": false, "has_route": true,
            "route": [[39.75, -105, 1601.5, 1], [39.8, -105, 1620, 1]],
            "dist_mi": 20, "ride_type": "gravel", "unpaved_pct": 50, "pace_mph": 14, "elev_gain_ft": 1000
        ]
        return ride.merging(changes) { _, new in new }
    }

    static func feed(_ rows: [Row], status: Row = [:], legacy: Bool = false, at date: Date = now) throws -> Snapshot {
        let rides = try JSONSerialization.data(withJSONObject: rows, options: [.sortedKeys])
        var metadata: Row = ["generated_at": stamp, "rides_total": rows.count]
        if !legacy {
            metadata["rides_sha256"] = SHA256.hash(data: rides).map { String(format: "%02x", $0) }.joined()
            metadata["sources"] = [["club": "Test Wheelers", "provider": "Meetup", "state": "ok"]]
        }
        metadata.merge(status) { _, new in new }
        return try Feed.decode(rides: rides, status: JSONSerialization.data(withJSONObject: metadata), at: date)
    }

    static func legacyRow(_ date: String) -> Row {
        row(["date": date]).filter { !["verified_at", "unverified", "starts_at"].contains($0.key) }
    }

    static func decodeRide(_ value: Row, legacy: Bool = false, line: Int = #line) throws -> Ride {
        guard let ride = try feed([value], legacy: legacy).rides.first else {
            fail("expected one public ride", line: line)
        }
        return ride
    }

    static func clock() throws {
        let first = legacyRow("2026-11-01 01:30")
        let legacy = try feed([first], legacy: true)
        check(legacy.isLegacy && legacy.rides.first?.startsAt == instant("2026-11-01T07:30:00Z"),
              "ambiguous legacy time must use the first occurrence")
        let second = row(["date": "2026-11-01 01:30", "starts_at": "2026-11-01T01:30:00-07:00"])
        let late = try feed([second])
        check(late.rides.first?.startsAt == instant("2026-11-01T08:30:00Z"), "explicit fall offset")
        check(late.upcoming(at: instant("2026-11-01T08:30:01Z")).isEmpty, "started ride expires while open")
        rejects("offset must agree with Denver wall time") {
            try feed([row(["starts_at": "2026-11-01T10:30:00-06:00"])])
        }
        let spring = "2026-03-08T07:10:00Z"
        rejects("nonexistent spring hour") {
            try feed([legacyRow("2026-03-08 02:30")], status: ["generated_at": spring], legacy: true, at: instant(spring))
        }
        // This Sunday is 25 hours long. Seven Denver dates extend past 168 elapsed hours.
        let last = row(["date": "2026-11-07 23:59", "starts_at": "2026-11-07T23:59:00-07:00"])
        let eighth = row(["id": "1111111111", "date": "2026-11-08 00:00", "starts_at": "2026-11-08T00:00:00-07:00"])
        check(try feed([last, eighth]).upcoming(at: now).map(\.id) == ["abc123de45"], "seven Denver calendar dates")
    }

    static func integrity() throws {
        rejects("wrong publication digest") { try feed([row()], status: ["rides_sha256": String(repeating: "0", count: 64)]) }
        rejects("modern rows cannot lose the digest and pass as legacy") { try feed([row()], legacy: true) }
        rejects("modern feed requires verification") { try feed([legacyRow("2026-11-01 10:30")]) }
        rejects("partial publication") { try feed([row()], status: ["rides_total": 2]) }
        rejects("duplicate IDs") { try feed([row(), row()]) }
        for flag in ["private", "hidden", "cancelled"] {
            let withdrawn = row([flag: true])
            let other = row(["id": "other"])
            for rows in [[withdrawn, row(), other], [row(), other, withdrawn]] {
                let result = try feed(rows)
                check(result.rides.map(\.id) == ["other"], "withdrawal removes both copies and keeps unrelated rides")
            }
        }
        rejects("out-of-range meeting point") { try feed([row(["starting_location": [91, -105]])]) }
        rejects("future publication") { try feed([row()], at: now.addingTimeInterval(-60)) }
        rejects("24-hour-old publication") { try feed([row()], at: now.addingTimeInterval(86400)) }
        check(try feed([]).rides.isEmpty, "successful empty feed is valid")
        let partial = try feed([row(), row(["id": "1111111111", "private": true]),
                                row(["id": "2222222222", "status": "cancelled"]),
                                row(["id": "3333333333", "verified_at": "2026-10-31T06:10:00Z"])],
            status: ["sources": [["club": "Other Club", "provider": "Meetup", "state": "failed"],
                                 ["club": "Test Wheelers", "provider": "Meetup", "state": "ok"]]])
        check(!partial.isLegacy && partial.failures == ["Other Club"], "failed club must remain visible")
        check(partial.rides.map(\.id) == ["abc123de45"], "only current public rides survive a partial failure")
        let links = try decodeRide(row(["url": "javascript:alert(1)", "signup_url": "https://example.org/r?token=secret"]))
        check(links.url == nil && links.signupURL == nil, "unsafe links must not escape the decoder")
        check(try decodeRide(row(["url": "https://bad host.invalid/"])).url == nil, "malformed organizer URL")
    }

    static func filters(_ ride: Ride) throws {
        var f = RideFilters()
        f.area = "denver"
        f.query = "RIVER"
        check(f.includeUnknown && f.activeCount == 0 && f.missing(ride) == [], "default filter and location search")
        f.time = .mid
        f.distance = .medium
        f.type = .gravel
        f.surface = .dirt
        f.pace = .steady
        f.climb = .hilly
        f.route = .posted
        check(f.activeCount == 7 && f.missing(ride) == [], "Denver time and inclusive lower bounds")
        f.surface = .mixed
        check(f.missing(ride) == [], "50% dirt also qualifies as mixed")
        let missing = row().filter { !["dist_mi", "ride_type", "unpaved_pct", "pace_mph", "elev_gain_ft"].contains($0.key) }
        let unknown = try decodeRide(missing)
        check(f.missing(unknown) == ["distance", "ride type", "surface", "pace", "elevation gain"],
              "list every missing requested detail once")
        let mismatch = try decodeRide(missing.merging(["pace_mph": 18]) { _, value in value })
        check(f.missing(mismatch) == nil, "known pace mismatch overrides missing data")
        f.includeUnknown = false
        check(f.missing(unknown) == nil && f.missing(ride) == [], "strict filtering keeps only known matches")
        check(try JSONDecoder().decode(RideFilters.self, from: JSONEncoder().encode(f)) == f, "saved filter round trip")
        f.area = "boulder"
        check(f.missing(ride) == nil, "area mismatch")
    }

    static func actions(_ ride: Ride) throws {
        check(RideActions.shareURL(ride).fragment == "ride=\(ride.id)", "stable ride link")
        let directions = RideActions.directionsURL(ride).flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false) }
        let point = directions?.queryItems?.first { $0.name == "daddr" }?.value?.split(separator: ",").compactMap { Double($0) }
        check(directions?.host == "maps.apple.com" && point == [39.75, -105], "meeting point directions")
        check(RideActions.publicURL(ride.url)?.absoluteString == "https://example.org/event/123", "ordinary event link")
        for value in ["file:///private/test", "https://user:secret@example.org/", "https://example.org/a?X-Amz-Signature=abc",
                      "https://example.org/#access_token=abc", "https://example.org/?%74oken=abc"] {
            check(RideActions.publicURL(URL(string: value)) == nil, "unsafe public URL")
        }
        let ics = RideActions.calendar(ride, now: now) ?? ""
        check(ics.contains("DTSTART:20261101T173000Z\r\n") && ics.contains("UID:\(ride.id)@denver-group-rides\r\n"),
              "calendar uses the Denver instant and a stable event ID")
        check(ics.contains("Pastries\\, Club Loop"), "calendar text escapes commas")
        let longTitle = String(repeating: "🚲", count: 25) + "\r\nBEGIN:VEVENT"
        let unusual = try decodeRide(row(["title": longTitle]))
        let folded = RideActions.calendar(unusual, now: now) ?? ""
        check(folded.components(separatedBy: "\r\n").allSatisfy { $0.utf8.count <= 75 },
              "calendar lines respect the 75-byte limit even with multibyte text")
        check(folded.replacingOccurrences(of: "\r\n ", with: "").contains("🚲\\nBEGIN:VEVENT"),
              "a title cannot inject a new calendar component")
        let google = RideActions.googleURL(ride, now: now).flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false) }
        let dates = google?.queryItems?.first { $0.name == "dates" }?.value
        check(dates?.hasPrefix("20261101T173000Z/") == true, "Google start agrees with ICS")
        let past = ride.startsAt.addingTimeInterval(1)
        check(RideActions.calendar(ride, now: past) == nil && RideActions.googleURL(ride, now: past) == nil,
              "past rides have no calendar actions")
        let gpx = RideActions.gpx(ride, now: now) ?? ""
        check(gpx.components(separatedBy: "<trkpt ").count == 3 && gpx.contains("<ele>1601.5") && gpx.contains("&amp;"),
              "GPX preserves both points, metric elevation and XML escaping")
        let retained = try decodeRide(row(["unverified": true]))
        let legacy = try decodeRide(legacyRow("2026-11-01 10:30"), legacy: true)
        let pin = try decodeRide(row(["has_route": false, "route": []]))
        let stationary = try decodeRide(row(["route": [[39.75, -105], [39.75, -105]]]))
        check(RideActions.calendar(legacy, now: now) != nil && RideActions.googleURL(legacy, now: now) != nil,
              "legacy rides still support calendar actions")
        check(!retained.hasRoute && retained.route.isEmpty, "unverified geometry is removed")
        for unsafe in [retained, legacy, pin, stationary] {
            check(RideActions.gpx(unsafe, now: now) == nil, "unverified or unusable geometry cannot be exported")
        }
        let future = try feed([row(["date": "2026-11-03 10:30", "starts_at": "2026-11-03T10:30:00-07:00"])])
        let expiry = now.addingTimeInterval(86400)
        guard let later = future.upcoming(at: expiry.addingTimeInterval(-1)).first else {
            fail("ride must remain available until expiry", line: #line)
        }
        check(future.upcoming(at: expiry).isEmpty, "open snapshot expires at 24 hours")
        check(RideActions.gpx(later, now: expiry) == nil, "stale geometry expires before the ride starts")
    }

    static func cache() throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let file = folder.appending(path: "snapshot.plist")
        defer { try? FileManager.default.removeItem(at: folder) }

        func accept(_ entries: [Row], _ generated: String, legacy: Bool = false) throws -> Snapshot {
            let rows = try JSONSerialization.data(withJSONObject: entries, options: [.sortedKeys])
            var status: Row = ["generated_at": generated, "rides_total": entries.count]
            if !legacy {
                status["rides_sha256"] = SHA256.hash(data: rows).map { String(format: "%02x", $0) }.joined()
                status["sources"] = []
            }
            return try Feed.accept(rides: rows, status: JSONSerialization.data(withJSONObject: status),
                                   at: now.addingTimeInterval(120), file: file)
        }
        let initial = try accept([row()], stamp)
        check(Feed.cached(at: now, file: file)?.rides == initial.rides, "verified pair survives reopening")
        let later = "2026-11-01T06:11:00Z"
        _ = try accept([row(["private": true, "title": "HIDDEN-CANARY"])], later)
        check(Feed.cached(at: now.addingTimeInterval(120), file: file) == nil, "no private rows in cache")
        let disk = try PropertyListSerialization.propertyList(from: Data(contentsOf: file), format: nil) as? Row
        check(disk != nil && disk?["pair"] == nil, "revision metadata only after a withdrawal")
        rejects("older mirror after withdrawal") { try accept([row()], stamp) }
        rejects("conflicting mirror at same instant") { try accept([row()], later) }
        rejects("legacy cannot overwrite a verified schedule") {
            try accept([legacyRow("2026-11-01 10:30")], "2026-11-01T06:12:00Z", legacy: true)
        }
        _ = try accept([row()], "2026-11-01T06:12:00Z")
        check(Feed.cached(at: now.addingTimeInterval(120), file: file)?.rides.count == 1, "newer valid recovery")
        check(Feed.cached(at: now.addingTimeInterval(86_520), file: file) == nil, "aged-out disk data")
        check(!FileManager.default.fileExists(atPath: file.path), "expired file was removed")
    }

    static func main() throws {
        try cache()
        try clock()
        try integrity()
        let ride = try decodeRide(row())
        try filters(ride)
        try actions(ride)
        print("Native planner checks passed in \(TimeZone.current.identifier)")
    }
}

import Foundation
import CryptoKit

struct TrackPoint: Hashable, Sendable {
    let latitude, longitude: Double
    let elevation: Double?  // metres in the route array, unlike total climbing in feet
}

struct Ride: Identifiable, Hashable, Sendable {
    let id, title, clubName, region, source: String
    let startsAt: Date
    let startName, startAddress, description, signupLabel, rideType: String?
    let latitude, longitude: Double
    let distance, climb, pace, unpaved: Double?
    let route: [TrackPoint]
    let url, signupURL: URL?
    let unverified, womenOnly: Bool
    let verifiedAt: Date?

    var hasRoute: Bool { !unverified && route.count >= 2 }
}

struct Snapshot: Sendable {
    let rides: [Ride]
    let generatedAt: Date
    let failures: [String]
    let forecastAt: Date?
    let isLegacy: Bool

    func upcoming(at now: Date) -> [Ride] {
        guard Feed.fresh(generatedAt, at: now) else { return [] }
        let calendar = Denver.calendar
        let today = calendar.startOfDay(for: now)
        guard let end = calendar.date(byAdding: .day, value: 7, to: today) else { return [] }
        return rides.filter { ride in
            guard ride.startsAt > now, ride.startsAt < end else { return false }
            if let verified = ride.verifiedAt { return Feed.fresh(verified, at: now) }
            return isLegacy && !ride.unverified
        }
    }
}

private enum FeedError: LocalizedError {
    case malformed, expired, withdrawn, older, unavailable

    var errorDescription: String? {
        switch self {
        case .malformed: return "The published ride list could not be verified."
        case .expired: return "The ride list is outside its 24-hour window."
        case .withdrawn: return "This event is no longer public."
        case .older: return "The server returned an older schedule."
        case .unavailable: return "Could not reach the ride service."
        }
    }
}

private enum Denver {
    static let calendar: Calendar = {
        var value = Calendar(identifier: .gregorian)
        value.timeZone = TimeZone(identifier: "America/Denver")!
        return value
    }()

    private static let clock: DateFormatter = {
        let value = DateFormatter()
        value.locale = Locale(identifier: "en_US_POSIX")
        value.calendar = calendar
        value.timeZone = calendar.timeZone
        value.dateFormat = "yyyy-MM-dd HH:mm"
        return value
    }()

    static func instant(_ value: String) throws -> Date {
        // Never let a timezone-less timestamp borrow the device's local offset.
        guard value.range(of: #"(Z|[+-]\d\d:\d\d)$"#, options: .regularExpression) != nil else {
            throw FeedError.malformed
        }
        return try Date.ISO8601FormatStyle(includingFractionalSeconds: value.contains(".")).parse(value)
    }

    static func start(wall: String, stamp: String?) throws -> Date {
        if let stamp {
            let date = try instant(stamp)
            guard clock.string(from: date) == wall else { throw FeedError.malformed }
            return date
        }
        // Legacy schedules contain only Denver wall time. Round-trip both offsets
        // to reject the spring gap and prefer the first instance of a repeated hour.
        for offset in ["-06:00", "-07:00"] {
            let value = wall.replacingOccurrences(of: " ", with: "T") + ":00" + offset
            if let date = try? instant(value), clock.string(from: date) == wall { return date }
        }
        throw FeedError.malformed
    }
}

extension TrackPoint: Decodable {
    init(from decoder: Decoder) throws {
        var fields = try decoder.unkeyedContainer()
        latitude = try fields.decode(Double.self)
        longitude = try fields.decode(Double.self)
        elevation = fields.isAtEnd ? nil : try fields.decodeIfPresent(Double.self)
        guard (-90...90).contains(latitude), (-180...180).contains(longitude) else {
            throw FeedError.malformed
        }
    }
}

extension Ride: Decodable {
    fileprivate enum Key: String, CodingKey {
        case id, title, source, region, date, description, route, url, unverified
        case clubName = "club_name", startsAt = "starts_at", verifiedAt = "verified_at"
        case startName = "start_name", startAddress = "start_address", start = "starting_location"
        case signupLabel = "signup_label", signupURL = "signup_url", rideType = "ride_type"
        case hasRoute = "has_route", womenOnly = "women_only", distance = "dist_mi"
        case climb = "elev_gain_ft", pace = "pace_mph", unpaved = "unpaved_pct"
        case cancelled, canceled, status, hidden, visibility, privacy
        case isPrivate = "private", privateFlag = "is_private", classification = "CLASS"
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: Key.self)
        for key in [Key.cancelled, .canceled, .isPrivate, .privateFlag, .hidden] {
            if try values.decodeIfPresent(Bool.self, forKey: key) == true { throw FeedError.withdrawn }
        }
        for key in [Key.status, .visibility, .privacy, .classification] {
            let flag = try values.decodeIfPresent(String.self, forKey: key)
            if let flag, ["private", "confidential", "hidden", "canceled", "cancelled"].contains(
                flag.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()) {
                throw FeedError.withdrawn
            }
        }
        func required(_ key: Key) throws -> String {
            let text = try values.decode(String.self, forKey: key)
            guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw FeedError.malformed
            }
            return text
        }
        title = try required(.title)
        if title.range(of: #"\bcancell?ed\b"#, options: [.caseInsensitive, .regularExpression]) != nil {
            throw FeedError.withdrawn
        }
        id = try required(.id)
        clubName = try required(.clubName)
        region = try required(.region)
        source = try required(.source)
        startsAt = try Denver.start(wall: required(.date), stamp: values.decodeIfPresent(String.self, forKey: .startsAt))
        verifiedAt = try values.decodeIfPresent(String.self, forKey: .verifiedAt).map(Denver.instant)
        unverified = try values.decodeIfPresent(Bool.self, forKey: .unverified) ?? false
        womenOnly = try values.decodeIfPresent(Bool.self, forKey: .womenOnly) ?? false

        let pin = try values.decode(TrackPoint.self, forKey: .start)
        latitude = pin.latitude
        longitude = pin.longitude
        let posted = try values.decodeIfPresent(Bool.self, forKey: .hasRoute) ?? true
        let points = !unverified && posted ? try values.decodeIfPresent([TrackPoint].self, forKey: .route) : nil
        route = (points?.count ?? 0) >= 2 ? points ?? [] : []
        startName = try values.decodeIfPresent(String.self, forKey: .startName)
        startAddress = try values.decodeIfPresent(String.self, forKey: .startAddress)
        description = try values.decodeIfPresent(String.self, forKey: .description)
        rideType = try values.decodeIfPresent(String.self, forKey: .rideType)
        signupLabel = try values.decodeIfPresent(String.self, forKey: .signupLabel)
        distance = try values.decodeIfPresent(Double.self, forKey: .distance)
        climb = try values.decodeIfPresent(Double.self, forKey: .climb)
        pace = try values.decodeIfPresent(Double.self, forKey: .pace)
        unpaved = try values.decodeIfPresent(Double.self, forKey: .unpaved)
        url = try values.decodeIfPresent(String.self, forKey: .url).flatMap(Feed.link)
        signupURL = try values.decodeIfPresent(String.self, forKey: .signupURL).flatMap(Feed.link)
    }
}

enum Feed {
    static func fresh(_ date: Date, at now: Date) -> Bool {
        (0..<86_400).contains(now.timeIntervalSince(date))
    }

    fileprivate static func link(_ text: String) -> URL? {
        publicURL(URL(string: text, encodingInvalidCharacters: false))
    }

    static func publicURL(_ url: URL?) -> URL? {
        guard let url, let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let scheme = components.scheme?.lowercased(), ["https", "http"].contains(scheme),
              let host = components.host, !host.isEmpty, components.user == nil, components.password == nil,
              url.absoluteString.range(of: #"%0[ad]"#, options: [.caseInsensitive, .regularExpression]) == nil
        else { return nil }
        let sensitive: Set<String> = [
            "token", "access_token", "refresh_token", "id_token", "api_key", "apikey", "password",
            "signature", "x_amz_signature", "auth_token", "client_secret"
        ]
        var fragment = URLComponents()
        fragment.query = components.fragment?.components(separatedBy: "?").last
        for item in (components.queryItems ?? []) + (fragment.queryItems ?? []) {
            let key = item.name.lowercased().replacingOccurrences(of: "-", with: "_")
            if sensitive.contains(key) { return nil }
        }
        return url
    }
}

extension Feed {
    private struct Status: Decodable {
        struct Source: Decodable {
            let club, state: String
        }

        let generated_at: String
        let rides_sha256, forecast_checked_at: String?
        let rides_total: Int?
        let sources: [Source]?
        let problems: [String]?
    }

    // Only explicit withdrawals can be skipped before a ride is decoded. A malformed
    // pair must not replace a complete schedule with an apparent empty response.
    private struct Row: Decodable {
        let ride: Ride?
        let withdrawnID: String?
        let canCache: Bool
        let hasVerification: Bool

        init(from decoder: Decoder) throws {
            let values = try decoder.container(keyedBy: Ride.Key.self)
            hasVerification = values.contains(.verifiedAt) || values.contains(.unverified)
            do {
                let parsed = try Ride(from: decoder)
                ride = parsed
                withdrawnID = nil
                let droppedLink = (parsed.url == nil && (try? values.decode(String.self, forKey: .url)) != nil)
                    || (parsed.signupURL == nil && (try? values.decode(String.self, forKey: .signupURL)) != nil)
                let droppedTrack = !parsed.hasRoute && (try? values.nestedUnkeyedContainer(forKey: .route).isAtEnd) == false
                canCache = !droppedLink && !droppedTrack
            } catch FeedError.withdrawn {
                ride = nil
                withdrawnID = try values.decodeIfPresent(String.self, forKey: .id)
                canCache = false
            }
        }
    }

    private struct Pair: Codable, Sendable {
        let rides, status: Data

        func validate(at now: Date) throws -> (snapshot: Snapshot, canCache: Bool) {
            let decoder = JSONDecoder()
            let meta = try decoder.decode(Status.self, from: status)
            let generated = try Denver.instant(meta.generated_at)
            guard Feed.fresh(generated, at: now) else { throw FeedError.expired }
            let legacy = meta.rides_sha256 == nil
            if let expected = meta.rides_sha256 {
                let digest = SHA256.hash(data: rides).map { String(format: "%02x", $0) }.joined()
                guard expected == digest else { throw FeedError.malformed }
            } else if meta.sources != nil {
                throw FeedError.malformed
            }

            let rows = try decoder.decode([Row].self, from: rides)
            if let count = meta.rides_total, count != rows.count { throw FeedError.malformed }
            var ids = Set<String>()
            let withdrawn = Set(rows.compactMap(\.withdrawnID))
            var active: [Ride] = []
            for row in rows {
                guard let ride = row.ride, !withdrawn.contains(ride.id) else { continue }
                guard ids.insert(ride.id).inserted else { throw FeedError.malformed }
                if legacy {
                    guard !row.hasVerification else { throw FeedError.malformed }
                } else {
                    guard let checked = ride.verifiedAt else { throw FeedError.malformed }
                    guard checked <= generated, Feed.fresh(checked, at: now) else { continue }
                }
                if ride.startsAt > now { active.append(ride) }
            }
            active.sort { ($0.startsAt, $0.clubName, $0.title, $0.id) < ($1.startsAt, $1.clubName, $1.title, $1.id) }
            var failures = (meta.sources ?? []).filter { $0.state == "failed" }.map(\.club)
            if legacy, meta.problems?.isEmpty == false { failures.append("Ride feed") }
            let forecast = meta.forecast_checked_at.flatMap { try? Denver.instant($0) }
            let snapshot = Snapshot(rides: active, generatedAt: generated, failures: failures,
                                    forecastAt: forecast.flatMap { $0 <= now ? $0 : nil }, isLegacy: legacy)
            return (snapshot, rows.allSatisfy(\.canCache))
        }
    }

    static func decode(rides: Data, status: Data) throws -> Snapshot {
        try decode(rides: rides, status: status, at: Date())
    }

    static func decode(rides: Data, status: Data, at now: Date) throws -> Snapshot {
        try Pair(rides: rides, status: status).validate(at: now).snapshot
    }

    private static let cacheLock = NSLock()
    private static let file = URL.cachesDirectory.appending(path: "DenverCC/feed-v1.plist")

    // Even a response that cannot be cached can supersede a public schedule.
    // Keep only revision metadata in that case, never the rejected payload.
    private struct Revision: Codable {
        let date: Date
        let legacy: Bool
        let digest: Data
        let pair: Pair?

        init(_ pair: Pair, _ result: (snapshot: Snapshot, canCache: Bool)) {
            date = result.snapshot.generatedAt
            legacy = result.snapshot.isLegacy
            digest = Data(SHA256.hash(data: pair.rides))
            self.pair = result.canCache ? pair : nil
        }
    }

    private static func revision(at now: Date, file: URL) -> Revision? {
        guard let data = try? Data(contentsOf: file) else { return nil }
        let decoder = PropertyListDecoder()
        if let value = try? decoder.decode(Revision.self, from: data), fresh(value.date, at: now) {
            return value
        }
        if let old = try? decoder.decode(Pair.self, from: data), let result = try? old.validate(at: now) {
            return Revision(old, result)
        }
        try? FileManager.default.removeItem(at: file)
        return nil
    }

    static func cached(at now: Date, file: URL? = nil) -> Snapshot? {
        cacheLock.withLock {
            guard let current = revision(at: now, file: file ?? Self.file),
                  let pair = current.pair, Data(SHA256.hash(data: pair.rides)) == current.digest,
                  let result = try? pair.validate(at: now), result.canCache,
                  current.date == result.snapshot.generatedAt, current.legacy == result.snapshot.isLegacy else {
                return nil
            }
            return result.snapshot
        }
    }

    static func accept(rides: Data, status: Data, at now: Date, file: URL) throws -> Snapshot {
        let pair = Pair(rides: rides, status: status)
        let result = try pair.validate(at: now)
        let next = Revision(pair, result)
        try cacheLock.withLock {
            if let prior = revision(at: now, file: file),
               next.date < prior.date || (next.legacy && !prior.legacy) ||
               (next.date == prior.date && next.digest != prior.digest) {
                throw FeedError.older
            }
            // Keep the original bytes together so the digest can be checked again offline.
            // Never save withdrawn rows, rejected URLs or suppressed geometry to disk.
            do {
                try FileManager.default.createDirectory(at: file.deletingLastPathComponent(),
                                                        withIntermediateDirectories: true)
                let data = try PropertyListEncoder().encode(next)
                try data.write(to: file, options: .atomic)
            } catch {
                // A failed cache write must not resurrect a previous schedule.
                try? FileManager.default.removeItem(at: file)
            }
        }
        return result.snapshot
    }

    private static func download(_ url: URL, in session: URLSession) async throws -> Data {
        let (bytes, response) = try await session.data(from: url)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              http.url == url, bytes.count <= 16 * 1024 * 1024 else { throw FeedError.unavailable }
        return bytes
    }

    static func load() async throws -> Snapshot {
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest = 10
        config.timeoutIntervalForResource = 15
        let session = URLSession(configuration: config)
        defer { session.invalidateAndCancel() }

        var failure = FeedError.unavailable
        for base in ["https://raw.githubusercontent.com/100-debug/Denver-CC/data/",
                     "https://100-debug.github.io/Denver-CC/data/"] {
            guard let root = URL(string: base) else { continue }
            do {
                try Task.checkCancellation()
                async let rows = download(root.appending(path: "club_rides.json"), in: session)
                async let status = download(root.appending(path: "status.json"), in: session)
                let pair = try await Pair(rides: rows, status: status)
                try Task.checkCancellation()
                return try accept(rides: pair.rides, status: pair.status, at: Date(), file: file)
            } catch {
                try Task.checkCancellation()
                if let reason = error as? FeedError { failure = reason }
            }
        }
        throw failure
    }
}

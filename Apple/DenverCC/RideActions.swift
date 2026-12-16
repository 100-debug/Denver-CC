import Foundation

/// The site and the app use the same event identity, including the route variant.
enum RideActions {
    static func publicURL(_ url: URL?) -> URL? {
        Feed.publicURL(url)
    }

    static func shareURL(_ ride: Ride) -> URL {
        var site = URLComponents()
        site.scheme = "https"
        site.host = "100-debug.github.io"
        site.path = "/Denver-CC/"
        site.percentEncodedFragment = "ride=" + encodedID(ride)
        return site.url!
    }

    private static func encodedID(_ ride: Ride) -> String {
        // Match the web planner's encodeURIComponent for both UID and deep links.
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.!~*'()")
        return ride.id.addingPercentEncoding(withAllowedCharacters: allowed) ?? ""
    }

    static func directionsURL(_ ride: Ride) -> URL? {
        guard valid(ride.latitude, ride.longitude) else { return nil }
        return URL(string: "https://maps.apple.com/?daddr=\(ride.latitude),\(ride.longitude)")
    }

    private static func valid(_ latitude: Double, _ longitude: Double) -> Bool {
        (-90...90).contains(latitude) && (-180...180).contains(longitude)
    }

    // Check again at export time. A detail view may stay open across a refresh.
    static func isCurrent(_ ride: Ride, now: Date = Date()) -> Bool {
        guard ride.startsAt > now else { return false }
        guard let verification = ride.verifiedAt else { return !ride.unverified } // Legacy feed
        return (0..<86_400).contains(now.timeIntervalSince(verification))
    }

    private struct Event {
        let title: String
        let start: String
        let end: String
        let location: String
        let notes: String
        let organizer: URL?

        init?(_ ride: Ride, now: Date) {
            guard isCurrent(ride, now: now), valid(ride.latitude, ride.longitude) else { return nil }
            title = "\(ride.clubName): \(ride.title)"
            let hours: Double
            if let miles = ride.distance, let mph = ride.pace, miles > 0, mph > 0, (miles / mph).isFinite {
                hours = max(1, miles / mph)
            } else {
                hours = 2
            }
            start = utc.string(from: ride.startsAt)
            end = utc.string(from: ride.startsAt.addingTimeInterval(hours * 3_600))
            let whereToMeet = [ride.startName, ride.startAddress].compactMap { $0 }.joined(separator: ", ")
            location = whereToMeet.isEmpty ? "\(ride.latitude), \(ride.longitude)" : whereToMeet
            organizer = publicURL(ride.url)
            var lines: [String] = []
            if ride.unverified { lines.append("Unverified ride. Confirm with the organizer before leaving.") }
            if let miles = ride.distance { lines.append("\(miles) mi") }
            if let feet = ride.climb { lines.append("\(feet) ft climbing") }
            lines.append("End time is estimated.")
            if let signup = publicURL(ride.signupURL), signup != organizer {
                lines.append("\(ride.signupLabel ?? "Sign up"): \(signup.absoluteString)")
            }
            if let organizer { lines.append("Organizer: " + organizer.absoluteString) }
            lines.append("Map: " + shareURL(ride).absoluteString)
            notes = lines.joined(separator: "\n")
        }
    }

    // UTC keeps both occurrences of 1:30 AM distinct when daylight saving ends.
    private static let utc: DateFormatter = {
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = TimeZone(secondsFromGMT: 0)
        format.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
        return format
    }()

    static func googleURL(_ ride: Ride, now: Date = Date()) -> URL? {
        guard let event = Event(ride, now: now) else { return nil }
        var url = URLComponents()
        url.scheme = "https"
        url.host = "calendar.google.com"
        url.path = "/calendar/render"
        url.queryItems = [
            URLQueryItem(name: "action", value: "TEMPLATE"),
            URLQueryItem(name: "text", value: event.title),
            URLQueryItem(name: "dates", value: "\(event.start)/\(event.end)"),
            URLQueryItem(name: "location", value: event.location),
            URLQueryItem(name: "details", value: event.notes),
            URLQueryItem(name: "ctz", value: "America/Denver")
        ]
        // Calendar parses query items as form data, where a raw '+' means space.
        url.percentEncodedQuery = url.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        return url.url
    }

    static func calendar(_ ride: Ride, now: Date = Date()) -> String? {
        guard let event = Event(ride, now: now) else { return nil }
        var lines = [
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Denver Group Rides//EN", "BEGIN:VEVENT",
            "UID:\(encodedID(ride))@denver-group-rides", "DTSTAMP:" + utc.string(from: now),
            "DTSTART:" + event.start, "DTEND:" + event.end,
            "SUMMARY:" + escaped(event.title), "LOCATION:" + escaped(event.location),
            "GEO:\(ride.latitude);\(ride.longitude)", "DESCRIPTION:" + escaped(event.notes)
        ]
        if let organizer = event.organizer { lines.append("URL:" + organizer.absoluteString) }
        lines += ["END:VEVENT", "END:VCALENDAR"]
        return lines.map(folded).joined(separator: "\r\n") + "\r\n"
    }

    private static func escaped(_ text: String) -> String {
        let normalized = text.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
        return normalized.components(separatedBy: .newlines).map { line in
            line.components(separatedBy: .controlCharacters).joined()
                .replacingOccurrences(of: "\\", with: "\\\\")
                .replacingOccurrences(of: ",", with: "\\,")
                .replacingOccurrences(of: ";", with: "\\;")
        }.joined(separator: "\\n")
    }

    // RFC 5545 counts the space on continuation lines toward the 75-octet limit.
    private static func folded(_ line: String) -> String {
        var count = 0
        var output = ""
        for scalar in line.unicodeScalars {
            if count + scalar.utf8.count > 75 {
                output += "\r\n "
                count = 1
            }
            output.unicodeScalars.append(scalar)
            count += scalar.utf8.count
        }
        return output
    }

    static func canExportGPX(_ ride: Ride, now: Date = Date()) -> Bool {
        guard isCurrent(ride, now: now), ride.verifiedAt != nil, !ride.unverified,
              ride.hasRoute, let first = ride.route.first else { return false }
        return ride.route.allSatisfy { valid($0.latitude, $0.longitude) }
            && ride.route.contains { $0.latitude != first.latitude || $0.longitude != first.longitude }
    }

    static func gpx(_ ride: Ride, now: Date = Date()) -> String? {
        guard canExportGPX(ride, now: now) else { return nil }
        let title = ride.title.components(separatedBy: .controlCharacters.union(.init(charactersIn: "\u{FFFE}\u{FFFF}")))
            .joined(separator: " ")
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
        var xml = """
        <?xml version="1.0" encoding="UTF-8"?>
        <gpx version="1.1" creator="Denver CC" xmlns="http://www.topografix.com/GPX/1/1">
        <trk><name>\(title)</name><trkseg>

        """
        for point in ride.route {
            xml += "<trkpt lat=\"\(decimal(point.latitude))\" lon=\"\(decimal(point.longitude))\">"
            if let meters = point.elevation, meters.isFinite {
                xml += "<ele>\(decimal(meters))</ele>"
            }
            xml += "</trkpt>\n"
        }
        return xml + "</trkseg></trk>\n</gpx>\n"
    }

    // GPX uses xsd:decimal, which disallows scientific notation.
    private static func decimal(_ value: Double) -> String {
        let text = String(value)
        if !text.contains("e") { return text }
        return String(format: "%.10f", locale: Locale(identifier: "en_US_POSIX"), value)
    }
}

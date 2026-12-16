import SwiftUI
import MapKit
import UniformTypeIdentifiers

private typealias DetailState<Value> = SwiftUI.State<Value>

struct RideDetail: View {
    let ride: Ride
    let saved: Bool
    let sample: Bool
    let forecastAt: Date?
    let onSave: () -> Void

    @DetailState private var document: RideDocument?
    @DetailState private var exporting = false
    @DetailState private var failed = false
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let active = !sample && RideActions.isCurrent(ride)
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                heading(active: active)
                if sample {
                    notice("Schedule preview", "Meeting points, routes and actions are available only for current rides.")
                    metrics
                } else if !active {
                    notice("Ride unavailable", "Refresh the schedule to see current rides.")
                } else {
                    if ride.unverified {
                        notice("Unverified ride", "Confirm the start with the organizer before leaving. Route downloads are unavailable.")
                    }
                    metrics
                    organizerLinks
                    meetup
                    tools
                    if let description = ride.description, !description.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("From the organizer").font(.headline).accessibilityAddTraits(.isHeader)
                            Text(verbatim: description)
                                .font(.body).lineSpacing(3)
                                .fixedSize(horizontal: false, vertical: true)
                                .textSelection(.enabled)
                        }
                        .padding(.horizontal, 4)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
        }
        .id(ride.id)
        .fontDesign(.rounded)
        .foregroundStyle(Color.ccInk)
        .tint(Color.ccAccent)
        .background(Color.ccPaper)
        .fileExporter(isPresented: $exporting, document: document,
                      contentType: document?.type ?? .data,
                      defaultFilename: document?.name ?? "Denver CC") { result in
            if case let .failure(error) = result, (error as? CocoaError)?.code != .userCancelled {
                failed = true
            }
            document = nil
        }
        .alert("Couldn’t export the file", isPresented: $failed) {
            Button("OK", role: .cancel) {}
        } message: {
            Text("Check that the ride is current and try saving to a writable folder.")
        }
    }

    private func heading(active: Bool) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Text(verbatim: ride.clubName)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(Color.ccAccent)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if active {
                    Button(action: onSave) {
                        actionIcon(saved ? "bookmark.fill" : "bookmark")
                    }
                    .accessibilityLabel(saved ? "Remove from saved rides" : "Save ride")
                    .help(saved ? "Remove from saved rides" : "Save ride")
                    ShareLink(item: RideActions.shareURL(ride)) {
                        actionIcon("square.and.arrow.up")
                    }
                    .accessibilityLabel("Share ride")
                    .help("Share ride")
                }
            }
            .buttonStyle(.plain)
            Text(verbatim: ride.title)
                .font(.title.weight(.heavy))
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            let pattern = sample ? "EEE, MMM d, yyyy · h:mm a z" : "EEE, MMM d · h:mm a z"
            Label(MountainClock.text(ride.startsAt, pattern), systemImage: "calendar")
                .font(.headline)
            let tags = [
                ride.womenOnly ? "Women only" : nil,
                ride.rideType.map { $0.lowercased() == "mtb" ? "Mountain bike" : $0.capitalized },
                ride.unpaved.map { $0 == 0 ? "Paved" : "\(number($0))% unpaved" }
            ].compactMap { $0 }
            if !tags.isEmpty {
                Text(tags.joined(separator: "  ·  "))
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(Color.ccMuted)
            }
        }
    }

    private func actionIcon(_ symbol: String) -> some View {
        Image(systemName: symbol)
            .font(.body.weight(.semibold))
            .foregroundStyle(Color.ccAccent)
            .frame(width: 44, height: 44)
            .background(Color.ccPanel, in: Circle())
            .contentShape(Rectangle())
    }

    private func notice(_ title: String, _ message: String) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Label(title, systemImage: sample ? "info.circle" : "exclamationmark.triangle")
                .font(.headline)
            Text(message).font(.subheadline).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background((sample ? Color.ccAccent : .orange).opacity(0.12), in: RoundedRectangle(cornerRadius: 18))
    }

    private func number(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(0...1)))
    }

    @ViewBuilder
    private var metrics: some View {
        if ride.distance == nil && ride.climb == nil && ride.pace == nil {
            Label("Distance, climbing and pace weren’t listed.", systemImage: "info.circle")
                .font(.subheadline)
                .foregroundStyle(Color.ccMuted)
        } else {
            metricStrip
        }
    }

    private var metricStrip: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
            : AnyLayout(HStackLayout(alignment: .top, spacing: 6))
        return layout {
            metric("Distance", ride.distance, "mi")
            metric("Climb", ride.climb, "ft")
            metric("Pace", ride.pace, "mph")
        }
        .padding(14)
        .background(Color.ccNight, in: RoundedRectangle(cornerRadius: 18))
    }

    private func metric(_ name: String, _ value: Double?, _ unit: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(name).font(.caption.weight(.medium)).foregroundStyle(.white.opacity(0.82))
            if let value {
                HStack(alignment: .firstTextBaseline, spacing: 3) {
                    Text(number(value)).font(.title3.bold()).monospacedDigit()
                    Text(unit).font(.caption.bold())
                }
                .lineLimit(1)
                .minimumScaleFactor(0.7)
                .foregroundStyle(Color.ccLime)
            } else {
                Text("Not listed").font(.subheadline.weight(.medium)).foregroundStyle(.white)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private var organizerLinks: some View {
        let signup = RideActions.publicURL(ride.signupURL)
        let organizer = RideActions.publicURL(ride.url)
        if let primary = signup ?? organizer {
            Link(destination: primary) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(signup != nil ? (ride.signupLabel ?? "Sign up") : "View organizer’s page")
                            .multilineTextAlignment(.leading)
                        if let host = primary.host {
                            Text(verbatim: host).font(.caption).lineLimit(1).truncationMode(.middle)
                        }
                    }
                    Spacer(minLength: 6)
                    Image(systemName: "arrow.up.right")
                }
                .font(.headline)
                .foregroundStyle(Color.ccNight)
                .padding(.horizontal, 16)
                .padding(.vertical, 6)
                .frame(minHeight: 48)
                .background(Color.ccLime, in: RoundedRectangle(cornerRadius: 16))
            }
            .buttonStyle(.plain)
        }
    }

    private var meetup: some View {
        VStack(alignment: .leading, spacing: 0) {
            RideMap(ride: ride)
                .frame(height: ride.hasRoute ? 226 : 176)
            VStack(alignment: .leading, spacing: 10) {
                if ride.hasRoute, let profile = RideProfile(points: ride.route) {
                    profile
                    Divider()
                }
                Label(ride.hasRoute ? "Start point" : "Meetup pin only", systemImage: "mappin.and.ellipse")
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(Color.ccAccent)
                    .accessibilityAddTraits(.isHeader)
                VStack(alignment: .leading, spacing: 3) {
                    if let name = ride.startName {
                        Text(verbatim: name).font(.headline)
                    }
                    if let address = ride.startAddress {
                        Text(verbatim: address).font(.subheadline)
                    }
                    Text(verbatim: String(format: "%.5f, %.5f", locale: Locale(identifier: "en_US_POSIX"),
                                          ride.latitude, ride.longitude))
                        .font(.footnote.monospacedDigit()).foregroundStyle(Color.ccMuted)
                }
                .textSelection(.enabled)
                if let url = RideActions.directionsURL(ride) {
                    Link(destination: url) {
                        Label("Directions in Maps", systemImage: "arrow.triangle.turn.up.right.diamond.fill")
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(Color.ccAccent)
                            .padding(.horizontal, 8)
                            .frame(maxWidth: .infinity, minHeight: 44)
                            .background(Color.ccAccent.opacity(0.10), in: RoundedRectangle(cornerRadius: 12))
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(14)
        }
        .background(Color.ccPanel)
        .clipShape(RoundedRectangle(cornerRadius: 18))
    }

    private var tools: some View {
        VStack(spacing: 0) {
            Button {
                export(RideActions.calendar(ride), extension: "ics")
            } label: {
                row("Save calendar file (.ics)", "calendar.badge.plus", "arrow.down.to.line")
            }
            if let url = RideActions.googleURL(ride) {
                Divider()
                Link(destination: url) {
                    row("Add to Google Calendar", "calendar", "arrow.up.right")
                }
            }
            if RideActions.canExportGPX(ride) {
                Divider()
                Button {
                    export(RideActions.gpx(ride), extension: "gpx")
                } label: {
                    row("Export route (.gpx)", "point.topleft.down.to.point.bottomright.curvepath", "arrow.down.to.line")
                }
            } else if ride.hasRoute {
                Divider()
                Text("GPX downloads require a route verified in the past 24 hours.")
                    .font(.footnote).foregroundStyle(Color.ccMuted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 10)
            }
            if ride.hasRoute, let forecastAt {
                Divider()
                Link(destination: RideActions.shareURL(ride)) {
                    row("Check route weather on the web", "cloud.sun", "arrow.up.right",
                        detail: "Forecast feed checked " + MountainClock.text(forecastAt, "MMM d, h:mm a z"))
                }
            }
            if let organizer = RideActions.publicURL(ride.url),
               let signup = RideActions.publicURL(ride.signupURL), organizer != signup {
                Divider()
                Link(destination: organizer) {
                    row("Organizer’s page", "person.2", "arrow.up.right")
                }
            }
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 14)
        .padding(.vertical, 4)
        .background(Color.ccPanel, in: RoundedRectangle(cornerRadius: 18))
    }

    private func row(_ label: String, _ symbol: String, _ action: String, detail: String? = nil) -> some View {
        HStack(spacing: 10) {
            Image(systemName: symbol).frame(width: 22)
            VStack(alignment: .leading, spacing: 3) {
                Text(label)
                if let detail {
                    Text(detail).font(.caption).foregroundStyle(Color.ccMuted)
                }
            }
            .multilineTextAlignment(.leading)
            Spacer(minLength: 4)
            Image(systemName: action).font(.footnote)
        }
        .font(.subheadline.weight(.semibold))
        .foregroundStyle(Color.ccAccent)
        .padding(.vertical, 6)
        .frame(minHeight: 46)
        .contentShape(Rectangle())
    }

    private func export(_ text: String?, extension suffix: String) {
        guard !sample, let text else { failed = true; return }
        document = RideDocument(text, title: ride.title, suffix: suffix)
        exporting = true
    }
}

private struct RideDocument: FileDocument {
    static var readableContentTypes: [UTType] { [.data] }
    private let data: Data
    let type: UTType
    let name: String

    init(_ text: String, title: String, suffix: String) {
        data = Data(text.utf8)
        type = UTType(filenameExtension: suffix) ?? .data
        let title = title.components(separatedBy: CharacterSet.alphanumerics.inverted)
            .filter { !$0.isEmpty }.joined(separator: " ")
        name = "\(title.isEmpty ? "Denver CC" : String(title.prefix(50))).\(suffix)"
    }

    init(configuration: ReadConfiguration) throws {
        throw CocoaError(.fileReadUnsupportedScheme)
    }

    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: data)
    }
}

private struct RideMap: View {
    private let pin: CLLocationCoordinate2D
    private let route: [CLLocationCoordinate2D]
    private let overview: MapCameraPosition
    @DetailState private var position: MapCameraPosition

    init(ride: Ride) {
        pin = CLLocationCoordinate2D(latitude: ride.latitude, longitude: ride.longitude)
        route = ride.hasRoute ? ride.route.map {
            CLLocationCoordinate2D(latitude: $0.latitude, longitude: $0.longitude)
        } : []
        overview = route.isEmpty
            ? .region(MKCoordinateRegion(center: pin, latitudinalMeters: 1_200, longitudinalMeters: 1_200))
            : .automatic
        _position = DetailState(initialValue: overview)
    }

    var body: some View {
        Map(position: $position, interactionModes: [.pan, .zoom]) {
            if !route.isEmpty {
                MapPolyline(coordinates: route).stroke(.white.opacity(0.85), lineWidth: 7)
                MapPolyline(coordinates: route).stroke(Color.ccNight, lineWidth: 4)
            }
            // The actual meeting point can be away from the first point of the track.
            Marker("Start", systemImage: "bicycle", coordinate: pin).tint(Color.ccAccent)
        }
        .mapStyle(.standard(elevation: .flat, emphasis: .muted))
        .overlay(alignment: .topTrailing) {
            if position.positionedByUser {
                Button {
                    position = overview
                } label: {
                    Image(systemName: "arrow.up.left.and.arrow.down.right")
                        .frame(width: 44, height: 44)
                        .background(.regularMaterial, in: Circle())
                }
                .accessibilityLabel("Reset map")
                .buttonStyle(.plain)
                .padding(8)
            }
        }
    }
}

/// A distance axis accounts for uneven GPS sampling. Missing elevation breaks the line.
private struct RideProfile: View {
    private let paths: [[CGPoint]]
    private let range: String

    init?(points: [TrackPoint]) {
        var previous: MKMapPoint?
        var distance = 0.0
        var segments: [[CGPoint]] = []
        var segment: [CGPoint] = []
        for point in points {
            let current = MKMapPoint(CLLocationCoordinate2D(latitude: point.latitude, longitude: point.longitude))
            if let previous { distance += current.distance(to: previous) }
            previous = current
            if let height = point.elevation, height.isFinite {
                segment.append(CGPoint(x: distance, y: height))
            } else if !segment.isEmpty {
                if segment.count > 1 { segments.append(segment) }
                segment = []
            }
        }
        if segment.count > 1 { segments.append(segment) }
        let heights = segments.joined().map(\.y)
        guard distance > 0, let low = heights.min(), let high = heights.max() else { return nil }
        let span = max(1, high - low)
        paths = segments.map { segment in
            segment.map { CGPoint(x: $0.x / distance, y: (high - $0.y) / span) }
        }
        let feet = { (meters: CGFloat) in Double(meters / 0.3048).formatted(.number.precision(.fractionLength(0))) }
        range = low == high ? "\(feet(low)) ft" : "\(feet(low))–\(feet(high)) ft"
    }

    var body: some View {
        VStack(spacing: 8) {
            HStack {
                Text("Elevation").fontWeight(.semibold)
                Spacer(minLength: 6)
                Text(range).monospacedDigit().foregroundStyle(Color.ccMuted)
            }
            .font(.footnote)
            Canvas { context, size in
                let color = Color.ccAccent
                for path in paths {
                    let line = path.map { CGPoint(x: $0.x * size.width, y: 2 + $0.y * (size.height - 6)) }
                    guard let start = line.first, let end = line.last else { continue }
                    var drawing = Path()
                    drawing.addLines(line)
                    context.stroke(drawing, with: .color(color), lineWidth: 2)
                    drawing.addLine(to: CGPoint(x: end.x, y: size.height))
                    drawing.addLine(to: CGPoint(x: start.x, y: size.height))
                    drawing.closeSubpath()
                    context.fill(drawing, with: .linearGradient(
                        Gradient(colors: [color.opacity(0.34), color.opacity(0.03)]),
                        startPoint: .zero, endPoint: CGPoint(x: 0, y: size.height)))
                }
            }
            .frame(height: 58)
        }
        .accessibilityElement(children: .combine)
    }
}

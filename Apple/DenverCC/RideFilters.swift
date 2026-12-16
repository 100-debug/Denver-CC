import Foundation

// Store stable case names, independently of the labels presented to riders.
private protocol RideFilterChoice: Codable, CaseIterable, Hashable {
    static var any: Self { get }
    var label: String { get }
}

struct RideFilters: Codable, Equatable {
    enum Start: String, RideFilterChoice {
        case any, early, mid, late
        var label: String {
            switch self {
            case .any: "Any time"
            case .early: "Before 9 am"
            case .mid: "9 am to noon"
            case .late: "Noon onward"
            }
        }
    }

    enum Distance: String, RideFilterChoice {
        case any, short, medium, long
        var label: String {
            switch self {
            case .any: "Any distance"
            case .short: "Under 20 mi"
            case .medium: "20 to <50 mi"
            case .long: "50+ mi"
            }
        }
    }

    enum RideType: String, RideFilterChoice {
        case any, road, gravel, mtb
        var label: String {
            switch self {
            case .any: "Any bike"
            case .road: "Road"
            case .gravel: "Gravel"
            case .mtb: "Mountain bike"
            }
        }
    }

    enum Surface: String, RideFilterChoice {
        case any, paved, mixed, dirt
        var label: String {
            switch self {
            case .any: "Any surface"
            case .paved: "0% unpaved"
            case .mixed: "Some unpaved"
            case .dirt: "50%+ unpaved"
            }
        }
    }

    enum Pace: String, RideFilterChoice {
        case any, social, steady, fast
        var label: String {
            switch self {
            case .any: "Any pace"
            case .social: "Under 14 mph"
            case .steady: "14 to <18 mph"
            case .fast: "18+ mph"
            }
        }
    }

    enum Climb: String, RideFilterChoice {
        case any, flat, hilly, steep
        var label: String {
            switch self {
            case .any: "Any gain"
            case .flat: "Under 1,000 ft"
            case .hilly: "1,000 to <3,000 ft"
            case .steep: "3,000+ ft"
            }
        }
    }

    enum Route: String, RideFilterChoice {
        case any, posted, pin
        var label: String {
            switch self {
            case .any: "Any listing"
            case .posted: "Route posted"
            case .pin: "Meetup pin only"
            }
        }
    }

    var area = "all"
    var query = ""
    var includeUnknown = true
    var time: Start = .any
    var distance: Distance = .any
    var type: RideType = .any
    var surface: Surface = .any
    var pace: Pace = .any
    var climb: Climb = .any
    var route: Route = .any

    var labels: [String] {
        [time == .any ? nil : time.label,
         distance == .any ? nil : distance.label,
         type == .any ? nil : type.label,
         surface == .any ? nil : surface.label,
         pace == .any ? nil : pace.label,
         climb == .any ? nil : climb.label,
         route == .any ? nil : route.label].compactMap { $0 }
    }

    var activeCount: Int { labels.count }

    private static let denver: Calendar = {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "America/Denver")!
        return calendar
    }()

    /// nil excludes the ride. An empty array means every requested field
    /// matched. Otherwise the array explains why the match is incomplete.
    func missing(_ ride: Ride) -> [String]? {
        guard area == "all" || ride.region == area else { return nil }
        let search = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if !search.isEmpty {
            let fields: [String?] = [ride.title, ride.clubName, ride.startName, ride.startAddress]
            guard fields.contains(where: { $0?.localizedCaseInsensitiveContains(search) == true }) else { return nil }
        }
        if time != .any {
            let hour = Self.denver.component(.hour, from: ride.startsAt)
            let start: Start = hour < 9 ? .early : hour < 12 ? .mid : .late
            guard start == time else { return nil }
        }
        let posted = ride.hasRoute
        guard route == .any || (route == .posted) == posted else { return nil }

        var missingFields: [String] = []
        func match<T: RideFilterChoice>(_ requested: T, _ actual: T?, _ label: String) -> Bool {
            if requested == .any { return true }
            if let actual { return requested == actual }
            missingFields.append(label)
            return includeUnknown
        }
        func number(_ value: Double?) -> Double? {
            guard let value, value.isFinite, value >= 0 else { return nil }
            return value
        }
        let mileage: Distance? = number(ride.distance).map { $0 < 20 ? .short : $0 < 50 ? .medium : .long }
        let kind = ride.rideType.flatMap { RideType(rawValue: $0.lowercased()) }
        let terrain: Surface? = number(ride.unpaved).flatMap { percent in
            guard percent <= 100 else { return nil }
            if percent == 0 { return .paved }
            // Some unpaved includes routes with at least 50% unpaved.
            return surface == .dirt && percent >= 50 ? .dirt : .mixed
        }
        let speed: Pace? = number(ride.pace).map { $0 < 14 ? .social : $0 < 18 ? .steady : .fast }
        let ascent: Climb? = number(ride.climb).map { $0 < 1000 ? .flat : $0 < 3000 ? .hilly : .steep }
        guard match(distance, mileage, "distance"), match(type, kind, "ride type"),
              match(surface, terrain, "surface"), match(pace, speed, "pace"),
              match(climb, ascent, "elevation gain") else { return nil }
        return missingFields
    }
}

#if !DCC_TESTING
import SwiftUI

// Use the property wrapper directly across SDKs with and without the State macro.
private typealias DraftState<Value> = SwiftUI.State<Value>

struct RideFilterSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Binding private var filters: RideFilters
    @DraftState private var draft: RideFilters
    let rides: [Ride]
    let sample: Bool

    init(filters: Binding<RideFilters>, rides: [Ride], sample: Bool = false) {
        self.sample = sample
        _filters = filters
        _draft = State(initialValue: filters.wrappedValue)
        self.rides = rides
    }

    private var cleared: RideFilters {
        var reset = RideFilters()
        reset.area = draft.area
        reset.query = draft.query
        return reset
    }

    private var summary: (total: Int, text: String) {
        let visible = rides.compactMap { draft.missing($0) }
        let partial = visible.filter { !$0.isEmpty }
        let known = visible.count - partial.count
        var text = known == 1 ? "1 match" : "\(known) matches"
        if !partial.isEmpty {
            let fields = Set(partial.joined())
            let field = fields.count == 1 ? fields.first! : "details"
            text += " · \(partial.count) missing \(field)"
        }
        return (visible.count, text)
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("Ride filters")
                    .font(.title2.bold())
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                    .keyboardShortcut(.cancelAction)
                    .buttonStyle(.plain)
                    .foregroundStyle(Color.ccAccent)
                    .frame(minHeight: 44)
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 8)

            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    group {
                        choice("Start (MT)", "clock", $draft.time)
                        choice("Distance", "ruler", $draft.distance)
                        choice("Pace", "speedometer", $draft.pace)
                        choice("Climbing", "mountain.2", $draft.climb)
                    }
                    group {
                        choice("Ride type", "bicycle", $draft.type)
                        choice("Surface", "road.lanes", $draft.surface)
                        if !sample { choice("Route", "map", $draft.route) }
                    }
                    group {
                        Toggle("Include unknown details", isOn: $draft.includeUnknown)
                            .toggleStyle(.switch)
                            .font(.body.weight(.medium))
                            .frame(minHeight: 44)
                        Text("Keep rides with missing measurements. Rides that conflict with a filter stay hidden.")
                            .font(.footnote)
                            .foregroundStyle(Color.ccMuted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Button("Clear filters") { draft = cleared }
                        .buttonStyle(.plain)
                        .foregroundStyle(Color.ccAccent)
                        .disabled(draft == cleared)
                        .frame(minHeight: 44)
                        .accessibilityHint("Keeps your search and selected area.")
                }
                .padding(.horizontal, 16)
                .padding(.bottom, 12)
            }

            let result = summary
            VStack(spacing: 10) {
                Text(result.text)
                    .font(.subheadline.weight(.semibold))
                    .multilineTextAlignment(.center)
                    .monospacedDigit()
                    .fixedSize(horizontal: false, vertical: true)
                Button {
                    filters = draft
                    dismiss()
                } label: {
                    Text(result.total == 1 ? "Apply · 1 ride" : "Apply · \(result.total) rides")
                        .font(.headline)
                        .foregroundStyle(Color.ccNight)
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .background(Color.ccLime, in: RoundedRectangle(cornerRadius: 14))
                }
                .buttonStyle(.plain)
                .keyboardShortcut(.defaultAction)
            }
            .padding(16)
            .background(Color.ccPanel)
            .overlay(alignment: .top) { Color.ccLine.frame(height: 1) }
        }
        .fontDesign(.rounded)
        .tint(Color.ccAccent)
        .foregroundStyle(Color.ccInk)
        .background(Color.ccPaper)
        #if os(macOS)
        .frame(minWidth: 390, idealWidth: 440, minHeight: 420, idealHeight: 680)
        #endif
    }

    private func group<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 4, content: content)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(Color.ccPanel, in: RoundedRectangle(cornerRadius: 16))
    }

    private func choice<T: RideFilterChoice>(_ title: String, _ symbol: String, _ selection: Binding<T>) -> some View {
        let label = Label(title, systemImage: symbol)
            .font(.subheadline.weight(.medium))
            .accessibilityHidden(true)
        let picker = Picker(title, selection: selection) {
            ForEach(Array(T.allCases), id: \.self) { value in
                Text(value.label).tag(value)
            }
        }
        .pickerStyle(.menu)
        .labelsHidden()
        .accessibilityLabel(title)
        .frame(minHeight: 44)
        return ViewThatFits(in: .horizontal) {
            HStack {
                label.fixedSize()
                Spacer(minLength: 4)
                picker.fixedSize()
            }
            VStack(alignment: .leading, spacing: 0) {
                label
                picker
            }
        }
    }
}
#endif

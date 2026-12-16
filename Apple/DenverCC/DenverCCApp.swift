import SwiftUI
import CryptoKit

@main
struct DenverCCApp: App {
    var body: some Scene {
        WindowGroup {
            Planner()
                .tint(.ccAccent)
                .fontDesign(.rounded)
#if os(macOS)
                .frame(minWidth: 880, minHeight: 630)
#endif
        }
#if os(macOS)
        .defaultSize(width: 1100, height: 830)
        .commands { CommandGroup(replacing: .newItem) {} }
#endif
    }
}

enum MountainClock {
    static let zone = TimeZone(identifier: "America/Denver")!
    static let calendar: Calendar = {
        var value = Calendar(identifier: .gregorian)
        value.timeZone = zone
        return value
    }()
    static func text(_ date: Date, _ pattern: String) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = zone
        formatter.dateFormat = pattern
        return formatter.string(from: date)
    }
    static func day(_ date: Date) -> Date { calendar.startOfDay(for: date) }
    static func week(_ date: Date) -> [Date] {
        (0..<7).compactMap { calendar.date(byAdding: .day, value: $0, to: day(date)) }
    }
}

struct SavedRide: Codable, Identifiable {
    let id: String
    let title: String
    let date: Date
    private let signature: String

    init(_ ride: Ride) {
        id = ride.id
        title = ride.title
        date = ride.startsAt
        signature = Self.signature(ride)
    }

    private static func signature(_ ride: Ride) -> String {
        let start = "\(ride.latitude),\(ride.longitude)"
        let measures = "\(ride.distance ?? -1)/\(ride.climb ?? -1)"
        let fingerprint = start + "/" + measures
        return Data(SHA256.hash(data: Data(fingerprint.utf8))).base64EncodedString()
    }

    func change(_ ride: Ride) -> String? {
        if ride.startsAt != date { return "Moved from " + MountainClock.text(date, "EEE h:mm a") + " MT" }
        return !ride.unverified && signature != Self.signature(ride) ? "Meetup or route details changed" : nil
    }
}

enum RideSection: String, CaseIterable {
    case rides = "Rides", map = "Map", saved = "Saved"
    var icon: String {
        switch self {
        case .rides: "bicycle"
        case .map: "map"
        case .saved: "bookmark"
        }
    }
}

@MainActor
final class PlannerModel: ObservableObject {
    private static let savedKey = "cc.bookmarks.1"
    private static let filterKey = "cc.filters.1"
    private static let archiveTime = ISO8601DateFormatter().date(from: "2026-12-15T18:25:00-07:00")!
    @Published private var live: Snapshot?
    @Published private var preview: Snapshot?
    private var lastTry: Date?
    private var pendingLink: String?
    @Published var now = Date()
    @Published var selectedDay: Date?
    @Published var selectedID: String?
    @Published var section: RideSection = .rides
    @Published var loading = false
    @Published var networkFailed = false
    @Published var note: String?
    @Published var saved: [SavedRide] {
        didSet {
            if let data = try? JSONEncoder().encode(saved) {
                UserDefaults.standard.set(data, forKey: Self.savedKey)
            }
        }
    }
    @Published var filters: RideFilters {
        didSet {
            guard filters != oldValue else { return }
            selectedID = nil
            chooseDay(reset: true)
            guard !sample else { return }
            if let data = try? JSONEncoder().encode(filters) {
                UserDefaults.standard.set(data, forKey: Self.filterKey)
            }
        }
    }
    private var priorFilters: RideFilters?
    var sample: Bool { preview != nil }
    var snapshot: Snapshot? { preview ?? live }
    var clock: Date { sample ? Self.archiveTime : now }
    var days: [Date] { MountainClock.week(clock) }
    var currentDay: Date { selectedDay ?? days[0] }
    var expired: Bool {
        guard let snapshot else { return false }
        return !(0..<86_400).contains(clock.timeIntervalSince(snapshot.generatedAt))
    }
    var upcoming: [Ride] { snapshot?.upcoming(at: clock) ?? [] }
    var results: [Ride] { upcoming.filter { filters.missing($0) != nil } }
    var dayRides: [Ride] { results.filter { MountainClock.day($0.startsAt) == currentDay } }
    var visible: [Ride] {
        if section == .saved { return upcoming.filter { isSaved($0) } }
        return dayRides
    }
    var unavailable: [SavedRide] {
        guard !sample else { return [] }
        let ids = Set(upcoming.map(\.id))
        return saved.filter { !ids.contains($0.id) }
    }
    var selected: Ride? { upcoming.first { $0.id == selectedID } }
    var hasFilters: Bool { filters != RideFilters() }

    init() {
        let defaults = UserDefaults.standard
        filters = (try? JSONDecoder().decode(RideFilters.self, from: defaults.data(forKey: Self.filterKey) ?? Data())) ?? RideFilters()
        saved = (try? JSONDecoder().decode([SavedRide].self, from: defaults.data(forKey: Self.savedKey) ?? Data())) ?? []
        prune()
        if ProcessInfo.processInfo.arguments.contains("--preview-week") { showPreview() }
        else {
            live = Feed.cached(at: now)
            if live != nil { chooseDay() }
        }
    }

    func bookmark(_ ride: Ride) -> SavedRide? { saved.first { $0.id == ride.id } }
    func isSaved(_ ride: Ride) -> Bool { bookmark(ride) != nil }
    func toggle(_ ride: Ride) {
        guard !sample, upcoming.contains(where: { $0.id == ride.id }) else { return }
        if isSaved(ride) { saved.removeAll { $0.id == ride.id } }
        else { saved.append(SavedRide(ride)) }
        if section == .saved && !isSaved(ride) { selectedID = nil }
    }

    private func prune() {
        let cutoff = now.addingTimeInterval(-604_800)
        if saved.contains(where: { $0.date <= cutoff }) { saved.removeAll { $0.date <= cutoff } }
    }

    func chooseDay(reset: Bool = false) {
        let week = days
        let matches = results
        let first = matches.first ?? upcoming.first
        if selectedDay == nil || !week.contains(currentDay) ||
            (reset && !matches.contains(where: { MountainClock.day($0.startsAt) == currentDay })) {
            selectedDay = first.map { MountainClock.day($0.startsAt) } ?? week[0]
        }
    }

    func selectDay(_ day: Date) {
        selectedDay = day
        selectedID = nil
    }

    func showPreview() {
        guard !sample else { return }
        guard let rides = Bundle.main.url(forResource: "desk-rides", withExtension: "json"),
              let status = Bundle.main.url(forResource: "desk-status", withExtension: "json"),
              let archive = try? Feed.decode(rides: Data(contentsOf: rides), status: Data(contentsOf: status),
                                             at: Self.archiveTime) else {
            note = "The example week is unavailable."
            return
        }
        priorFilters = filters
        preview = archive
        filters = RideFilters()
        section = .rides
        selectedDay = nil
        selectedID = nil
        chooseDay()
    }

    func leavePreview() {
        guard sample else { return }
        preview = nil
        filters = priorFilters ?? RideFilters()
        priorFilters = nil
        section = .rides
        now = Date()
        selectedDay = nil
        selectedID = nil
        chooseDay()
    }

    func tick() async {
        now = Date()
        prune()
        guard !sample else { return }
        if expired {
            live = nil
            networkFailed = true
            _ = Feed.cached(at: now)
        }
        if !days.contains(currentDay) { selectedDay = nil; chooseDay() }
        if selectedID != nil && selected == nil { selectedID = nil; note = "This ride is no longer upcoming." }
        if now.timeIntervalSince(lastTry ?? .distantPast) >= 900 { await refresh() }
    }

    func refresh() async {
        guard !loading, !sample else { return }
        loading = true
        lastTry = Date()
        defer { loading = false }
        do {
            let updated = try await Feed.load()
            if let live, updated.generatedAt < live.generatedAt || (updated.isLegacy && !live.isLegacy) {
                throw URLError(.badServerResponse)
            }
            let firstLoad = live == nil
            live = updated
            networkFailed = false
            now = Date()
            guard !sample else { return }
            if firstLoad { selectedDay = nil }
            if let selected {
                selectedDay = MountainClock.day(selected.startsAt)
            } else if selectedID != nil {
                selectedID = nil
                note = "This ride is no longer listed."
            }
            chooseDay()
        } catch {
            networkFailed = true
            now = Date()
            if let live, now.timeIntervalSince(live.generatedAt) >= 86_400 { self.live = nil; selectedID = nil }
        }
        if let pendingLink, !sample { resolve(pendingLink) }
    }

    func open(_ url: URL) async {
        guard url.scheme?.lowercased() == "dccride", url.host == "ride",
              url.user == nil, url.password == nil, url.port == nil,
              url.pathComponents.count == 2, url.query == nil, url.fragment == nil,
              let id = url.pathComponents.last, !id.isEmpty, id.utf8.count <= 180 else { return }
        leavePreview()
        pendingLink = id
        if upcoming.contains(where: { $0.id == id }) { resolve(id) }
        else { await refresh() }
    }

    private func resolve(_ id: String) {
        pendingLink = nil
        guard let ride = upcoming.first(where: { $0.id == id }) else {
            note = networkFailed ? "Reconnect to look up this ride." : "This ride is no longer listed."
            return
        }
        section = .rides
        selectedDay = MountainClock.day(ride.startsAt)
        selectedID = id
    }
}

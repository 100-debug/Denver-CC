import SwiftUI
import MapKit

private typealias ScreenState<T> = SwiftUI.State<T>

extension Color {
    private static func adaptive(_ light: UInt32, _ dark: UInt32) -> Color {
#if os(macOS)
        typealias PlatformColor = NSColor
#else
        typealias PlatformColor = UIColor
#endif
        @Sendable func rgb(_ hex: UInt32) -> PlatformColor {
            PlatformColor(red: CGFloat(hex >> 16) / 255, green: CGFloat(hex >> 8 & 255) / 255,
                          blue: CGFloat(hex & 255) / 255, alpha: 1)
        }
#if os(macOS)
        return Color(nsColor: NSColor(name: nil) { mode in
            rgb(mode.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light)
        })
#else
        return Color(uiColor: UIColor { rgb($0.userInterfaceStyle == .dark ? dark : light) })
#endif
    }
    static let ccInk = adaptive(0x122F2D, 0xF1F8F3)
    static let ccMuted = adaptive(0x536967, 0xA8BDB7)
    static let ccPaper = adaptive(0xF2F5F0, 0x0E1D1C)
    static let ccPanel = adaptive(0xFFFFFF, 0x192D2A)
    static let ccAccent = adaptive(0x096557, 0x82DFC9)
    static let ccLine = adaptive(0xDCE6E0, 0x344944)
    static let ccLime = Color(red: 0.82, green: 0.97, blue: 0.41)
    static let ccNight = Color(red: 0.024, green: 0.169, blue: 0.161)
}

private let regions = [("all", "All areas"), ("denver", "Denver"), ("boulder", "Boulder"),
                       ("foco", "Fort Collins"), ("mountains", "Mountains")]

private func areaName(_ code: String) -> String {
    regions.first(where: { $0.0 == code })?.1 ?? code.capitalized
}

struct Planner: View {
    @StateObject private var model = PlannerModel()
    @Environment(\.scenePhase) private var phase
    @ScreenState private var showingFilters = false
    @ScreenState private var showingStatus = false
    @ScreenState private var searchShown = false

    var body: some View {
        GeometryReader { proxy in
            if proxy.size.width >= 820 {
                HStack(spacing: 0) {
                    browser(wide: true)
                        .frame(width: min(495, max(390, proxy.size.width * 0.425)))
                    Divider()
                    desktop
                }
            } else {
                NavigationStack {
                    browser(wide: false)
                        .navigationDestination(isPresented: Binding(
                            get: { model.selected != nil },
                            set: { if !$0 { model.selectedID = nil } }
                        )) {
                            if let ride = model.selected { details(ride) }
                        }
                }
            }
        }
        .background(Color.ccPaper.ignoresSafeArea())
        .foregroundStyle(Color.ccInk)
        .sheet(isPresented: $showingFilters) {
            RideFilterSheet(filters: $model.filters, rides: model.upcoming, sample: model.sample)
        }
        .sheet(isPresented: $showingStatus) { StatusSheet(model: model) }
        .onOpenURL { url in Task { await model.open(url) } }
        .onChange(of: phase) { _, new in if new == .active { Task { await model.tick() } } }
        .task {
            await model.tick()
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(30)) } catch { return }
                if phase == .active { await model.tick() }
            }
        }
        .alert("Ride update", isPresented: Binding(get: { model.note != nil },
                                                 set: { if !$0 { model.note = nil } })) {
            Button("OK") { model.note = nil }
        } message: { Text(model.note ?? "") }
    }

    private func details(_ ride: Ride) -> some View {
        RideDetail(ride: ride, saved: model.isSaved(ride), sample: model.sample,
                   forecastAt: model.snapshot?.forecastAt, onSave: { model.toggle(ride) })
            .id(ride.id)
            .background(Color.ccPaper)
    }

    @ViewBuilder private var desktop: some View {
        VStack(spacing: 0) {
            if let selected = model.selected {
                HStack {
                    Button { model.selectedID = nil } label: {
                        Label(model.sample ? "Example week" : "All starts", systemImage: "chevron.left")
                    }
                    .buttonStyle(.plain).foregroundStyle(Color.ccAccent)
                    Spacer()
                    Text(MountainClock.text(selected.startsAt, "EEEE, MMM d")).foregroundStyle(Color.ccMuted)
                }
                .font(.subheadline.weight(.semibold)).padding(.horizontal, 22).frame(height: 55)
                Divider()
                details(selected)
            } else if model.sample {
                if let first = model.visible.first { details(first) }
                else { quietPanel("Choose a day", "Select a ride to see the details for that day.") }
            } else if !model.visible.isEmpty {
                startMap
            } else {
                quietPanel("Denver CC", "Ride starts will appear here when a day has matches.")
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func quietPanel(_ title: String, _ message: String) -> some View {
        VStack(spacing: 14) {
            Skyline().frame(width: 240, height: 110).clipShape(RoundedRectangle(cornerRadius: 28))
            Text(title).font(.title2.bold())
            Text(message).foregroundStyle(Color.ccMuted)
        }.multilineTextAlignment(.center).padding(28).frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var startMap: some View {
        StartMap(rides: model.visible) { ride in model.selectedID = ride.id }
            .id(model.visible.map { "\($0.id),\($0.latitude),\($0.longitude)" })
    }

    private func browser(wide: Bool) -> some View {
        VStack(spacing: 0) {
            masthead
            if model.section != .saved && model.snapshot != nil {
                if searchShown || !model.filters.query.isEmpty { searchField }
                dateStrip
                if !model.filters.labels.isEmpty { activeTags }
            }
            if model.section == .map && !wide && !model.visible.isEmpty && !model.sample {
                startMap
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        if model.section == .saved {
                            savedList
                        } else if model.snapshot != nil {
                            dayList
                        } else {
                            firstLoad
                        }
                    }
                    .padding(.horizontal, 15).padding(.vertical, 15)
                }
                .id(model.section.rawValue + "-" + String(model.currentDay.timeIntervalSince1970))
                .scrollDismissesKeyboard(.interactively)
                .refreshable { if !model.sample { await model.refresh() } }
            }
            bottomNav(wide: wide)
        }
        .background(Color.ccPaper)
    }

    private var masthead: some View {
        VStack(spacing: 6) {
            HStack(spacing: 9) {
                Text("Denver CC").font(.system(.title, design: .rounded, weight: .black))
                    .tracking(-1).lineLimit(1).minimumScaleFactor(0.7)
                Spacer()
                if model.section != .saved && model.snapshot != nil {
                    Button {
                        if searchShown || !model.filters.query.isEmpty {
                            model.filters.query = ""
                            searchShown = false
                        } else { searchShown = true }
                    } label: {
                        Image(systemName: searchShown || !model.filters.query.isEmpty ? "xmark" : "magnifyingglass")
                            .frame(width: 38, height: 38).background(.white.opacity(0.13), in: Circle())
                    }
                    .accessibilityLabel(searchShown ? "Close search" : "Search rides")
                    Button { showingFilters = true } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "slider.horizontal.3")
                            Text(model.filters.activeCount == 0 ? "Filters" : "\(model.filters.activeCount)")
                                .font(.subheadline.bold())
                        }
                        .foregroundStyle(Color.ccNight).padding(.horizontal, 13).frame(minHeight: 38)
                        .background(Color.ccLime, in: Capsule())
                    }.accessibilityLabel("Filters, \(model.filters.activeCount) active")
                }
            }
            HStack(spacing: 4) {
                if model.sample {
                    Menu {
                        ForEach(regions, id: \.0) { code, name in
                            Button(name) { model.filters.area = code }
                        }
                    } label: {
                        Text("Sample · " + (model.filters.area == "all" ? "Dec 2026" : areaName(model.filters.area)))
                        Image(systemName: "chevron.down")
                    }.menuStyle(.borderlessButton).fixedSize()
                    Spacer()
                    Button("Exit sample") {
                        model.leavePreview()
                        Task { await model.refresh() }
                    }.foregroundStyle(Color.ccLime)
                } else {
                    Button { showingStatus = true } label: {
                        HStack(spacing: 6) {
                            Circle().fill(hasWarning ? Color.orange : Color.ccLime).frame(width: 7, height: 7)
                            Text(statusLabel).lineLimit(1).minimumScaleFactor(0.78)
                            Image(systemName: "chevron.down").font(.caption2.bold())
                        }.frame(minHeight: 30).contentShape(Rectangle())
                    }
                    Spacer(minLength: 2)
                    if model.section != .saved {
                        Menu {
                            ForEach(regions, id: \.0) { code, name in
                                Button {
                                    model.filters.area = code
                                } label: {
                                    if code == model.filters.area { Label(name, systemImage: "checkmark") }
                                    else { Text(name) }
                                }
                            }
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: "mappin.and.ellipse")
                                Text(areaName(model.filters.area)).lineLimit(1)
                                Image(systemName: "chevron.down").font(.caption2.bold())
                            }.foregroundStyle(.white)
                        }
                        .menuStyle(.borderlessButton).fixedSize()
                    }
                }
            }.font(.footnote.weight(.semibold)).frame(minHeight: 30)
        }
        .foregroundStyle(.white).buttonStyle(.plain)
        .padding(.horizontal, 18).padding(.top, 13).padding(.bottom, 10)
        .background {
            ZStack {
                Color.ccNight.ignoresSafeArea(edges: .top)
                Skyline(sunX: 0.53).opacity(0.55).mask(LinearGradient(colors: [.clear, .white], startPoint: .leading, endPoint: .trailing))
            }
        }
    }

    private var hasWarning: Bool { model.networkFailed || !(model.snapshot?.failures.isEmpty ?? true) }
    private var statusLabel: String {
        if model.loading { return "Checking rides…" }
        if model.networkFailed { return model.snapshot == nil ? "Schedule unavailable" : "Saved schedule · offline" }
        if let status = model.snapshot {
            if !status.failures.isEmpty { return "\(status.failures.count) source\(status.failures.count == 1 ? "" : "s") offline" }
            return "Updated " + MountainClock.text(status.generatedAt, "h:mm a") + " MT"
        }
        return "Ride updates"
    }

    private var searchField: some View {
        HStack {
            Image(systemName: "magnifyingglass").foregroundStyle(Color.ccMuted)
            TextField("Ride, club or meetup", text: $model.filters.query).textFieldStyle(.plain)
            if !model.filters.query.isEmpty {
                Button { model.filters.query = "" } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).accessibilityLabel("Clear search")
            }
        }.padding(12).background(Color.ccPanel, in: RoundedRectangle(cornerRadius: 14))
            .padding(.horizontal, 15).padding(.top, 10)
    }

    private var dateStrip: some View {
        let counts = Dictionary(grouping: model.results, by: { MountainClock.day($0.startsAt) })
        return HStack(spacing: 4) {
            ForEach(model.days, id: \.self) { day in
                let selected = day == model.currentDay
                let count = counts[day]?.count ?? 0
                Button { model.selectDay(day) } label: {
                    VStack(spacing: 4) {
                        Text(MountainClock.text(day, "EEE").uppercased())
                            .font(.system(size: 10, weight: .bold, design: .rounded))
                        Text(MountainClock.text(day, "d")).font(.system(size: 20, weight: .bold, design: .rounded))
                        Text("\(count)").font(.system(size: 11, weight: .bold, design: .rounded))
                            .foregroundStyle(selected ? Color.ccNight : Color.ccMuted)
                    }
                    .frame(maxWidth: .infinity).padding(.vertical, 9)
                    .foregroundStyle(selected ? Color.ccNight : Color.ccInk)
                    .background(selected ? Color.ccLime : Color.clear, in: RoundedRectangle(cornerRadius: 14))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(MountainClock.text(day, "EEEE MMMM d") + ", \(count) rides")
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }.padding(.horizontal, 12).padding(.vertical, 9).background(Color.ccPanel)
    }

    private var activeTags: some View {
        HStack(spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack {
                    ForEach(model.filters.labels, id: \.self) { item in
                        Text(item).padding(.horizontal, 10).padding(.vertical, 6)
                            .background(Color.ccAccent.opacity(0.1), in: Capsule())
                    }
                }
            }
            Button("Clear") { model.filters = RideFilters() }.buttonStyle(.plain)
        }.font(.caption.bold()).foregroundStyle(Color.ccAccent).padding(.horizontal, 15).padding(.top, 10)
    }

    private func bottomNav(wide: Bool) -> some View {
        HStack(spacing: 0) {
            ForEach(RideSection.allCases, id: \.self) { item in
                if (item != .map || !wide) && (!model.sample || item == .rides) {
                    let selected = model.section == item || (wide && item == .rides && model.section == .map)
                    Button {
                        model.section = item
                        model.selectedID = nil
                    } label: {
                        Label(item.rawValue + (item == .saved && !model.saved.isEmpty ? " · \(model.saved.count)" : ""),
                              systemImage: item == .saved && selected ? "bookmark.fill" : item.icon)
                            .font(.subheadline.bold()).foregroundStyle(selected ? Color.ccAccent : Color.ccMuted)
                            .frame(maxWidth: .infinity, minHeight: 47).contentShape(Rectangle())
                    }.accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
            Button { showingStatus = true } label: {
                Image(systemName: "info.circle").font(.title3).foregroundStyle(Color.ccMuted)
                    .frame(width: 46, height: 48)
            }.accessibilityLabel("Ride updates and app information")
        }
        .buttonStyle(.plain).padding(.horizontal, 10).padding(.vertical, 3)
        .background(Color.ccPanel.ignoresSafeArea(edges: .bottom))
        .overlay(alignment: .top) { Divider() }
    }

    private var dayList: some View {
        let rows = model.dayRides
        let incomplete = rows.filter { !(model.filters.missing($0) ?? []).isEmpty }.count
        return Group {
            HStack(alignment: .firstTextBaseline) {
                Text(MountainClock.text(model.currentDay, "EEE, MMM d")).font(.title3.bold())
                Spacer()
                Text("\(rows.count) ride\(rows.count == 1 ? "" : "s") · MT").font(.footnote.weight(.medium))
                    .foregroundStyle(Color.ccMuted)
            }.padding(.horizontal, 3)
            if incomplete > 0 || (!model.filters.includeUnknown && model.filters.activeCount > 0) {
                HStack {
                    Text("\(rows.count - incomplete) confirmed · \(incomplete) incomplete")
                        .foregroundStyle(Color.ccMuted)
                    Spacer()
                    Button(model.filters.includeUnknown ? "Hide unknowns" : "Show unknowns") {
                        model.filters.includeUnknown.toggle()
                    }.buttonStyle(.plain).foregroundStyle(Color.ccAccent)
                }.font(.caption.bold())
            }
            ForEach(rows) { ride in listing(ride) }
            if rows.isEmpty {
                let empty = model.hasFilters ? "No matching rides" : (hasWarning ? "No listings available" : "No rides listed")
                VStack(spacing: 12) {
                    Text(empty).font(.headline)
                    if hasWarning {
                        Text("Some sources are unavailable. Check with your club before heading out.")
                            .foregroundStyle(Color.ccMuted).font(.subheadline)
                    }
                    if let other = model.results.first(where: { MountainClock.day($0.startsAt) > model.currentDay }) ?? model.results.first {
                        Button("Show " + MountainClock.text(other.startsAt, "EEEE, MMM d")) {
                            model.selectDay(MountainClock.day(other.startsAt))
                        }.buttonStyle(.borderedProminent)
                    }
                    if model.hasFilters { Button("Clear all filters") { model.filters = RideFilters() }.buttonStyle(.bordered) }
                }.multilineTextAlignment(.center).padding(.vertical, 32)
            }
        }
    }

    @ViewBuilder private var savedList: some View {
        Text("Saved rides").font(.title2.bold()).frame(maxWidth: .infinity, alignment: .leading)
        Text("All areas and days · Saved on this device").foregroundStyle(Color.ccMuted)
            .font(.subheadline).frame(maxWidth: .infinity, alignment: .leading)
        if model.saved.isEmpty {
            Label("Tap the bookmark on a ride to keep it here.", systemImage: "bookmark")
                .padding(24).multilineTextAlignment(.center).foregroundStyle(Color.ccMuted)
        }
        ForEach(model.visible) { ride in listing(ride) }
        ForEach(model.unavailable) { item in
            HStack {
                VStack(alignment: .leading, spacing: 5) {
                    Text(item.title).font(.headline)
                    Text("No current listing. Check with the club.").font(.footnote).foregroundStyle(Color.ccMuted)
                }
                Spacer()
                Button("Remove") { if !model.sample { model.saved.removeAll { $0.id == item.id } } }
                    .buttonStyle(.bordered)
            }.padding(16).background(Color.ccPanel, in: RoundedRectangle(cornerRadius: 18))
        }
    }

    private func listing(_ ride: Ride) -> some View {
        let saved = model.isSaved(ride)
        let unknown = model.section == .saved ? [] : (model.filters.missing(ride) ?? [])
        return HStack(alignment: .top, spacing: 0) {
            Button { model.selectedID = ride.id } label: {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(MountainClock.text(ride.startsAt, model.section == .saved ? "EEE h:mm a" : "h:mm a"))
                            .font(.subheadline.weight(.heavy)).foregroundStyle(Color.ccAccent)
                        Text(areaName(ride.region)).font(.caption.weight(.semibold)).foregroundStyle(Color.ccMuted)
                        if ride.unverified { Text("Unverified").font(.caption.bold()).foregroundStyle(.orange) }
                    }
                    Text(ride.title).font(.system(.headline, design: .rounded, weight: .bold))
                        .lineLimit(3).fixedSize(horizontal: false, vertical: true)
                    Text(ride.clubName).font(.subheadline).foregroundStyle(Color.ccMuted).lineLimit(2)
                    HStack(spacing: 9) {
                        if let miles = ride.distance {
                            Label("\(miles.formatted(.number.precision(.fractionLength(0...1)))) mi", systemImage: "point.topleft.down.to.point.bottomright.curvepath")
                        }
                        if !ride.hasRoute && !model.sample {
                            Label("Meetup pin", systemImage: "mappin.and.ellipse")
                        } else if model.sample && ride.distance == nil && ride.pace == nil {
                            Text("Distance unknown")
                        }
                        if let climb = ride.climb {
                            Label("\(climb.formatted(.number.precision(.fractionLength(0)))) ft", systemImage: "mountain.2")
                        }
                        if let pace = ride.pace { Text("\(pace.formatted()) mph") }
                        if let sport = ride.rideType { Text(sport == "mtb" ? "MTB" : sport.capitalized) }
                    }.font(.caption.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.78)
                        .foregroundStyle(Color.ccMuted)
                    if !unknown.isEmpty {
                        Text("Missing " + unknown.joined(separator: ", ")).font(.caption.weight(.semibold))
                            .foregroundStyle(Color.ccAccent)
                    }
                    if !model.sample, let change = model.bookmark(ride)?.change(ride) {
                        Label(change, systemImage: "arrow.triangle.2.circlepath").font(.footnote.bold())
                            .foregroundStyle(Color.ccAccent)
                    }
                }.multilineTextAlignment(.leading).padding(.leading, 16).padding(.vertical, 15)
                    .frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
            }.buttonStyle(.plain)
            if model.sample {
                Image(systemName: "chevron.right").font(.footnote.bold()).foregroundStyle(Color.ccMuted).padding(16)
            } else {
                Button { model.toggle(ride) } label: {
                    Image(systemName: saved ? "bookmark.fill" : "bookmark")
                        .font(.body.weight(.medium)).foregroundStyle(saved ? Color.ccAccent : Color.ccMuted)
                        .frame(width: 44, height: 44).contentShape(Rectangle())
                }.buttonStyle(.plain).padding(.top, 3).padding(.trailing, 3)
                    .accessibilityLabel(saved ? "Unsave \(ride.title)" : "Save \(ride.title)")
            }
        }
        .background(Color.ccPanel, in: RoundedRectangle(cornerRadius: 18))
        .overlay(RoundedRectangle(cornerRadius: 18)
            .stroke(model.selectedID == ride.id ? Color.ccAccent : Color.ccLine, lineWidth: model.selectedID == ride.id ? 2 : 1)
            .allowsHitTesting(false))
    }

    private var firstLoad: some View {
        VStack(spacing: 16) {
            Skyline().frame(height: 148).clipShape(RoundedRectangle(cornerRadius: 22))
            if model.loading || !model.networkFailed {
                ProgressView().controlSize(.small)
                Text("Finding this week’s rides…").font(.headline)
            } else {
                Text("No current schedule").font(.title3.bold())
                Text("We couldn’t verify a schedule from the last 24 hours. Reconnect or browse a sample week.")
                    .font(.subheadline).foregroundStyle(Color.ccMuted)
                Button { Task { await model.refresh() } } label: {
                    Label("Try again", systemImage: "arrow.clockwise")
                }.buttonStyle(.borderedProminent)
            }
            Button("Explore a sample week") { model.showPreview() }.buttonStyle(.bordered)
        }.multilineTextAlignment(.center).padding(.vertical, 16)
    }
}

// Group shared meetup points so multiple routes at one trailhead remain selectable.
private struct StartMap: View {
    let rides: [Ride]
    let select: (Ride) -> Void
    private struct Start: Identifiable {
        var id: String
        var point: CLLocationCoordinate2D
        var rides: [Ride]
    }
    private var starts: [Start] {
        let grouped = Dictionary(grouping: rides) { ride in
            "\(ride.latitude),\(ride.longitude)"
        }
        return grouped.compactMap { key, rows in
            guard let first = rows.first else { return nil }
            return Start(id: key, point: .init(latitude: first.latitude, longitude: first.longitude), rides: rows)
        }.sorted { $0.id < $1.id }
    }

    var body: some View {
        let groups = starts
        Map {
            ForEach(groups) { start in
                Annotation("", coordinate: start.point) {
                    if start.rides.count == 1, let ride = start.rides.first {
                        Button { select(ride) } label: {
                            pin(MountainClock.text(ride.startsAt, "h:mm a"))
                        }.buttonStyle(.plain).accessibilityLabel(ride.title)
                    } else {
                        Menu {
                            ForEach(start.rides) { ride in
                                Button(MountainClock.text(ride.startsAt, "h:mm a") + " · " + ride.title) { select(ride) }
                            }
                        } label: { pin("\(start.rides.count) rides") }
                        .menuStyle(.borderlessButton).fixedSize()
                    }
                }
            }
        }
        .mapStyle(.standard(elevation: .flat, pointsOfInterest: .excludingAll))
        .mapControls { MapCompass(); MapScaleView() }
        .safeAreaInset(edge: .bottom) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(alignment: .top, spacing: 10) {
                    ForEach(rides) { ride in
                        Button { select(ride) } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                Text(MountainClock.text(ride.startsAt, "EEE h:mm a") + " MT · " + areaName(ride.region))
                                    .font(.caption.bold()).foregroundStyle(Color.ccAccent)
                                Text(ride.title).font(.headline).lineLimit(2)
                                Text(ride.clubName).font(.caption).lineLimit(1).foregroundStyle(Color.ccMuted)
                            }.multilineTextAlignment(.leading).frame(width: 214, alignment: .leading).frame(minHeight: 72, alignment: .topLeading)
                                .padding(15).background(Color.ccPanel, in: RoundedRectangle(cornerRadius: 18))
                        }.buttonStyle(.plain).shadow(color: .black.opacity(0.12), radius: 8, y: 2)
                    }
                }.padding(14)
            }
        }
    }

    private func pin(_ text: String) -> some View {
        Label(text, systemImage: "bicycle").font(.caption.bold()).foregroundStyle(Color.ccLime)
            .padding(.horizontal, 12).padding(.vertical, 9).background(Color.ccNight, in: Capsule())
            .overlay(Capsule().stroke(.white, lineWidth: 2))
    }
}

private struct StatusSheet: View {
    @ObservedObject var model: PlannerModel
    @Environment(\.dismiss) private var dismiss
    @ScreenState private var showLicense = false
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("Ride updates").font(.title2.bold())
                Spacer()
                Button("Done") { dismiss() }.buttonStyle(.bordered)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if model.sample {
                        Text("Sample week · December 15–21, 2026").font(.headline)
                        Text("This archived schedule has no exact locations, routes or organizer links. Open the current schedule to use maps and save rides.")
                    } else {
                        if let info = model.snapshot {
                            Text("Published " + MountainClock.text(info.generatedAt, "MMM d, h:mm a") + " MT")
                                .font(.headline)
                            if info.isLegacy {
                                Text("The current publisher provides a combined schedule. Individual club verification and GPX downloads require the new feed.")
                            }
                            if !info.failures.isEmpty {
                                Text("Unable to verify").font(.headline)
                                Text(info.failures.joined(separator: "\n"))
                            }
                        }
                        if model.networkFailed {
                            Text("The last refresh failed. A cached schedule stays available for up to 24 hours.")
                        }
                        Button {
                            Task { await model.refresh() }
                        } label: { Label(model.loading ? "Refreshing…" : "Refresh schedule", systemImage: "arrow.clockwise") }
                            .buttonStyle(.borderedProminent).disabled(model.loading)
                        Button("View the sample week") { model.showPreview(); dismiss() }.buttonStyle(.bordered)
                    }
                    Divider()
                    Text("Denver CC").font(.headline)
                    Text("All times are Mountain Time. Confirm plans with the organizer before leaving. Bookmarks stay on this device for seven days after the original start.")
                    DisclosureGroup("Credits and license", isExpanded: $showLicense) {
                        Text(license).font(.caption).padding(.vertical, 8).textSelection(.enabled)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
        }.padding(22).foregroundStyle(Color.ccInk).background(Color.ccPaper)
#if os(macOS)
        .frame(width: 440, height: 520)
#endif
    }
    private var license: String {
        guard let path = Bundle.main.url(forResource: "LICENSE", withExtension: nil) else { return "Denver Group Rides · MIT" }
        return (try? String(contentsOf: path, encoding: .utf8)) ?? "Denver Group Rides · MIT"
    }
}

private struct Skyline: View {
    var sunX: CGFloat = 0.72
    var body: some View {
        Canvas { context, size in
            let w = size.width, h = size.height
            context.fill(Path(CGRect(origin: .zero, size: size)), with: .linearGradient(
                Gradient(colors: [.ccNight, Color(red: 0.08, green: 0.42, blue: 0.36)]),
                startPoint: .zero, endPoint: CGPoint(x: w, y: h)))
            let sun = CGRect(x: w * sunX - h * 0.17, y: h * 0.19, width: h * 0.34, height: h * 0.34)
            context.fill(Path(ellipseIn: sun), with: .color(.ccLime))
            func ridge(_ points: [(CGFloat, CGFloat)], _ color: Color) {
                var path = Path()
                path.move(to: CGPoint(x: 0, y: h))
                for (x,y) in points { path.addLine(to: CGPoint(x: x * w, y: y * h)) }
                path.addLine(to: CGPoint(x: w, y: h))
                path.closeSubpath()
                context.fill(path, with: .color(color))
            }
            ridge([(0,0.8),(0.2,0.44),(0.27,0.54),(0.42,0.27),(0.58,0.53),(0.66,0.46),
                   (0.79,0.63),(0.92,0.34),(1,0.41)], Color(red: 0.24, green: 0.57, blue: 0.49))
            ridge([(0,0.54),(0.16,0.77),(0.29,0.64),(0.46,0.81),(0.73,0.51),(0.86,0.71),
                   (1,0.42)], Color(red: 0.06, green: 0.33, blue: 0.29))
            ridge([(0,0.86),(0.29,0.76),(0.50,0.95),(0.62,0.86),(0.89,0.77),(1,0.68)], .ccNight)
        }.accessibilityHidden(true)
    }
}

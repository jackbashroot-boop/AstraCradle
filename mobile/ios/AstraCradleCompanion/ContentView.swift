import SwiftUI
import UniformTypeIdentifiers

struct ContentView: View {
    @EnvironmentObject var client: AstraBeamClient
    @Environment(\.openURL) private var openURL
    @Environment(\.horizontalSizeClass) private var sizeClass
    @State private var pin: String = ""
    @State private var textInput: String = ""
    @State private var aiPrompt: String = ""
    @State private var lastDrag: CGSize = .zero

    var body: some View {
        TabView {
            // 1. Control Deck
            NavigationStack {
                ScrollView {
                    VStack(spacing: 16) {
                        if client.token.isEmpty {
                            pairCard
                        } else {
                            telemetryCard
                            if sizeClass == .regular {
                                HStack(alignment: .top, spacing: 14) {
                                    actionsCard
                                    profileCard
                                }
                            } else {
                                actionsCard
                                profileCard
                            }
                        }
                        if !client.lastMessage.isEmpty {
                            statusBanner(client.lastMessage)
                        }
                    }
                    .padding()
                }
                .navigationTitle("AstraCradle")
                .toolbar {
                    if !client.token.isEmpty {
                        ToolbarItem(placement: .topBarTrailing) {
                            Button("Disconnect") {
                                Task { await client.disconnect() }
                            }
                            .foregroundStyle(.red)
                        }
                    }
                }
                .task {
                    await client.refreshSummary()
                }
            }
            .tabItem {
                Label("Control Deck", systemImage: "gauge.with.dots.needle.67percent")
            }

            // 2. Sunshine & Moonlight Optimizer
            NavigationStack {
                ScrollView {
                    VStack(spacing: 16) {
                        if client.token.isEmpty {
                            pairCard
                        } else {
                            sunshineMoonlightCard
                        }
                        if !client.lastMessage.isEmpty {
                            statusBanner(client.lastMessage)
                        }
                    }
                    .padding()
                }
                .navigationTitle("Sunshine & Moonlight")
            }
            .tabItem {
                Label("Moonlight", systemImage: "tv.and.mediabox")
            }

            // 3. Screen & Touch / Apple Pencil Pad
            NavigationStack {
                ScrollView {
                    VStack(spacing: 12) {
                        GeometryReader { geo in
                            ZStack {
                                if let img = client.currentFrame {
                                    Image(uiImage: img)
                                        .resizable()
                                        .scaledToFit()
                                        .clipShape(RoundedRectangle(cornerRadius: 14))
                                        .gesture(
                                            DragGesture(minimumDistance: 0)
                                                .onEnded { val in
                                                    let w = max(1.0, geo.size.width)
                                                    let h = max(1.0, geo.size.height)
                                                    let nx = max(0, min(1, val.location.x / w))
                                                    let ny = max(0, min(1, val.location.y / h))
                                                    client.cursorX = nx
                                                    client.cursorY = ny
                                                    Task {
                                                        await client.sendInput([
                                                            "kind": "click",
                                                            "button": "left",
                                                            "x": nx,
                                                            "y": ny,
                                                        ])
                                                    }
                                                }
                                        )
                                } else {
                                    RoundedRectangle(cornerRadius: 14)
                                        .fill(Color.white.opacity(0.06))
                                        .overlay(Text("Tap Start Live View to stream PC").foregroundStyle(.secondary))
                                }
                            }
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                        }
                        .frame(minHeight: 220, maxHeight: 420)

                        HStack {
                            Button(client.isStreaming ? "Pause View" : "Start Live View") {
                                if client.isStreaming { client.stopScreenLoop() }
                                else { client.startScreenLoop() }
                            }
                            .buttonStyle(.borderedProminent)
                            Button("Open Moonlight") {
                                if let u = URL(string: "moonlight://") { openURL(u) }
                            }
                            .buttonStyle(.bordered)
                        }

                        // Dedicated Touch / Apple Pencil Trackpad
                        RoundedRectangle(cornerRadius: 14)
                            .fill(Color.white.opacity(0.05))
                            .overlay(
                                RoundedRectangle(cornerRadius: 14)
                                    .stroke(Color.cyan.opacity(0.35), lineWidth: 1)
                            )
                            .overlay(
                                Text("Trackpad · Drag to move cursor · Tap to click")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            )
                            .frame(height: 120)
                            .gesture(
                                DragGesture(minimumDistance: 0)
                                    .onChanged { val in
                                        let dx = (val.translation.width - lastDrag.width) / 420.0
                                        let dy = (val.translation.height - lastDrag.height) / 280.0
                                        lastDrag = val.translation
                                        if abs(dx) > 0.001 || abs(dy) > 0.001 {
                                            Task { await client.moveCursor(dx: dx, dy: dy) }
                                        }
                                    }
                                    .onEnded { val in
                                        let dist = hypot(val.translation.width, val.translation.height)
                                        lastDrag = .zero
                                        if dist < 6 {
                                            Task { await client.clickCursor(button: "left") }
                                        }
                                    }
                            )

                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                ForEach(
                                    [
                                        ("L-Click", "click:left"),
                                        ("R-Click", "click:right"),
                                        ("ESC", "key:Escape"),
                                        ("TAB", "key:Tab"),
                                        ("ENTER", "key:Return"),
                                        ("SPACE", "key:Space"),
                                        ("DEL", "key:BackSpace"),
                                    ],
                                    id: \.0
                                ) { label, cmd in
                                    Button(label) {
                                        Task {
                                            if cmd.hasPrefix("click:") {
                                                await client.clickCursor(button: String(cmd.dropFirst(6)))
                                            } else {
                                                await client.sendInput(["kind": "key", "key": String(cmd.dropFirst(4))])
                                            }
                                        }
                                    }
                                    .buttonStyle(.bordered)
                                }
                            }
                        }

                        HStack {
                            TextField("Type text or clipboard to PC...", text: $textInput)
                                .textFieldStyle(.roundedBorder)
                            Button("Send") {
                                let txt = textInput
                                textInput = ""
                                Task { await client.sendInput(["kind": "text", "text": txt]) }
                            }
                            .buttonStyle(.borderedProminent)
                            Button("Clip") {
                                Task {
                                    if textInput.isEmpty {
                                        textInput = await client.pullClipboard()
                                    } else {
                                        await client.pushClipboard(textInput)
                                    }
                                }
                            }
                            .buttonStyle(.bordered)
                        }
                    }
                    .padding()
                }
                .navigationTitle("Screen & Input")
                .onDisappear { client.stopScreenLoop() }
            }
            .tabItem {
                Label("Screen", systemImage: "display")
            }

            // 4. Improve & Download Astra
            NavigationStack {
                ScrollView {
                    VStack(spacing: 16) {
                        if client.token.isEmpty {
                            pairCard
                        } else {
                            improveAstraCard
                            stephenAICard
                        }
                        if !client.lastMessage.isEmpty {
                            statusBanner(client.lastMessage)
                        }
                    }
                    .padding()
                }
                .navigationTitle("Improve & Get Astra")
            }
            .tabItem {
                Label("Improve Astra", systemImage: "sparkles")
            }
        }
        .fileExporter(
            isPresented: $client.showExporter,
            document: client.pendingExportZip,
            contentType: .zip,
            defaultFilename: client.pendingExportName
        ) { result in
            if case .failure(let err) = result {
                client.lastMessage = "Export cancelled/failed: \(err.localizedDescription)"
            }
        }
    }

    private func statusBanner(_ text: String) -> some View {
        Text(text)
            .font(.footnote)
            .foregroundStyle(.mint)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 4)
    }

    private var pairCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Connect iPad / iPhone to PC").font(.headline)
            TextField("PC Tailscale IP or MagicDNS (e.g. 100.77.94.72)", text: $client.host)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .textFieldStyle(.roundedBorder)
            if !client.savedHosts.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack {
                        ForEach(client.savedHosts, id: \.self) { saved in
                            Button(saved) { client.host = saved }
                                .buttonStyle(.bordered)
                                .font(.caption)
                        }
                    }
                }
            }
            TextField("AstraBeam Port (default 47992)", text: $client.port)
                .keyboardType(.numberPad)
                .textFieldStyle(.roundedBorder)
            SecureField("6-digit AstraBeam PIN", text: $pin)
                .keyboardType(.numberPad)
                .textFieldStyle(.roundedBorder)
            Button("Connect Over Tailscale TLS") {
                Task { await client.pair(pin: pin) }
            }
            .buttonStyle(.borderedProminent)
            .frame(maxWidth: .infinity)
        }
        .padding()
        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
    }

    private var telemetryCard: some View {
        let s = client.summary
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                VStack(alignment: .leading) {
                    Text(s?.hostname ?? "Desktop PC").font(.title3.bold())
                    Text("\(s?.active_profile ?? "Balanced") · v\(s?.build_version ?? "2.8.0")")
                        .font(.subheadline)
                        .foregroundStyle(.cyan)
                }
                Spacer()
                Text("\(s?.health_score ?? 0)")
                    .font(.title.bold())
                    .padding(14)
                    .background(Circle().stroke(.mint, lineWidth: 4))
            }
            HStack {
                statBox("CPU", "\(Int(s?.cpu_percent ?? 0))%")
                statBox("RAM", "\(Int(s?.mem_percent ?? 0))%")
                statBox("GPU", s?.gpu_temp_c != nil ? "\(Int(s!.gpu_temp_c!))°C" : "OK")
                statBox("Sunshine", (s?.sunshine_running ?? false) ? "ON" : "OFF")
            }
        }
        .padding()
        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
    }

    private func statBox(_ title: String, _ val: String) -> some View {
        VStack {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(val).font(.headline)
        }
        .frame(maxWidth: .infinity)
        .padding(8)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 10))
    }

    private var actionsCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("1-Tap Controls").font(.headline)
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                Button("Fix Safe") { Task { await client.runAction("fix_safe") } }.buttonStyle(.borderedProminent)
                Button("Deep Scan") { Task { await client.runAction("deep_scan") } }.buttonStyle(.bordered)
                Button("Optimize Wi-Fi") { Task { await client.runAction("optimize_wifi") } }.buttonStyle(.bordered)
                Button("Self-Defense") { Task { await client.runAction("self_defense_sweep") } }.buttonStyle(.bordered)
                Button("Self-Heal") { Task { await client.runAction("self_heal_check") } }.buttonStyle(.bordered)
                Button("Toggle Shield") { Task { await client.runAction("toggle_shield") } }.buttonStyle(.bordered)
            }
        }
        .padding()
        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
    }

    private var profileCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Situation Profiles").font(.headline)
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                ForEach(["Balanced Daily", "Gaming / Low-Latency", "Battery Endurance", "Quiet Focus"], id: \.self) { prof in
                    Button(prof) {
                        Task { await client.runAction("switch_profile", value: prof) }
                    }
                    .buttonStyle(.bordered)
                }
            }
        }
        .padding()
        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
    }

    private var sunshineMoonlightCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Sunshine (PC) + Moonlight (iPad / iPhone)").font(.headline)
            Button("Open Moonlight App") {
                if let u = URL(string: "moonlight://") { openURL(u) }
            }
            .buttonStyle(.borderedProminent)
            .frame(maxWidth: .infinity)
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                Button("Optimize Sunshine for iPad") { Task { await client.runAction("optimize_sunshine_ipad") } }.buttonStyle(.bordered)
                Button("Restart Sunshine Host") { Task { await client.runAction("restart_sunshine") } }.buttonStyle(.bordered)
                Button("Audit Stream Paths") { Task { await client.runAction("audit_stream_paths") } }.buttonStyle(.bordered)
                Button("Tailscale MTU 1024") { Task { await client.runAction("optimize_stream_tailscale") } }.buttonStyle(.bordered)
                Button("LAN 4K120 Profile") { Task { await client.runAction("optimize_stream_lan") } }.buttonStyle(.bordered)
                Button("Pause Shield 5m") { Task { await client.runAction("pause_shield_5m") } }.buttonStyle(.bordered)
            }
        }
        .padding()
        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
    }

    private var improveAstraCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Download & Update Astra").font(.headline)
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                Button("Download Astra (.zip)") {
                    Task { await client.downloadBundle(kind: "astracradle-source.zip", suggestedName: "AstraCradle-source.zip") }
                }
                .buttonStyle(.borderedProminent)
                Button("Download iOS Xcode App (.zip)") {
                    Task { await client.downloadBundle(kind: "astracradle-ipad-swift.zip", suggestedName: "AstraCradle-iPad-SwiftUI.zip") }
                }
                .buttonStyle(.bordered)
                Button("Update PC from GitHub") {
                    Task { await client.runAction("update_astra_github") }
                }
                .buttonStyle(.bordered)
                Button("Scan & Reload Settings") {
                    Task { await client.runAction("scan_reload_settings") }
                }
                .buttonStyle(.bordered)
            }
        }
        .padding()
        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
    }

    private var stephenAICard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Ask Stephen AI to Improve Astra").font(.headline)
            HStack {
                TextField("Ask Stephen AI on your PC...", text: $aiPrompt)
                    .textFieldStyle(.roundedBorder)
                Button("Ask") {
                    let q = aiPrompt
                    aiPrompt = ""
                    Task { await client.askStephen(q) }
                }
                .buttonStyle(.borderedProminent)
            }
            Text(client.aiReply)
                .font(.footnote)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
                .background(Color.black.opacity(0.25), in: RoundedRectangle(cornerRadius: 12))
        }
        .padding()
        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
    }
}

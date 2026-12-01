# AstraCradle iPadOS & iPhone Companion App

## Option 1 — Instant Install on Your iPad (Zero Xcode / No Mac Needed)
1. Open **AstraCradle -> Remote Stream & Devices** on your PC and click **Start Secure Host** (port `47992`).
2. On your **iPad** (over Tailscale or same Wi-Fi), open **Safari** to:
   `https://<your-PC-Tailscale-or-LAN-IP>:47992/ipad`
   *(For iPhone portrait layout, use `/iphone`.)*
3. Tap **Show Details -> visit this website** to trust AstraBeam's local TLS certificate, then enter your 6-digit PIN.
4. Tap **Share -> Add to Home Screen** — installs **Astra iPad** directly onto your iPad Home Screen with:
   - **Control Deck**: PC Health Score, CPU/RAM/GPU/Wi-Fi, 1-Tap Fixes, Active Self-Defense Sweep, Self-Heal, and Profiles.
   - **Sunshine & Moonlight Studio**: Launch `moonlight://`, optimize Sunshine for iPad/main monitor, restart Sunshine, audit stream paths, or apply **Tailscale MTU 1024** / **LAN 4K120**.
   - **Screen & Pad**: Live PC viewer + iPad touch/Apple Pencil trackpad & keyboard.
   - **Improve & Get Astra**: Ask **Stephen AI** on your PC, trigger **GitHub Updates + Pre-Load Verified Settings Reload**, or **Download AstraCradle Bundle (.zip)** / **Native iPad SwiftUI App (.zip)** straight into your iPad Files app.

## Option 2 — Native Universal iPadOS + iOS SwiftUI Build (Xcode)
1. With Xcode 15+ (or XcodeGen `xcodegen generate` using `project.yml`), open/create an **App** named `AstraCradleCompanion` (SwiftUI, Deployment Target iOS/iPadOS 17.0+, Device Family iPad & iPhone).
2. Include `AstraCradleCompanionApp.swift`, `ContentView.swift`, `AstraBeamClient.swift`, and `Info.plist`.
3. Build & run directly onto your **iPad** (or **iPhone**).

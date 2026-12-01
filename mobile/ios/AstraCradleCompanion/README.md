# AstraCradle Native iOS & iPadOS App (No App Store Required)

This is a **full native SwiftUI app** for **iPad & iPhone** (iOS/iPadOS 17.0+, universal `TARGETED_DEVICE_FAMILY = "1,2"`), complete with an Xcode project (`AstraCradleCompanion.xcodeproj`), AppIcon (`Assets.xcassets`), and sideloadable `.ipa` builder (`../build_ios_ipa.sh`).

---

## Option 1 — Sideload the Native `.ipa` Without App Store (Works with Windows/Linux PC + Free Apple ID)
You **do not** need the App Store or a $99/yr Apple Developer account:
1. Build **`AstraCradleCompanion-unsigned.ipa`** using `mobile/ios/build_ios_ipa.sh` on any Mac (or via a free GitHub Actions `macos-latest` build).
2. Sideload `AstraCradleCompanion-unsigned.ipa` onto your iPad or iPhone using:
   - **[Sideloadly](https://sideloadly.io/)** (Windows / macOS — free, plug in iPad via USB or Wi-Fi and sign with your normal Apple ID), **or**
   - **[SideStore](https://sideload.io/)** / **[AltStore](https://altstore.io/)** (installs directly on your iPad and auto-refreshes over Wi-Fi/Tailscale).
3. Launch **AstraCradle** on your iPad, enter your PC's Tailscale/LAN IP + 6-digit AstraBeam PIN (`47992`), and you're connected over TLS.

---

## Option 2 — Build & Run Directly in Xcode (Free Personal Team)
1. Double-click **`AstraCradleCompanion.xcodeproj`** on a Mac with Xcode 15+.
2. Select your connected **iPad** or **iPhone** as the run destination, pick your free Apple ID under **Signing & Capabilities -> Team**, and press **Cmd + R**.
3. On your iPad/iPhone, trust your Apple ID certificate in **Settings -> General -> VPN & Device Management**.

---

## Option 3 — Instant Safari Home-Screen Web App (Zero Sideloading)
1. Start **AstraBeam Host** in AstraCradle on your PC (`Remote Stream & Devices`, port `47992`).
2. On your **iPad**, open Safari to `https://<your-PC-Tailscale-or-LAN-IP>:47992/ipad` (or `/iphone`).
3. Tap **Share -> Add to Home Screen**.

---

## Included Native Features
- **Control Deck**: PC Equilibrium Score, CPU/RAM/GPU temps, Sunshine status, saved recent hosts, 1-Tap Fixes, Self-Defense Sweep, Self-Heal Check, and Situation Profiles.
- **Sunshine & Moonlight**: 1-Tap `moonlight://` launcher, Optimize Sunshine for iPad, Restart Sunshine Host, Audit Stream Paths, Tailscale MTU `1024`, and LAN 4K120.
- **Screen & Pad**: Live PC screen stream, Apple Pencil / touch trackpad, clipboard push/pull, and `ESC`/`TAB`/`ENTER`/`SPACE`/`DEL`/click keys.
- **Improve & Get Astra**: Chat with **Stephen AI** on your PC, trigger **GitHub Updates + Pre-Load Verified Settings Reload**, or export **`AstraCradle-source.zip`** / **`AstraCradle-iPad-SwiftUI.zip`** straight to iPad Files.

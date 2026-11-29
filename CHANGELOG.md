# AstraCradle Changelog

All notable updates and fixes to **AstraCradle** (`v2.5.1+`) are documented here.

---

## [2.8.0] — Modular Architecture, UI/AI Parity Wiring, 4K Assets, Headless CI & Cross-OS Packaging

### Architecture & Modular Refactoring
- **Modularized `core/hermes_agent.py`** (~8,155 → ~6,100 lines): extracted `core/hermes_schemas.py` (`HERMES_TOOL_SCHEMAS`, `_select_tool_schemas`, `_infer_requested_capabilities`), `core/hermes_library_mixin.py` (`HermesLibraryMixin`), and `core/hermes_custom_tools.py` (`HermesCustomToolsMixin`).
- **Modularized `ui/app.py`** (~10,212 → ~8,020 lines): extracted `ui/pages/bloat_page.py`, `ui/pages/privacy_shield_page.py`, `ui/pages/hardware_tuning_page.py`, and `ui/pages/settings_page.py`, eliminating circular imports and unused legacy imports while preserving all public page-builder signatures and controller contracts.

### Item 2: Visual UI Wiring, Stephen AI Tools & 4K Artwork
- **UI & AI Feature Parity**: Wired `storage_deep` SQLite `VACUUM` + 64-bit dHash perceptual duplicate image review into `Bloat & Storage`; added orphan package cleanup & guarded systemd unit toggles into `Autoruns`; added client-scoped DNS/service blocks + DoH/DoT/DoQ upstream selector into `Privacy & AstraShield` and `astra_shield_client_policy` in Stephen AI; added multi-sensor blended fan curves, AIO pump header status, and GPU clock/undervolt/`amdgpu.ppfeaturemask` controls into `Hardware Tuning`; and exposed EasyEffects/RNNoise + OpenRGB profile bridges in `Peripherals` (`pdi_mod`/`parent` scope fixed).
- **4K Backdrop & Medallion Integration**: Applied the 4K `(1920, 1080)` command/vault canvas backdrop pipeline (`ui/app.py`) and crisp `astracradle_badge_64.png` sidebar/dialog emblem integration.

### Testing, Lint & CI Reliability
- **Headless vs. GUI Test Decoupling (`tests/conftest.py`)**: Auto-marks `$DISPLAY`/`Tk`-instantiating tests with `@pytest.mark.gui` and skips them gracefully when headless (`129 passed, 32 skipped`), while CI (`xvfb-run -a -s "-screen 0 1920x1080x24" pytest -v tests/`) continues running the full 161-test suite including GUI smoke checks.
- **Zero `F,E9,B` Ruff Warnings**: Resolved 59 static analysis issues across `astracradle/` and `tests/`, including a subtle URL-prefix `.lstrip()` bug in `core/adblock_shield.py` (`removeprefix`), undefined `pdi`/`scroll` scope in `ui/pages/peripherals_page.py`, `B008`/`B023` lambda default captures, `B905` `zip(..., strict=True)`, and unused imports/variables.
- **CI & Fish Installer Review**: Updated `.github/workflows/ci.yml` to enforce `ruff check astracradle tests --select F,E9,B`, `compileall`, `shell=True` AST audit, `--self-check`, and cross-OS smoke checks; restored `+x` executable permissions on `install_astracradle.fish`.

### Unified `v2.8.0` Versioning & Cross-OS Packaging
- **Unified Version `2.8.0`**: Synced `pyproject.toml`, `astracradle/__init__.py`, `_build_info.json`, `hermes_agent.py`, `hermes_library_mixin.py`, `README.md`, `INSTALL_GUIDE.md`, `START_HERE.txt`, installers, and test assertions to `2.8.0` via `scripts/release.py`.
- **Linux, Windows & macOS Packaging Overhaul**: Rewrote `packaging/astracradle.spec` (bundling `data/`, `locales/`, `crash_reports/`, `CHANGELOG.md`, `collect_submodules("astracradle")`, `pystray._appindicator`, and macOS `.icns` bundle support), fixed icon paths in `packaging/release_pipeline.py` (`astracradle.ico` / `astracradle_emblem_256.png`), regenerated `packaging/installers/*` (`AstraCradle.iss`, `build_linux_appimage.sh`, `build_macos_dmg.sh`), `packaging/linux/PKGBUILD`, `packaging/winget/astracradle.yaml`, and `packaging/homebrew/astracradle.rb`, and added `[tool.pytest.ini_options]` + `[project.optional-dependencies].build` to `pyproject.toml`.

---

## [2.5.1] — Latest Updates

### Full Clean Restart & Changelog Link on Updates
- **Full Process & Taskbar/Tray Shutdown on Restart**: `restart_application()` closes the desktop widget, hides and stops the system tray/taskbar icon (`TrayController.stop()`), releases the single-instance lock, waits until the old PID has completely exited, and only then launches the fresh AstraCradle instance **after** the update has 100% finished.
- **Repo Changelog Link**: GitHub update prompts point directly to `CHANGELOG.md` in the repository so you can inspect changes on demand instead of reading commit dumps in popups.

### Bluetooth Device & Battery Tracker (< 20% Important Alerts)
- Tracks Bluetooth devices (`bluetoothctl`, `upower`, `/sys/class/power_supply`, macOS `system_profiler`) and persists battery history in `bluetooth_battery_tracker.json`.
- Polls automatically every 60s and triggers an **important alert toast + desktop tray notification** whenever any Bluetooth device battery drops below **20%** (with recharge hysteresis at 25%).
- Displays live and tracked Bluetooth device battery badges in **Clean & Protect → Smart TV, Bluetooth & Network Devices** and `python3 -m astracradle --scan-tv`.

- Part 1 Parity, 4K Asset Suite, 3s Idle Tooltips, Repo Crash Service & Dynamic AI Failover (`v2.7.2`):
  - **Part 1 Integrated Capabilities (Zero Redundant Bloat)**: Added `ionice` per-process I/O priority, instance-count capper, and auto-restart watchdog (`core/probalance.py`); browser SQLite `VACUUM` + Pillow 64-bit dHash perceptual image similarity (`core/storage_deep.py`); multi-sensor blended fan curve evaluator, AIO pump/header probing, and GPU clock/undervolt/`amdgpu.ppfeaturemask` policy helper (`core/advanced_controls.py`); orphan package scanner & guarded systemd unit toggling (`core/autoruns_audit.py`); AST-safe inline math evaluator & secret-filtered clipboard history in `CommandPaletteModal` (`ui/controllers.py`); per-client scheduled service blocks & DoT/DoQ upstream config (`core/adblock_shield.py`); EasyEffects/RNNoise & OpenRGB ARGB profile bridge (`core/peripheral_drivers.py`); and authenticated `/api/cockpit` + `/cockpit` browser telemetry on `AstraBeamServer` (`core/astrabeam.py`).
  - **4K Artwork & 4x-Supersampled Animated Medallions**: Upgraded `bg_command.png` and `bg_vault.png` to `3840x2160` (4K), regenerated crisp transparent circular-medallion `astracradle_emblem*.png` (`32..256`), `astracradle_badge_*.png`, multi-size `.ico`, `.icns`, and 48-frame @ 30ms looping GIFs (`astracradle_animated.gif`, `astracradle_badge_animated.gif`, `astracradle_hover.gif`) synced across both `assets/` and `astracradle/assets/`.
  - **3-Second Idle Hover Tooltips**: Updated `HoverTooltip` & `attach_tooltip` (`ui/widgets.py`) to wait `3000 ms` with zero cursor motion, click, key press, or scroll before appearing, and wired tooltips onto new controls.
  - **Repo Crash-Log Dropbox & Opt-In Consent Flow**: Added `astracradle/crash_reports/` dropbox (`README.md`), `consent_crash_reporting` config gate, `CrashAnalyzer.submit_redacted_crash_report()` + `scan_repo_crash_reports()`, explicit consent UI in `CrashRecoveryDialog` & `Safeguards` page (`Send Crash Log (Consent)`), and `python3 -m astracradle --scan-crash-reports`.
  - **Dynamic Wi-Fi & Stephen AI Failover Setup**: Added `NetworkFailoverEngine.configure_dynamic_failover()`, 1-click **"Auto-Configure Dynamic Failover"** UI button (`ui/pages/network_failover.py`), and Stephen AI `astra_network_failover` tool + routing (`core/hermes_agent.py`, `core/hermes_tools_net.py`).
- Consolidation, Pruning & Modular Streamlining (`v2.7.1` / Part 2):
  - Added `astracradle/core/safe_fix_pipeline.py` (`SafeFixPipeline`): unified 1-click safe maintenance pipeline (caches, DNS flush, standby RAM trim, rollback vault) shared by `ui/app.py` (`on_fix_everything_safe`) and `hermes_tools_sys.py` (`astra_fix_safe`).
  - Extracted `astracradle/core/hermes_tools_sys.py` (`handle_system_tool`) and `astracradle/core/hermes_tools_net.py` (`handle_network_tool`) out of `core/hermes_agent.py` (removing ~690 lines of duplicated inline tool branches and fixing `recommend_channels`/`optimize_connection` parameter wiring in `hermes_tools_net.py`).
  - Consolidated GPU telemetry probing: extended `GpuTelemetry` in `core/telemetry_history.py` (`fan_percent`, `power_draw_w`, `gpu_clock_mhz`, `mem_clock_mhz`, `to_live_dict()`) so `TelemetryCollector.collect_detailed_sensors()` in `core/telemetry.py` delegates directly to `GpuTelemetryCollector.collect()` with a single shared 4s cache.
  - Extracted 5 large inline UI page builders from `ui/app.py` (~1,226 lines removed from `ui/app.py`) into `ui/pages/probalance_page.py`, `ui/pages/autoruns_page.py`, `ui/pages/safeguards_page.py`, `ui/pages/wifi_page.py`, and `ui/pages/scanner_page.py`, and added collapsible sidebar group headers (`CORE & AI`, `DEVICES & NETWORK`, `POWER STUDIOS`) + single-layer `solar_on` backdrop gating while preserving all Simple/Advanced mode and `nav_buttons` contracts.
  - Added `tests/test_part2_consolidation_and_pages.py` and verified `ruff`, `compileall`, `pytest`, and `--self-check`.
- Architectural, AI, Storage & UI Polish Upgrade (`v2.7`):
  - Added `astracradle/core/chassis_profiles.py` (`ChassisProfileEngine`): context-aware Desktop vs Laptop detection (DMI `chassis_type`, `sysctl hw.model`, `power_supply`, docked multi-display, gaming peripherals) that safely auto-tunes laptops on battery without ever throttling Desktops under battery-saver rules, integrated into `PeripheralHotplugWatcher` and `Peripherals` UI.
  - Added `astracradle/core/adaptive_storage.py` (`AdaptiveMeshStorageEngine`): zero-risk, non-destructive unified virtual mesh (`~/.astracradle/mesh_pool/` + SQLite `mesh_storage.db`) integrating NVMe/SSD/HDD/removable drives with OS-mount protection, per-drive safety floors, atomic SHA-256 verified placement, multi-drive mirroring, and self-healing `verify_mesh_integrity()`.
  - Added `astracradle/core/support_bundle.py` (`SupportBundleExporter`): one-click redacted Support & Diagnostics `.zip` export stripping API keys, Bearer tokens, MACs, emails, Wi-Fi SSIDs, usernames, and hostnames.
  - Modularized `hermes_agent.py` by extracting `hermes_providers.py` & `hermes_knowledge.py`, added `astra_adaptive_storage` tool support, enforced whole-word (`\b...\b`) keyword matching across `_select_tool_schemas()` & `match_sop_templates()` to eliminate substring routing leaks (`port` in `report`, `fan` in `fancy`, `aim` in `claim`, `lan` in `plan`), and fixed `B023` loop-capture bugs in `hermes_agent.py` and `remote_beam.py`.
  - Added Firmware & Gamepad/HID Center (`fwupdmgr`, live `/dev/input/js*` & `event*` probes, Bluetooth `detect_codec_label()` badges with `mSBC` before `SBC` fix) in `peripheral_drivers.py` and `peripherals_page.py`.
  - Upgraded Stephen AI chat UX (`hermes_page.py`): clickable `Tools Run` inspection pills, per-bubble `Copy` & `Copy Cmd` chips, `✦ New Topic` context-reset button, labeled `🎤 Voice` button, and dynamic `⏹ Stop` button state.
  - Upgraded UI smoothness & navigation (`widgets.py`, `controllers.py`, `app.py`): monotonic delta-time pacing, offscreen/minimized `<Unmap>`/`<Map>` animation pause, `DysonSunburstWidget` teardown cleanup, dynamic live-device & session entries in `Ctrl+K` Command Palette, `SessionTimelineTracker` before/after drawer, and `📦 Support .zip` topbar button.
  - Added `tests/test_v2_7_upgrades_mesh_chassis_and_polish.py` and verified `ruff`, `compileall`, `pytest`, and `--self-check`.
- Architectural & Reliability Upgrade (`v2.6`):
  - Enforced strict selected-tool scope gating in `HermesAgentManager.chat()` so off-scope hallucinated tool calls (e.g., `astra_av_and_peripherals(connect_bt)` during a Wi-Fi channel check, `image-82.png`) are rejected cleanly without polluting `Tools Run` or asking for unrelated MAC addresses; `auto_wifi_opt` now passes `apply=True` when permitted.
  - Added `astracradle/core/runtime_utils.py`: bounded deduplicated `TaskRunner`, normalized `LC_ALL=C` + timeout-guarded `run_command()`, strict `validate_pkg_or_mod_name()` identifier allowlist for privileged driver installs, and rate-limited `log_suppressed()` forensic diagnostics.
  - Added `astracradle/core/peripheral_watcher.py`: event-driven `PeripheralHotplugWatcher` (`udevadm monitor` on Linux + cross-platform fallback) that automatically re-syncs saved PipeWire/Bluetooth profiles on plug-and-play and alerts on `<20%` Bluetooth battery.
  - Modularized `hermes_agent.py` by extracting `hermes_catalog.py` and `hermes_tools_av.py`, added uniform `dry_run=True` previews on mutating tools (`install_drivers`, `fix_usb_autosuspend`, `astra_system_updates`), and persisted `hermes_preferred_shell` (`bash` / `fish`).
  - Added `astracradle/ui/controllers.py`: `LazyPageRegistry` (lazy secondary page builds), `RecentChangesTracker` + topbar **1-Click Undo** button, and searchable `Ctrl+K` **`CommandPaletteModal`**.
  - Updated `pyproject.toml`, added `requirements.lock`, upgraded `.github/workflows/ci.yml` with `ruff` lint + multi-OS (`windows-latest`, `macos-latest`) smoke tests, and added `tests/test_v2_6_architecture_watcher_palette_and_routing.py`.
- Added native Bluetooth & Peripheral Driver Integrator (`astracradle/core/peripheral_drivers.py`): detects Bluetooth adapters (`btusb`/Intel/Realtek/Broadcom/`rfkill`), paired/nearby Bluetooth devices & USB/HID peripherals, matches the best distro drivers & kernel modules (`xpadneo-dkms`, `hid_playstation`, `hid_nintendo`, `pipewire-pulse`/`wireplumber`/`libldac`, `solaar`/`libratbag`), integrates devices natively right inside `Bluetooth & Peripherals` (1-click Connect/Disconnect, Trust, PipeWire/PulseAudio A2DP/HFP audio profile switching, `Integrate All Natively`, and guarded missing-driver install), and powers `astra_av_and_peripherals` in Stephen AI.
- Hardened Floating Mini-Orb gating (`floating_orb_explicitly_permitted` permission guard in `AppConfig`, legacy config auto-neutralization on load, `_show_mini_orb()` double-check, immediate Settings toggle persistence, and tray menu `Disable Floating Mini-Orb (Don't Show Again)`) so the floating Mini-Orb can never appear again unless explicitly permitted.
- Fixed multi-word Research Topic harvesting & `web_search` (`_web_search_impl` now falls back from DuckDuckGo bot-blocks to ArchWiki, StackExchange, Wikipedia, and GitHub APIs with smart keyword distillation, MediaWiki plain-text extracts, accurate topic chunk counting, and `tags` forwarding on `store`).
- Fixed Quick Action OS update tool selection (`astra_custom_tool_forge` & `astra_sop_templates` are no longer injected on unrelated prompts, preventing bogus `custom_helper` errors on `"Check for pending OS package, Flatpak, and firmware updates..."`).
- Added automatic HTTP 400 context-length overflow auto-compaction & progressive retry (for both OpenAI-compat/LM Studio and native Ollama) plus proactive chat history/tool-result budget capping so long chats never fail with context-length `Bad Request` errors.
- Improved Stephen AI `"Research Now"` topic harvesting (`astra_knowledge_library` + `list_topics`/`prefetch`) and added `astra_file_guardian(action='pause_catalog')` + `cron_schedule` matching for overnight scans stopping at 1 AM.
- Fixed `"Update my pc too"` tool selection in Stephen AI (`_select_tool_schemas` now includes `astra_system_updates` + `sudo_exec` for `"update"`/`"updates"`, `astra_system_updates(action='apply')` reports pending updates clearly below Level 4 or prompts for sudo with a 300s timeout at Level 4, and turn-0 grounding covers `"update my pc"`).

### Stephen AI Rename & Dedicated Bluetooth & Peripherals Category
- Renamed **Hermes OS AI** across the sidebar, topbar, Command Deck tile, chat assistant persona (`Stephen · Stephen AI`), setup wizard, and settings to **Stephen AI** in honor of the user's late father (keeping all existing internal configs, sessions, and memories seamlessly intact).
- Added a dedicated **Bluetooth & Peripherals** (`peripherals`) sidebar category & page (`astracradle/ui/pages/peripherals_page.py`) showing **all connected devices**: Bluetooth devices with live battery % & `<20%` low-battery alert switch, all USB/HID/PCIe/input peripherals with BadUSB Trust & Strict Kernel Gate controls, audio outputs/mics, displays, and USB autosuspend nodes.

### Hermes AI Quick Actions Dropdown & Tool Grounding Audit
- Replaced the 2-row quick-fix button grid below the chat box with a single compact **Quick Actions Dropdown** (`CTkOptionMenu` + `▶ Run`) containing 15 verified actions, including Full PC File Catalog & Pre-Launch Guard, Smart TVs & LAN Sinkhole Scan, Bluetooth Battery Check (`<20%`), Storage/SMART/Services, System/Firmware Updates, Crash Logs & Error Audit, and Verify Work / Second Opinion.
- Fixed real tool flaws discovered during full button audit: `astra_process_lookup(query='')` now returns live top CPU/RAM processes instead of failing, `astra_fix_safe` now works standalone (`GuardedExecutor` + `SafeBeginnerFixer`) without an attached GUI fixer, `astra_rollback_undo` now reads `RollbackEntry.action_id` instead of crashing on missing `action_type`, `astra_av_and_peripherals` now includes live Bluetooth device & battery telemetry, and internal `astra_*` syntax no longer leaks into quick-action chat bubbles.

### Hermes AI On-The-Fly Shell & Preference Adaptation (Fish / Zsh / Bash / Standing Rules)
- Added `astra_adapt_preferences` tool and `hermes_preferred_shell` config so Hermes adapts on the fly when told to switch shells (e.g., *"use Fish instead of bash for all commands"*) or given new standing rules, persisting them into `config.json`, `USER.md`, and `MEMORY.md`.
- Updated `shell_exec` and `_run_sudo_prompted` to execute directly through the active preferred shell (`fish -c`, `zsh -c`, `bash -c`, etc.) instead of hardcoded `/bin/sh`, plus turn-0 auto-grounding so Hermes applies live shell/rule preferences immediately instead of refusing.

### Hermes AI Full PC File Catalog, Passive Idle Scanner & Pre-Activation Guard
- Added `PcFileGuardian` (`astracradle/core/file_guardian.py`) and the `astra_file_guardian` Hermes tool so Hermes can catalog PC files/drives, capture full system/hardware/package/port inventory, passively scan during idle time (`cpu < 25%` and not gaming), verify incoming files (`Downloads`/`Desktop`/`autostart`/`systemd user`), and warn the user **before** risky files or startup units are turned on.
- Updated Hermes prompts, tool routing, short-retry intent inheritance (`"Try again"` / `"Go ahead"`), and universal turn-0/fallback grounding across Wi-Fi, diagnostics, startup, remote tasks, Smart TV/LAN, and file catalog prompts so Astra/Hermes runs live AstraCradle tools directly instead of claiming it lacks OS/hardware access.

### Hermes AI Chat Delete, Live Working Indicator & Stability Fixes
- Added **Delete Chat** button next to **+ New Chat** in Hermes AI.
- Added an animated `Working... (Xs)` indicator (cycling `.` / `..` / `...` + elapsed timer) in both the active chat bubble and a live status bar above the input box, and preserved live streaming/step updates even when switching AstraCradle menus or tabs while Hermes is working.
- Fixed crash when deleting all chat sessions including `"default"` by deferring widget rebuilds safely after button/dialog callbacks and guarding empty `"default"` deletes.
- Added `BUG_REPORTS.txt` in the repository root for tracking user/QA bug reports and regression tests.

### In-App GitHub Updater & Settings Preservation
- Updated `ModuleAndUpdateManager.pull_from_github_and_update()` to pull `.git` clones directly (`git fetch` / `git pull` + editable pip sync) before zip fallback.
- Preserves live user settings (`config.json`, Hermes memories/library, AstraShield rules) across updates and automatically restarts into the newly updated build.

### AstraShield Smart TV & Ad-Blocking Improvements
- Expanded Samsung Tizen ad & ACR blocklist (`ads.samsungads.com`, `samsungtvads.com`, `acr-us-prd.samsungcloud.tv`, `log-config.samsungacr.com`) while keeping essential Samsung TV app/store/clock domains allowlisted.
- Added UDP + TCP port `53 -> 5353` redirect (`nftables` / `iptables`) for LAN TV Mode and Pass-Through / clean-restore mode.

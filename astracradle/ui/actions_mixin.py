"""Action handlers, deployment hub, updates, settings save & reboot persistence for AstraCradleApp."""

from __future__ import annotations

from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import platform
import shutil
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

from .. import __app_name__
from ..core.advanced_controls import GpuPowerAndFanController
from ..core.models import PlaybookStep, SystemSnapshot
from ..core.safeguard_plus import (
    PortableProfileBackup,
    ProcessTranslator,
    StartupDelayManager,
)
from ..theme import get_palette, get_ui_fonts
from .modals import (
    ComprehensiveSetupDialog,
    CrashRecoveryDialog,
    DryRunDiffDialog,
    ProcessExplanationDialog,
    SudoPasswordDialog,
)
from .pages.dashboard_snapshot import update_command_deck_snapshot_inplace
try:
    from .pages.monitoring import refresh_monitoring_peripherals, update_monitoring_live
except ImportError:
    refresh_monitoring_peripherals = update_monitoring_live = None  # type: ignore[assignment]


class AstraCradleActionsMixin:
    """User-triggered actions, background deploy helpers, settings persistence & restart lifecycle."""

    def on_deep_scan(self) -> None:
        self.begin_task_progress("deep_scan", "Deep scanning 8 subsystems...")
        self.refresh_telemetry_async(include_dns=True, also_scan=True)

    def on_execute_playbook_step(self, step: PlaybookStep) -> None:
        if not step.action_id:
            return
        res = self.executor.execute_action(
            step.action_id,
            self._active_adapter(),
            self.config_obj,
            params=step.action_params,
            dry_run=bool(self.dry_run_var.get()),
            why=f"Playbook Step {step.step_number}: {step.title}",
        )
        step.status = "simulated" if res.dry_run else ("applied" if res.ok else "failed")
        step.result_note = res.message
        if res.dry_run and res.preview_items:
            DryRunDiffDialog(
                self,
                self.palette,
                self.fonts,
                res.title,
                res.message,
                res.preview_items,
                on_execute_real=lambda s=step: self._execute_step_real(s),
            )
        self.show_toast(res.message, undo_entry_id=(None if res.dry_run else res.entry_id))
        self._render_playbook()
        self.refresh_telemetry_async(include_dns=False, also_scan=True)

    def _execute_step_real(self, step: PlaybookStep) -> None:
        if not step.action_id:
            return
        res = self.executor.execute_action(
            step.action_id,
            self._active_adapter(),
            self.config_obj,
            params=step.action_params,
            dry_run=False,
            why=f"Confirmed after Dry-Run diff preview: {step.title}",
        )
        step.status = "applied" if res.ok else "failed"
        step.result_note = res.message
        self.show_toast(res.message, undo_entry_id=res.entry_id)
        self._render_playbook()
        self.refresh_telemetry_async(include_dns=False, also_scan=True)

    def on_safe_auto_optimize(self) -> None:
        if not self.latest_playbook:
            self.on_deep_scan()
            return
        adapter = self._active_adapter()
        dry = bool(self.dry_run_var.get())
        ran = 0
        for step in self.latest_playbook.steps:
            if step.can_auto_fix and step.action_id and step.safety_tier in ("safe_auto", "guarded"):
                res = self.executor.execute_action(
                    step.action_id,
                    adapter,
                    self.config_obj,
                    params=step.action_params,
                    dry_run=dry,
                    why="Safe Auto-Optimize batch run",
                )
                step.status = "simulated" if res.dry_run else ("applied" if res.ok else "failed")
                step.result_note = res.message
                ran += 1
        self.show_toast(f"{'Simulated' if dry else 'Safely executed'} {ran} guarded optimization step(s).")
        self.refresh_telemetry_async(include_dns=True, also_scan=True)

    def on_clean_selected_caches(self) -> None:
        if not self.latest_report:
            return
        paths = [
            t.path
            for t in self.latest_report.cache_targets
            if t.exists and self._cache_check_vars.get(t.target_id, tk.BooleanVar(value=False)).get()
        ]
        if not paths:
            self.show_toast("Select at least one existing cache target first.")
            return
        res = self.executor.execute_action(
            "clean_paths",
            self._active_adapter(),
            self.config_obj,
            params={"paths": paths},
            dry_run=bool(self.dry_run_var.get()),
            why="User selected storage targets in System Modules",
        )
        if res.dry_run and res.preview_items:
            DryRunDiffDialog(
                self,
                self.palette,
                self.fonts,
                res.title,
                res.message,
                res.preview_items,
                on_execute_real=lambda ps=paths: self._clean_paths_confirmed(ps),
            )
        self.show_toast(res.message, undo_entry_id=(None if res.dry_run else res.entry_id))
        self.refresh_telemetry_async(include_dns=False, also_scan=True)

    def _clean_paths_confirmed(self, paths: list[str]) -> None:
        res = self.executor.execute_action(
            "clean_paths",
            self._active_adapter(),
            self.config_obj,
            params={"paths": paths},
            dry_run=False,
            why="User confirmed Dry-Run diff preview",
        )
        self.show_toast(res.message, undo_entry_id=res.entry_id)
        self.refresh_telemetry_async(include_dns=False, also_scan=True)

    def _run_single_action(self, action_id: str) -> None:
        res = self.executor.execute_action(
            action_id, self._active_adapter(), self.config_obj, dry_run=bool(self.dry_run_var.get())
        )
        self.show_toast(res.message)
        if self.current_nav == "safeguards":
            self._render_safeguards()

    def on_renice_proc(self, pid: int) -> None:
        _, msg = self.executor.safe_renice_process(pid, self.config_obj)
        self.show_toast(msg)
        self.refresh_telemetry_async(include_dns=False, also_scan=True)

    def on_terminate_proc(self, pid: int, name: str) -> None:
        if self.config_obj.require_confirm_moderate:
            if not messagebox.askyesno(
                "Confirm Turn Off",
                f"Send graceful terminate signal (SIGTERM) to '{name}' (PID {pid})?",
            ):
                return
        ok, msg = self.executor.safe_terminate_process(pid, self.config_obj)
        self.show_toast(msg)
        if ok:
            self.refresh_telemetry_async(include_dns=False, also_scan=True)

    def on_run_self_heal(self) -> None:
        self.latest_self_heal, self.latest_audit = self.self_heal.run_full_self_heal(
            self._active_adapter(),
            self.config_obj,
            command_db=self.command_db,
            device_registry=self.device_registry,
            companion=self.mobile_companion,
        )
        self.show_toast("Self-Heal is temporarily unavailable; no checks or repairs were performed.", important=True)
        if self.current_nav == "safeguards":
            self._render_safeguards()

    def on_simulate_self_heal(self) -> None:
        self.latest_self_heal, self.latest_audit = self.self_heal.simulate_fault_and_heal(
            self._active_adapter(), self.config_obj
        )
        self.show_toast("Fault simulation is temporarily unavailable; your configuration was not changed.", important=True)
        self._render_safeguards()

    def on_submit_crash_report(self, report=None) -> str:
        _, out_p, msg = self.crash_analyzer.submit_redacted_crash_report(
            report,
            user_consented=True,
        )
        self.show_toast(msg)
        return msg

    def on_submit_crash_report_with_prompt(self) -> None:
        if not self.confirm_yes_no(
            "Send Redacted Crash Log to Repo Service?",
            "May AstraCradle write a privacy-redacted crash report into `crash_reports/` for troubleshooting?",
            [
                "Strips API keys, Bearer tokens, MAC addresses, Wi-Fi SSIDs, emails, usernames, and hostnames.",
                "Stored in the repo's internal crash-log inbox (`crash_reports/`).",
            ],
            yes_label="Yes — Send Redacted Log",
            no_label="No — Keep Local Only",
            force_prompt=True,
        ):
            self.show_toast("Crash report kept local only.")
            return
        self.on_submit_crash_report(self.startup_crash_report)

    def on_simulate_crash(self) -> None:
        report = self.crash_analyzer.simulate_crash_and_diagnose(self.config_obj.active_profile)
        self._render_safeguards()
        CrashRecoveryDialog(
            self,
            self.palette,
            self.fonts,
            report,
            on_submit_crash=self.on_submit_crash_report,
        )

    def on_rollback_entry(self, entry_id: str) -> None:
        try:
            ok, msg = self.rollback_mgr.rollback_entry(entry_id)
        except Exception:
            self.show_toast("Rollback did not complete; no quarantine file restore was attempted. Inspect recovery evidence before retrying.", important=True)
            return
        self.journal.log_event(
            "RollbackManager",
            "rollback_entry",
            msg,
            f"User restored quarantined files from entry {entry_id}",
            "ok" if ok else "warning",
        )
        self.show_toast(msg)
        if self.current_nav == "safeguards":
            self._render_safeguards()
        self.refresh_telemetry_async(include_dns=False, also_scan=True)

    def on_shred_entry(self, entry_id: str) -> None:
        if not self.confirm_yes_no(
            "Permanent Zero-Pass Shred",
            "Permanently zero-overwrite and delete quarantined files for this entry?",
            ["This permanently erases the quarantined backup and CANNOT be undone."],
            yes_label="Yes, Shred Permanently",
            no_label="No, Keep Backup",
            force_prompt=True,
        ):
            return
        ok, msg = self.rollback_mgr.shred_quarantine_entry(entry_id, confirm_irreversible=True)
        self.journal.log_event(
            "RollbackManager",
            "shred_quarantine_entry",
            msg,
            f"User confirmed irreversible zero-pass shred for {entry_id}",
            "ok" if ok else "warning",
        )
        self.show_toast(msg)
        self._render_safeguards()

    def on_export_playbook(self, fmt: str) -> None:
        if self.latest_playbook:
            out = self.playbook_builder.export(self.latest_playbook, self.cfg_mgr.playbooks_dir, fmt=fmt)
            self.show_toast(f"Exported Playbook -> {out}")

    def _should_run_hourly_github_check(self, now_mono: float | None = None) -> bool:
        if not self._show_startup_popups:
            return False
        if not bool(getattr(self.config_obj, "github_hourly_update_check", True)):
            return False
        if str(getattr(self.config_obj, "auto_update_mode", "silent_auto")) == "manual":
            return False
        if getattr(self, "_github_check_in_flight", False):
            return False
        if getattr(self, "_github_prompt_open", False) or getattr(self, "_github_update_in_progress", False):
            return False
        now = time.monotonic() if now_mono is None else float(now_mono)
        interval_s = max(300, int(getattr(self.config_obj, "github_check_interval_min", 60) or 60) * 60)
        return (now - float(getattr(self, "_last_github_check_ts", 0.0))) >= interval_s

    def _prompt_github_update_available(self, res, build_info: dict[str, str], *, ask_fn=None) -> bool:
        latest = str(getattr(res, "latest_version", "") or "")
        if not res.update_available or not latest:
            return False
        if getattr(self, "_github_prompt_open", False) or getattr(self, "_github_update_in_progress", False):
            return False
        if latest == getattr(self, "_prompted_github_version", ""):
            return False
        self._prompted_github_version = latest
        self._github_prompt_open = True
        self.show_toast(f"GitHub update available ({latest})!", color=self.palette.accent_brass)
        try:
            self.tray.notify("AstraCradle Update Ready", f"Newer GitHub build {latest} is available.")
        except Exception:
            pass
        asker = ask_fn or messagebox.askyesno
        upd_mgr = getattr(self, "updater", None)
        if upd_mgr is not None:
            changelog_url = upd_mgr.get_changelog_url(self.config_obj, repo_dir=Path(__file__).resolve().parents[2])
        else:
            from ..core.updater import ModuleAndUpdateManager

            changelog_url = ModuleAndUpdateManager.get_changelog_url(
                self.config_obj, repo_dir=Path(__file__).resolve().parents[2]
            )
        try:
            want_upd = bool(
                asker(
                    f"AstraCradle Update Available ({latest})",
                    f"Your local AstraCradle ({build_info.get('display_version', '')}) is behind GitHub ({latest}).\n\n"
                    f"View full changelog in the repo:\n{changelog_url}\n\n"
                    "Download, install, and restart AstraCradle automatically once finished?\n"
                    "(Your settings, Hermes memories, and library stay untouched.)",
                )
            )
        finally:
            self._github_prompt_open = False
        if not want_upd:
            return False
        self._github_update_in_progress = True
        if hasattr(self, "settings_gh_ver_lbl") and self.settings_gh_ver_lbl.winfo_exists():
            self.settings_gh_ver_lbl.configure(
                text=f"GitHub Sync: Downloading & installing {latest}...",
                text_color=self.palette.accent_cyan,
            )
        if hasattr(self, "upd_status_lbl") and self.upd_status_lbl.winfo_exists():
            self.upd_status_lbl.configure(text=f"Downloading & installing update {latest} from GitHub...")
        self.show_toast(f"Downloading & installing AstraCradle {latest}...", important=True)

        def _apply_worker() -> None:
            repo_root = Path(__file__).resolve().parents[2]
            ok = False
            msg = "Update failed."
            try:
                ok, msg = self.updater.pull_from_github_and_update(self.config_obj, repo_dir=repo_root)
                if ok:
                    reapplied, _ = self.updater.reapply_remembered_setup(
                        self.config_obj, self.lifecycle, repo_dir=repo_root, wifi_optimizer=self.wifi_optimizer
                    )
                    if reapplied:
                        msg = f"{msg} ({'; '.join(reapplied)})"
                    self.cfg_mgr.save(self.config_obj)
            except Exception as exc:
                ok = False
                msg = f"Update error: {exc}"

            def _done() -> None:
                self._github_update_in_progress = False
                if not self.winfo_exists():
                    return
                self._refresh_install_memory_label()
                self._refresh_settings_profile_label()
                self._sync_ui_vars_from_config()
                new_info = self.updater.get_local_build_info(repo_dir=repo_root)
                if hasattr(self, "settings_ver_lbl") and self.settings_ver_lbl.winfo_exists():
                    self.settings_ver_lbl.configure(text=f"{__app_name__} · {new_info['display_version']}")
                if hasattr(self, "settings_gh_ver_lbl") and self.settings_gh_ver_lbl.winfo_exists():
                    self.settings_gh_ver_lbl.configure(
                        text=(
                            f"GitHub Sync: Updated to {latest} — restarting automatically..."
                            if ok
                            else f"GitHub Sync: Update failed ({msg[:90]})"
                        ),
                        text_color=(self.palette.accent_jade if ok else self.palette.accent_brass),
                    )
                if hasattr(self, "upd_status_lbl") and self.upd_status_lbl.winfo_exists():
                    self.upd_status_lbl.configure(text=msg)
                self.show_toast(
                    f"Update to {latest} complete! Closing & restarting AstraCradle..." if ok else msg,
                    important=True,
                )
                if ok and self._show_startup_popups:
                    self.after(350, self.restart_application)

            try:
                self.after(0, _done)
            except Exception:
                self._github_update_in_progress = False

        threading.Thread(target=_apply_worker, daemon=True).start()
        return True

    def _refresh_github_version_badge_async(self, *, prompt_if_outdated: bool = False) -> None:
        if not self._show_startup_popups:
            return
        if getattr(self, "_github_check_in_flight", False):
            return
        self._github_check_in_flight = True
        self._last_github_check_ts = time.monotonic()

        def _worker() -> None:
            repo_root = Path(__file__).resolve().parents[2]
            try:
                res = self.updater.check_for_updates(self.config_obj, check_remote=True, repo_dir=repo_root)
                build_info = self.updater.get_local_build_info(repo_dir=repo_root)
            except Exception:
                self._github_check_in_flight = False
                return

            def _apply() -> None:
                self._github_check_in_flight = False
                self._last_github_check_ts = time.monotonic()
                if not self.winfo_exists():
                    return
                if res.update_available:
                    gh_text = f"GitHub Sync: Update available ({res.latest_version}) — click 'Check & Update Now'"
                    gh_col = self.palette.accent_brass
                else:
                    gh_text = f"GitHub Sync: Latest version installed ({build_info['display_version']})"
                    gh_col = self.palette.accent_jade
                self._last_gh_sync_state = (gh_text, gh_col)
                self._last_upd_status_text = res.status_message
                if hasattr(self, "settings_ver_lbl") and self.settings_ver_lbl.winfo_exists():
                    self.settings_ver_lbl.configure(text=f"{__app_name__} · {build_info['display_version']}")
                if hasattr(self, "settings_gh_ver_lbl") and self.settings_gh_ver_lbl.winfo_exists():
                    self.settings_gh_ver_lbl.configure(text=gh_text, text_color=gh_col)
                if hasattr(self, "upd_status_lbl") and self.upd_status_lbl.winfo_exists():
                    self.upd_status_lbl.configure(text=res.status_message)
                if prompt_if_outdated and res.update_available:
                    self.after(800, lambda r=res, b=build_info: self._prompt_github_update_available(r, b))

            try:
                self.after(0, _apply)
            except Exception:
                self._github_check_in_flight = False

        threading.Thread(target=_worker, daemon=True).start()

    def on_open_changelog(self) -> None:
        import webbrowser

        repo_root = Path(__file__).resolve().parents[2]
        url = self.updater.get_changelog_url(self.config_obj, repo_dir=repo_root)
        self._copy_text(url)
        try:
            webbrowser.open(url)
        except Exception:
            pass
        self.show_toast(f"Opened & copied Changelog URL: {url}")

    def on_check_updates(self) -> None:
        if getattr(self, "_github_update_in_progress", False):
            self.show_toast("Update is already running in the background — please wait a moment.")
            return
        if hasattr(self, "set_update_repo_var"):
            repo_txt = self.set_update_repo_var.get().strip()
            if repo_txt and repo_txt != self.config_obj.update_repo_url:
                self.config_obj.update_repo_url = repo_txt
                self.cfg_mgr.save(self.config_obj)

        repo_root = Path(__file__).resolve().parents[2]
        if not self._show_startup_popups:
            # Headless / unit-test synchronous path
            res = self.updater.check_for_updates(self.config_obj, check_remote=True, repo_dir=repo_root)
            changelog_url = self.updater.get_changelog_url(self.config_obj, repo_dir=repo_root)
            if res.update_available and res.release_notes.startswith("https://"):
                ok, msg = self.updater.pull_from_github_and_update(self.config_obj, repo_dir=repo_root)
                if ok:
                    reapplied, _ = self.updater.reapply_remembered_setup(
                        self.config_obj, self.lifecycle, repo_dir=repo_root, wifi_optimizer=self.wifi_optimizer
                    )
                    if reapplied:
                        msg = f"{msg} ({'; '.join(reapplied)})"
                    self.cfg_mgr.save(self.config_obj)
                    self._refresh_install_memory_label()
                    self._refresh_settings_profile_label()
                    self._sync_ui_vars_from_config()
                self.upd_status_lbl.configure(text=msg)
                self.show_toast(msg, important=True)
                return
            self._finish_local_update_check(res, repo_root, changelog_url)
            return

        if hasattr(self, "settings_gh_ver_lbl") and self.settings_gh_ver_lbl.winfo_exists():
            self.settings_gh_ver_lbl.configure(
                text="GitHub Sync: Checking repository for updates...",
                text_color=self.palette.accent_cyan,
            )
        if hasattr(self, "upd_status_lbl") and self.upd_status_lbl.winfo_exists():
            self.upd_status_lbl.configure(text="Checking GitHub for updates...")
        self.show_toast("Checking GitHub for updates...")

        def _check_worker() -> None:
            try:
                res = self.updater.check_for_updates(self.config_obj, check_remote=True, repo_dir=repo_root)
                changelog_url = self.updater.get_changelog_url(self.config_obj, repo_dir=repo_root)
            except Exception as exc:
                err_msg = f"Update check failed: {exc}"
                self.after(0, lambda m=err_msg: self.show_toast(m, important=True))
                return

            def _on_checked() -> None:
                if not self.winfo_exists():
                    return
                if res.update_available and res.release_notes.startswith("https://"):
                    want_upd = messagebox.askyesno(
                        f"AstraCradle Update Ready ({res.latest_version})",
                        f"A newer version ({res.latest_version}) is live on GitHub.\n\n"
                        f"View full changelog in the repo:\n{changelog_url}\n\n"
                        "Download, install, and restart automatically once finished? (Your settings & rollback vault stay untouched.)",
                    )
                    if not want_upd:
                        if hasattr(self, "upd_status_lbl") and self.upd_status_lbl.winfo_exists():
                            self.upd_status_lbl.configure(text=f"Update {res.latest_version} skipped for now.")
                        return
                    self._github_update_in_progress = True
                    if hasattr(self, "settings_gh_ver_lbl") and self.settings_gh_ver_lbl.winfo_exists():
                        self.settings_gh_ver_lbl.configure(
                            text=f"GitHub Sync: Pulling & installing {res.latest_version}...",
                            text_color=self.palette.accent_cyan,
                        )
                    if hasattr(self, "upd_status_lbl") and self.upd_status_lbl.winfo_exists():
                        self.upd_status_lbl.configure(text=f"Pulling & installing {res.latest_version}...")
                    self.show_toast(f"Installing update {res.latest_version}...", important=True)

                    def _pull_worker() -> None:
                        ok = False
                        msg = "Update failed."
                        try:
                            ok, msg = self.updater.pull_from_github_and_update(self.config_obj, repo_dir=repo_root)
                            if ok:
                                reapplied, _ = self.updater.reapply_remembered_setup(
                                    self.config_obj,
                                    self.lifecycle,
                                    repo_dir=repo_root,
                                    wifi_optimizer=self.wifi_optimizer,
                                )
                                if reapplied:
                                    msg = f"{msg} ({'; '.join(reapplied)})"
                                self.cfg_mgr.save(self.config_obj)
                        except Exception as exc:
                            ok = False
                            msg = f"Update error: {exc}"

                        def _pull_done() -> None:
                            self._github_update_in_progress = False
                            if not self.winfo_exists():
                                return
                            self._refresh_install_memory_label()
                            self._refresh_settings_profile_label()
                            self._sync_ui_vars_from_config()
                            new_info = self.updater.get_local_build_info(repo_dir=repo_root)
                            if hasattr(self, "settings_ver_lbl") and self.settings_ver_lbl.winfo_exists():
                                self.settings_ver_lbl.configure(text=f"{__app_name__} · {new_info['display_version']}")
                            if hasattr(self, "settings_gh_ver_lbl") and self.settings_gh_ver_lbl.winfo_exists():
                                self.settings_gh_ver_lbl.configure(
                                    text=(
                                        f"GitHub Sync: Updated to {res.latest_version} — restarting automatically..."
                                        if ok
                                        else f"GitHub Sync: Update failed ({msg[:90]})"
                                    ),
                                    text_color=(self.palette.accent_jade if ok else self.palette.accent_brass),
                                )
                            if hasattr(self, "upd_status_lbl") and self.upd_status_lbl.winfo_exists():
                                self.upd_status_lbl.configure(text=msg)
                            self.show_toast(
                                f"Update to {res.latest_version} complete! Closing & restarting AstraCradle..." if ok else msg,
                                important=True,
                            )
                            if ok and self._show_startup_popups:
                                self.after(350, self.restart_application)

                        try:
                            self.after(0, _pull_done)
                        except Exception:
                            self._github_update_in_progress = False

                    threading.Thread(target=_pull_worker, daemon=True).start()
                    return

                self._finish_local_update_check(res, repo_root, changelog_url)

            self.after(0, _on_checked)

        threading.Thread(target=_check_worker, daemon=True).start()

    def _finish_local_update_check(self, res, repo_root: Path, changelog_url: str) -> None:
        build_info = self.updater.get_local_build_info(repo_dir=repo_root)
        if res.update_available:
            bundle_cand = Path(res.release_notes) if res.release_notes and Path(res.release_notes).exists() else None
            if bundle_cand is not None:
                if not self._show_startup_popups or messagebox.askyesno(
                    f"AstraCradle Update Ready (v{res.latest_version})",
                    f"Found update package:\n{bundle_cand}\n\n"
                    f"Changelog: {changelog_url}\n\n"
                    "Apply this update now (your settings & rollback vault stay intact)?",
                ):
                    ok, msg = self.updater.install_update_bundle(bundle_cand, self.config_obj)
                    if ok:
                        reapplied, _ = self.updater.reapply_remembered_setup(
                            self.config_obj, self.lifecycle, repo_dir=repo_root, wifi_optimizer=self.wifi_optimizer
                        )
                        if reapplied:
                            msg = f"{msg} ({'; '.join(reapplied)})"
                        self.cfg_mgr.save(self.config_obj)
                        self._refresh_install_memory_label()
                    self.upd_status_lbl.configure(text=msg)
                    self.show_toast(
                        "Update installed! Closing & restarting AstraCradle..." if ok else msg,
                        important=True,
                    )
                    if ok and self._show_startup_popups:
                        self.after(350, self.restart_application)
                    return
            elif self.config_obj.auto_update_mode == "silent_auto" or messagebox.askyesno(
                f"AstraCradle Update Ready (v{res.latest_version})",
                f"{res.status_message}\n\nApply staged update now?",
            ):
                ok, msg = self.updater.stage_and_apply_local_update(self.config_obj)
                self.upd_status_lbl.configure(text=msg)
                self.show_toast(msg)
                return

        up_msg = f"You are fully updated with the latest version! ({build_info['display_version']})"
        self.upd_status_lbl.configure(text=res.status_message or up_msg)
        if hasattr(self, "settings_gh_ver_lbl") and self.settings_gh_ver_lbl.winfo_exists():
            self.settings_gh_ver_lbl.configure(
                text=f"GitHub Sync: Fully updated ({build_info['display_version']})",
                text_color=self.palette.accent_jade,
            )
        self.show_toast(up_msg)
        if self._show_startup_popups:
            messagebox.showinfo("AstraCradle is Up to Date", f"{up_msg}\n\n{res.status_message}")

    def _format_install_memory_summary(self) -> str:
        mem = self.updater.load_install_memory()
        steps = ", ".join(mem.get("remembered_steps") or []) or "none yet (auto-recorded on install/update)"
        desk = mem.get("desktop_icon")
        desk_txt = "Yes" if desk is True else ("No (Menu Only)" if desk is False else "Not set")
        hist_cnt = len(mem.get("update_history") or [])
        inst_dir = str(mem.get("install_dir") or "(not recorded)")
        return (
            f"Machine Update Memory: Install Dir: {inst_dir} · Desktop Icon: {desk_txt}\n"
            f"Remembered Steps: {steps} · Recorded Updates: {hist_cnt}"
        )

    def _refresh_install_memory_label(self) -> None:
        if hasattr(self, "machine_mem_lbl") and self.machine_mem_lbl.winfo_exists():
            self.machine_mem_lbl.configure(text=self._format_install_memory_summary())

    def _on_reapply_install_memory(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        reapplied, _ = self.updater.reapply_remembered_setup(
            self.config_obj, self.lifecycle, repo_dir=repo_root, wifi_optimizer=self.wifi_optimizer
        )
        self._refresh_install_memory_label()
        msg = "; ".join(reapplied) if reapplied else "Remembered machine setup steps verified & refreshed."
        self.show_toast(msg, color=self.palette.accent_jade)

    def _on_clear_install_memory(self) -> None:
        self.updater.clear_install_memory()
        self._refresh_install_memory_label()
        self.show_toast("Cleared remembered machine install history.")

    def _format_settings_profile_summary(self) -> str:
        last_scan = self.settings_profile.load_last_scan_status()
        status_txt = (
            str(last_scan.get("summary") or "Verified")
            if isinstance(last_scan, dict)
            else "Ready (pre-load scan active on every GitHub update)"
        )
        return (
            f"Verified User Settings File: {self.settings_profile.profile_path}\n"
            f"Last Scan Status: {status_txt}"
        )

    def _refresh_settings_profile_label(self) -> None:
        if hasattr(self, "settings_profile_lbl") and self.settings_profile_lbl.winfo_exists():
            self.settings_profile_lbl.configure(text=self._format_settings_profile_summary())

    def _sync_ui_vars_from_config(self) -> None:
        var_map = {
            "set_update_repo_var": self.config_obj.update_repo_url,
            "theme_var": self.config_obj.theme,
            "scale_var": self.config_obj.ui_scale,
            "lang_var": self.config_obj.language,
            "prof_var": self.config_obj.active_profile,
        }
        for attr, val in var_map.items():
            var_obj = getattr(self, attr, None)
            if var_obj is not None:
                try:
                    var_obj.set(val)
                except Exception:
                    pass

    def on_scan_and_reload_settings_profile(self) -> None:
        ok_rel, _, scan_rep = self.settings_profile.scan_and_reload_after_update(
            self.config_obj, force=True, keep_startup_reload_marker=False
        )
        self._sync_ui_vars_from_config()
        self._refresh_settings_profile_label()
        if ok_rel:
            self.show_toast(
                f"Settings scanned ({scan_rep.summary()}) & reloaded cleanly.",
                color=self.palette.accent_jade,
                important=True,
            )
        else:
            self.show_toast(
                f"Blocked corrupt settings reload: {'; '.join(scan_rep.errors[:2])}",
                important=True,
            )

    def on_install_update_bundle(self) -> None:
        picked = filedialog.askopenfilename(
            title="Select AstraCradle Update Bundle (.zip or .tar.gz)",
            filetypes=[
                ("AstraCradle Update Bundles", "*.zip *.tar.gz *.tgz"),
                ("All Files", "*.*"),
            ],
        )
        if not picked:
            return
        ok, msg = self.updater.install_update_bundle(Path(picked), self.config_obj)
        if ok:
            repo_root = Path(__file__).resolve().parents[2]
            reapplied, _ = self.updater.reapply_remembered_setup(
                self.config_obj, self.lifecycle, repo_dir=repo_root, wifi_optimizer=self.wifi_optimizer
            )
            if reapplied:
                msg = f"{msg} ({'; '.join(reapplied)})"
            self._refresh_install_memory_label()
        if ok:
            self.lifecycle.install_shortcuts(Path(__file__).resolve().parents[2])
        self.upd_status_lbl.configure(text=msg)
        self.show_toast(msg)

    def on_toggle_background_schedule(self) -> None:
        st = self.scheduler.schedule_status()
        if st.installed:
            ok, msg = self.scheduler.remove_schedule()
            self.config_obj.background_schedule_enabled = False
        else:
            ok, msg = self.scheduler.install_schedule(self.config_obj.schedule_interval_minutes)
            self.config_obj.background_schedule_enabled = ok
        self.cfg_mgr.save(self.config_obj)
        if hasattr(self, "set_sched_var"):
            try:
                self.set_sched_var.set(bool(self.config_obj.background_schedule_enabled))
            except Exception:
                pass
        new_st = self.scheduler.schedule_status()
        self.sched_btn.configure(
            text="Remove Background Schedule" if new_st.installed else "Install Background Schedule"
        )
        self.show_toast(msg)

    def on_run_benchmark(self) -> None:
        prev = self.benchmark.load_history()
        res = self.benchmark.run(label=self.config_obj.active_profile)
        delta_txt = ""
        if prev:
            delta = res.composite_score - prev[0].composite_score
            delta_txt = f" ({'+' if delta >= 0 else ''}{delta} vs prior)"
        msg = (
            f"Score {res.composite_score}/100{delta_txt} · CPU {res.cpu_mops_per_sec} Mops/s · "
            f"RAM {res.mem_copy_mb_per_sec} MB/s · Disk W/R {res.disk_write_mb_per_sec}/{res.disk_read_mb_per_sec} MB/s"
        )
        self.bench_lbl.configure(text=msg)
        self.show_toast(f"Micro-Benchmark complete: {res.composite_score}/100{delta_txt}")

    def on_export_recovery_bundle(self) -> None:
        out = self.recovery_exporter.export_zip()
        self.show_toast(f"Recovery Bundle exported -> {out}")

    def on_generate_weekly_digest(self) -> None:
        score = self.latest_playbook.health_score if self.latest_playbook else 90
        recl = self.latest_playbook.total_reclaimable_bytes if self.latest_playbook else 0
        crashes = len(self.crash_analyzer.load_history())
        entries = len(self.journal.read_entries(limit=500))
        out = self.digest_gen.generate(score, recl, crashes, entries, self.config_obj.active_profile)
        self.show_toast(f"Weekly HTML Digest saved -> {out}")

    def _on_toggle_auto_detect(self) -> None:
        self.config_obj.app_auto_detect_enabled = bool(self.auto_det_var.get())
        self.cfg_mgr.save(self.config_obj)
        self.show_toast(
            f"App Auto-Detector {'ENABLED' if self.config_obj.app_auto_detect_enabled else 'DISABLED'}."
        )

    def _explain_process(self, proc) -> None:
        info = ProcessTranslator.explain(
            proc.name, is_protected=proc.protected, is_ai=(proc.category == "ai_chatbot")
        )
        ProcessExplanationDialog(self, self.palette, self.fonts, info)

    def _delay_startup_item(self, item) -> None:
        ok, msg = StartupDelayManager.apply_delay_to_item(item, delay_seconds=60)
        self.journal.log_event(
            "StartupDelay",
            "delay_startup_item",
            msg,
            "User chose to delay heavy startup item by 60s for faster login",
            "ok" if ok else "warning",
        )
        self.show_toast(msg)

    def _run_dead_sweep(self) -> None:
        roots = [self._last_dup_scan_dir, str(Path.home() / ".cache")]
        self._last_dead_items = self.dead_sweeper.scan(roots, self._active_adapter(), max_items=60)
        self.show_toast(f"Found {len(self._last_dead_items)} empty folders / broken shortcuts / dead symlinks.")
        self._render_modules()

    def _quarantine_privacy_traces(self) -> None:
        traces = self.privacy_sweeper.scan(self.config_obj)
        if not traces:
            self.show_toast("No privacy caches to clean.")
            return
        res = self.executor.execute_action(
            "clean_paths",
            self._active_adapter(),
            self.config_obj,
            params={"paths": [t.path for t in traces]},
            dry_run=bool(self.dry_run_var.get()),
            why="User cleaned non-credential browser/thumbnail caches",
        )
        self.show_toast(res.message)
        self._render_modules()

    def _rebaseline_shield(self) -> None:
        self.integrity_shield.accept_new_baseline()
        self.show_toast("Accepted new SHA-256 baseline for Integrity Shield.")
        self._render_modules()

    def on_save_settings(self) -> None:
        win_state = self._capture_window_state()
        theme_changed = self.set_theme_var.get() != self.config_obj.theme
        lang_changed = self.set_lang_var.get() != self.config_obj.language
        scale_changed = self.set_scale_var.get() != getattr(self, "_applied_scale", self.config_obj.ui_scale)
        self.config_obj.theme = self.set_theme_var.get()
        self.config_obj.ui_scale = self.set_scale_var.get()
        self.config_obj.language = self.set_lang_var.get()
        self.i18n.set_language(self.config_obj.language)
        if hasattr(self, "set_motion_style_var"):
            self.config_obj.motion_style = self.set_motion_style_var.get()
        if hasattr(self, "set_animations_var"):
            self.config_obj.animations_enabled = bool(self.set_animations_var.get())
        if hasattr(self, "set_boot_splash_var"):
            self.config_obj.boot_star_gather_splash = bool(self.set_boot_splash_var.get())
        if hasattr(self, "set_floating_orb_var"):
            want_orb = bool(self.set_floating_orb_var.get())
            self.config_obj.floating_orb_on_minimize = want_orb
            self.config_obj.floating_orb_explicitly_permitted = want_orb
            if not want_orb:
                self._hide_mini_orb()
        if hasattr(self, "set_hover_icon_var"):
            self.config_obj.hover_icon_animation = bool(self.set_hover_icon_var.get())
        if hasattr(self, "set_solar_backdrop_var"):
            self.config_obj.solar_backdrop_enabled = bool(self.set_solar_backdrop_var.get())
        if hasattr(self, "set_desktop_widget_var"):
            self.config_obj.desktop_widget_enabled = bool(self.set_desktop_widget_var.get())
        if hasattr(self, "set_widget_top_var"):
            self.config_obj.desktop_widget_always_on_top = bool(self.set_widget_top_var.get())
            if self._desktop_widget is not None:
                try:
                    if self._desktop_widget.winfo_exists() and self._desktop_widget.always_on_top != self.config_obj.desktop_widget_always_on_top:
                        self._desktop_widget.toggle_pin()
                except Exception:
                    pass
        if hasattr(self, "set_widget_mode_var"):
            self.config_obj.desktop_widget_mode = self.set_widget_mode_var.get()
            if self._desktop_widget is not None:
                try:
                    if self._desktop_widget.winfo_exists():
                        self._desktop_widget.mode = self.config_obj.desktop_widget_mode
                        self._desktop_widget.mode_btn.configure(text=self._desktop_widget.mode[:3].upper())
                except Exception:
                    pass
        if hasattr(self, "set_auto_triggers_var"):
            self.config_obj.auto_trigger_rules_enabled = bool(self.set_auto_triggers_var.get())
        if hasattr(self, "set_crash_rb_var"):
            self.config_obj.crash_auto_rollback_on_boot = bool(self.set_crash_rb_var.get())
        if hasattr(self, "set_global_hotkeys_var"):
            self.config_obj.global_hotkeys_enabled = bool(self.set_global_hotkeys_var.get())
        if hasattr(self, "set_doh_enabled_var"):
            self.config_obj.upstream_doh_enabled = bool(self.set_doh_enabled_var.get())
            self.adblock_shield.doh_enabled = self.config_obj.upstream_doh_enabled
        if hasattr(self, "set_doh_provider_var"):
            self.config_obj.upstream_doh_provider = self.set_doh_provider_var.get()
            self.adblock_shield.doh_provider = self.config_obj.upstream_doh_provider
        if self.config_obj.desktop_widget_enabled:
            self.show_desktop_widget()
        else:
            self.hide_desktop_widget(persist_disabled=False)
        if hasattr(self, "hero_motion_canvas"):
            eff_mode = (
                "Reduced Motion"
                if (bool(self.set_low_power.get()) or not self.config_obj.animations_enabled)
                else self.config_obj.motion_style
            )
            self.hero_motion_canvas.set_mode(eff_mode)
        if hasattr(self, "category_emblem"):
            self.category_emblem.set_animate(self.config_obj.animations_enabled and not bool(self.set_low_power.get()))
        if hasattr(self, "solar_backdrop"):
            self.solar_backdrop.set_enabled(
                bool(self.config_obj.solar_backdrop_enabled)
                and bool(self.config_obj.animations_enabled)
                and not bool(self.set_low_power.get())
                and self.config_obj.motion_style != "Reduced Motion"
            )
        if hasattr(self, "set_simple_mode_var"):
            self.config_obj.simple_mode = bool(self.set_simple_mode_var.get())
            self._apply_simple_mode(initial=False)
        self.config_obj.os_adapter_override = self.set_os_var.get()
        self.config_obj.auto_update_mode = self.set_upd_var.get()
        if hasattr(self, "set_gh_hourly_var"):
            self.config_obj.github_hourly_update_check = bool(self.set_gh_hourly_var.get())
        if hasattr(self, "set_update_repo_var"):
            repo_val = self.set_update_repo_var.get().strip()
            if repo_val:
                self.config_obj.update_repo_url = repo_val
        self.config_obj.quarantine_enabled = bool(self.set_q_enabled.get())
        self.config_obj.auto_self_heal = bool(self.set_self_heal.get())
        self.config_obj.low_power_ui_mode = bool(self.set_low_power.get())
        self.config_obj.show_tray_icon = bool(self.set_tray_icon_var.get())
        self.config_obj.minimize_to_tray = bool(self.set_tray_var.get())
        self.config_obj.start_minimized = bool(self.set_start_min_var.get())
        self.config_obj.launch_at_login = bool(self.set_login_var.get())
        self.config_obj.ram_guard_enabled = bool(self.set_ram_guard_var.get())
        self.config_obj.consent_privacy_scan = bool(self.set_privacy_var.get())
        self.config_obj.quiet_hours_enabled = bool(self.set_quiet.get())
        if hasattr(self, "set_auto_shield_var"):
            self.config_obj.astrashield_auto_start = bool(self.set_auto_shield_var.get())
        if hasattr(self, "set_tv_failsafe_var"):
            self.config_obj.astrashield_tv_auto_failsafe = bool(self.set_tv_failsafe_var.get())
        if hasattr(self, "set_bt_battery_var"):
            self.config_obj.bluetooth_battery_monitor_enabled = bool(self.set_bt_battery_var.get())
        if hasattr(self, "set_wifi_auto_var"):
            self.config_obj.wifi_auto_optimize = bool(self.set_wifi_auto_var.get())
        if hasattr(self, "set_confirm_prompts_var"):
            self.config_obj.confirm_important_prompts = bool(self.set_confirm_prompts_var.get())
        if hasattr(self, "set_badusb_var"):
            self.config_obj.badusb_guard_enabled = bool(self.set_badusb_var.get())
        if hasattr(self, "set_probalance_var"):
            self.config_obj.probalance_enabled = bool(self.set_probalance_var.get())
        if hasattr(self, "set_hermes_lib_gb_var"):
            self.config_obj.hermes_library_max_gb = max(1, min(200, int(self.set_hermes_lib_gb_var.get() or 10)))
        if hasattr(self, "set_hermes_lib_prefetch_var"):
            self.config_obj.hermes_library_auto_prefetch = bool(self.set_hermes_lib_prefetch_var.get())
        if hasattr(self, "set_hermes_lib_prune_var"):
            self.config_obj.hermes_library_auto_prune = bool(self.set_hermes_lib_prune_var.get())
        if hasattr(self, "hermes_mgr"):
            self.hermes_mgr.write_config_yaml(self.config_obj)
            if self.config_obj.hermes_library_auto_prune:
                self.hermes_mgr.prune_library(self.config_obj, aggressive=False)
        if hasattr(self, "set_sched_var"):
            want_sched = bool(self.set_sched_var.get())
            if want_sched != self.config_obj.background_schedule_enabled:
                if want_sched:
                    sok, _ = self.scheduler.install_schedule(self.config_obj.schedule_interval_minutes)
                    self.config_obj.background_schedule_enabled = sok
                else:
                    self.scheduler.remove_schedule()
                    self.config_obj.background_schedule_enabled = False
                if hasattr(self, "sched_btn") and self.sched_btn.winfo_exists():
                    new_st = self.scheduler.schedule_status()
                    self.sched_btn.configure(
                        text="Remove Background Schedule" if new_st.installed else "Install Background Schedule"
                    )
        if hasattr(self, "set_reboot_persist_var"):
            want_rb = bool(self.set_reboot_persist_var.get())
            if want_rb != self.config_obj.reboot_persistence_enabled:
                if want_rb:
                    ok_rb, msg_rb = self.lifecycle.install_reboot_persistence(
                        self.config_obj, elevation=self.elevation
                    )
                    self.config_obj.reboot_persistence_enabled = ok_rb
                    if not ok_rb:
                        self.set_reboot_persist_var.set(False)
                    self.show_toast(msg_rb)
                else:
                    self.lifecycle.remove_reboot_persistence(elevation=self.elevation)
                    self.config_obj.reboot_persistence_enabled = False
        self.lifecycle.set_launch_at_login(
            self.config_obj.launch_at_login,
            Path(__file__).resolve().parents[2],
            start_minimized=self.config_obj.start_minimized,
            start_widget=self.config_obj.desktop_widget_enabled,
        )
        if self.config_obj.show_tray_icon or self.config_obj.minimize_to_tray:
            self.tray.start()
        else:
            self.tray.stop()
        try:
            self.config_obj.quarantine_retention_days = max(1, min(365, int(self.set_q_days.get())))
            self.config_obj.quarantine_max_mb = max(64, min(102400, int(self.set_q_max.get())))
            floor = float(self.set_disk_floor.get())
            if math.isfinite(floor):
                self.config_obj.disk_safety_floor_percent = max(2.0, min(40.0, floor))
        except ValueError:
            pass
        raw_procs = self.set_proc_box.get("1.0", "end").strip()
        self.config_obj.excluded_processes = [x.strip() for x in raw_procs.split(",") if x.strip()]
        raw_paths = self.set_paths_box.get("1.0", "end").strip()
        self.config_obj.custom_protected_paths = [x.strip() for x in raw_paths.splitlines() if x.strip()]

        self.telemetry.update_exclusions(self.config_obj.excluded_processes)
        self.cfg_mgr.save(self.config_obj)
        self.journal.log_event(
            "Settings",
            "save_settings",
            "Saved Universal Settings & Protected Allow-Lists",
            "User updated system configuration",
            "ok",
        )
        if scale_changed:
            self._apply_ui_scale(preserve_window=True)
        if theme_changed or lang_changed or scale_changed:
            self._hot_reload_ui(win_state=win_state)
            self.refresh_telemetry_async(include_dns=True, also_scan=True)
            self.show_toast("Theme, scale & language applied live!")
        else:
            self._restore_window_state(win_state)
            self.refresh_telemetry_async(include_dns=True, also_scan=True)
            self.show_toast("Universal Settings saved & applied.")

    def _hot_reload_ui(self, win_state: dict[str, object] | None = None) -> None:
        """Rebuilds sidebar & workspace live when theme, contrast, scale, or language changes."""
        st = win_state or self._capture_window_state()
        active_nav = self.current_nav
        active_hw = self.current_hw_tab
        active_mod = self.current_module_tab
        active_pb = self.current_pb_tab
        active_auto = self.current_auto_tab
        self.palette = get_palette(self.config_obj.theme)
        self.fonts = get_ui_fonts(1.0)
        self._applied_scale = self.config_obj.ui_scale
        ctk.set_appearance_mode(self.palette.mode)
        self.configure(fg_color=self.palette.bg_canvas)
        for w in (getattr(self, "sidebar", None), getattr(self, "main_area", None)):
            if w is not None:
                try:
                    w.destroy()
                except Exception:
                    pass
        self._build_layout()
        self._apply_simple_mode(initial=True)
        self.current_hw_tab = active_hw
        self.current_module_tab = active_mod
        self.current_pb_tab = active_pb
        self.current_auto_tab = active_auto
        self.switch_nav(active_nav)
        if self.latest_snapshot:
            self._update_telemetry_cards(self.latest_snapshot)
        if self.latest_report and self.latest_playbook:
            self._update_diagnosis_overview(self.latest_report, self.latest_playbook)
        self._restore_window_state(st)
        try:
            self.after(40, lambda s=st: self._restore_window_state(s))
        except Exception:
            pass

    def on_export_config(self) -> None:
        dest = filedialog.asksaveasfilename(
            title="Export AstraCradle Config",
            defaultextension=".json",
            initialfile="astracradle_profile.json",
            filetypes=[("JSON files", "*.json")],
        )
        if dest:
            Path(dest).write_text(json.dumps(asdict(self.config_obj), indent=2), encoding="utf-8")
            self.show_toast(f"Exported configuration to {dest}")

    def on_fix_everything_safe(self) -> None:
        dry_now = bool(self.dry_run_var.get()) if hasattr(self, "dry_run_var") else bool(self.config_obj.dry_run_default)
        pre_snap_cached = self.latest_snapshot
        pre_score = self.latest_report.health_score if self.latest_report else 90
        self.begin_task_progress("fix_safe", "Running 1-Click Fix Everything Safe...")

        def _worker() -> None:
            try:
                from ..core.safe_fix_pipeline import SafeFixPipeline

                adapter = self._active_adapter()
                pre_snap = pre_snap_cached or self.telemetry.collect(adapter, include_dns=False, include_process_details=False)
                baseline = self.autopilot.capture_proof_baseline(pre_snap, pre_score)
                pipe = SafeFixPipeline(
                    self.cfg_mgr,
                    self.journal,
                    executor=self.executor,
                    rollback_mgr=self.rollback_mgr,
                    safe_fixer=self.safe_fixer,
                    ram_standby_mgr=getattr(self, "ram_standby_mgr", None),
                )
                fix_res = pipe.run(adapter, self.config_obj, dry_run=dry_now)
                post_snap = self.telemetry.collect(adapter, include_dns=False, include_process_details=False)
                post_rep = self.diagnostics.run_scan(post_snap, adapter, self.config_obj)
                proof = self.autopilot.compare_proof_scorecard("Fix Everything Safe", baseline, post_snap, post_rep.health_score)
                self._ui_queue.put(("fix_safe_done", fix_res["summary"], proof.summary, fix_res["notes"]))
            except Exception as exc:
                self._ui_queue.put(("fix_safe_err", str(exc)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_script_pack(self) -> None:
        dest = filedialog.asksaveasfilename(
            title="Export Verified Script Pack",
            defaultextension=".json",
            initialfile="astracradle-script-pack.json",
            filetypes=[("JSON Script Pack", "*.json")],
        )
        if not dest:
            return
        _, msg, _ = self.scripts_engine.export_script_pack(Path(dest))
        self.show_toast(msg)

    def _on_import_script_pack(self) -> None:
        src = filedialog.askopenfilename(
            title="Import Verified Script Pack",
            filetypes=[("JSON Script Pack", "*.json"), ("All Files", "*.*")],
        )
        if not src:
            return
        ok, msg, _ = self.scripts_engine.import_script_pack(Path(src))
        self.show_toast(msg, color=self.palette.accent_jade if ok else self.palette.accent_coral)
        self._render_scripts()

    def _on_export_portable_profile(self) -> None:
        dest = filedialog.asksaveasfilename(
            title="Export Portable AstraCradle Profile",
            defaultextension=".astracradle-profile",
            initialfile="astracradle-backup.astracradle-profile",
            filetypes=[("AstraCradle Profile", "*.astracradle-profile *.zip")],
        )
        if not dest:
            return
        _, msg, _ = PortableProfileBackup.export_profile_archive(self.cfg_mgr, Path(dest), self.journal)
        self.show_toast(msg)

    def _on_import_portable_profile(self) -> None:
        src = filedialog.askopenfilename(
            title="Import Portable AstraCradle Profile",
            filetypes=[("AstraCradle Profile", "*.astracradle-profile *.zip"), ("All Files", "*.*")],
        )
        if not src:
            return
        ok, msg = PortableProfileBackup.import_profile_archive(Path(src), self.cfg_mgr, self.journal)
        if ok:
            self.config_obj = self.cfg_mgr.load()
            self._hot_reload_ui()
        self.show_toast(msg, color=self.palette.accent_jade if ok else self.palette.accent_coral)

    def on_show_weekly_digest(self) -> None:
        blk = self.adblock_shield.status().blocked_queries
        digest = self.safe_fixer.build_weekly_digest(adblock_blocked_count=blk)
        self.show_toast("Generated 7-Day AstraCradle Weekly Digest.")
        if self._show_startup_popups:
            messagebox.showinfo("AstraCradle 7-Day Weekly Digest", digest)

    def _on_toggle_astrashield_hosts(self, enable: bool) -> None:
        if enable:
            if not self.confirm_yes_no(
                "Enable AstraShield System Hosts Sinkhole",
                "Write AstraShield ad/tracker/telemetry sinkhole rules into the system hosts file?",
                [
                    "Reversible anytime by toggling OFF or restoring via Quarantine/Rollback Vault.",
                    "Keeps YouTube playback streams (*.googlevideo.com) untouched when Safe Prune is ON.",
                ],
                yes_label="Yes, Enable Sinkhole",
                no_label="No, Cancel",
            ):
                self._render_modules()
                return
            ok, msg = self.adblock_shield.enable_hosts_sinkhole(
                self.config_obj.astrashield_categories,
                dry_run=bool(self.dry_run_var.get()),
            )
        else:
            ok, msg = self.adblock_shield.disable_hosts_sinkhole()
        self.config_obj.astrashield_enabled = bool(enable and ok)
        self.cfg_mgr.save(self.config_obj)
        self.show_toast(msg)
        self._render_modules()

    def _on_toggle_astrashield_dns(self, enable: bool) -> None:
        if enable:
            ok, msg = self.adblock_shield.start_dns_sinkhole(
                port=self.config_obj.astrashield_dns_port,
                upstream=self.config_obj.astrashield_upstream_dns,
            )
            self.config_obj.astrashield_dns_enabled = bool(ok)
        else:
            _, msg = self.adblock_shield.stop_dns_sinkhole()
            self.config_obj.astrashield_dns_enabled = False
        self.cfg_mgr.save(self.config_obj)
        self.show_toast(msg)
        self._render_modules()

    def _auto_start_astrashield_async(self) -> None:
        def _worker() -> None:
            msgs: list[str] = []
            if self.config_obj.astrashield_enabled and not self.adblock_shield.is_hosts_active():
                # Only auto-write hosts at startup when writable directly (never block startup with sudo prompt)
                try:
                    ok_h, msg_h = self.adblock_shield.enable_hosts_sinkhole(
                        self.config_obj.astrashield_categories, dry_run=False
                    )
                    if ok_h:
                        msgs.append(msg_h)
                except Exception:
                    pass
            dns_ok = True
            if self.config_obj.astrashield_lan_tv_mode:
                dns_ok, msg_d = self.adblock_shield.start_lan_dns_sinkhole(
                    port=53,
                    fallback_port=self.config_obj.astrashield_dns_port,
                    upstream=self.config_obj.astrashield_upstream_dns,
                    allow_elevation=False,
                )
                msgs.append(msg_d)
            elif self.config_obj.astrashield_dns_enabled:
                dns_ok, msg_d = self.adblock_shield.start_dns_sinkhole(
                    port=self.config_obj.astrashield_dns_port,
                    upstream=self.config_obj.astrashield_upstream_dns,
                )
                msgs.append(msg_d)
            if not dns_ok and self.config_obj.astrashield_tv_auto_failsafe:
                tv_st = self.lan_tv_shield.load_failsafe_state()
                if tv_st and tv_st.get("active"):
                    _, rmsg = self.lan_tv_shield.restore_tv_settings(
                        reason="startup_sinkhole_failed", shield=self.adblock_shield
                    )
                    msgs.append(rmsg)
            if msgs:
                self._ui_queue.put(("pihole_synced", msgs[-1], None))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_toggle_astrashield_autostart(self, enable: bool) -> None:
        self.config_obj.astrashield_auto_start = bool(enable)
        self.cfg_mgr.save(self.config_obj)
        self.show_toast(
            f"AstraShield Auto-Start on Startup {'ENABLED' if enable else 'DISABLED'}."
        )

    def _on_toggle_tv_failsafe(self, enable: bool) -> None:
        self.config_obj.astrashield_tv_auto_failsafe = bool(enable)
        self.cfg_mgr.save(self.config_obj)
        self.show_toast(
            f"TV Failsafe Auto-Reset {'ENABLED' if enable else 'DISABLED'}."
        )

    def restart_application(self) -> None:
        """Fully terminates AstraCradle (main window, widget & taskbar/tray app), waits for exit, and relaunches."""
        import subprocess
        import sys

        self.cfg_mgr.save(self.config_obj)
        try:
            if getattr(self.config_obj, "astrashield_tv_auto_failsafe", True):
                tv_st = self.lan_tv_shield.load_failsafe_state()
                if tv_st and tv_st.get("active"):
                    self.lan_tv_shield.restore_tv_settings(reason="app_restart", shield=self.adblock_shield)
            self.adblock_shield.stop_dns_sinkhole()
            for attr_name in ("_desktop_widget", "_floating_orb", "_tray_menu_popup"):
                w_obj = getattr(self, attr_name, None)
                if w_obj is not None:
                    try:
                        w_obj.destroy()
                    except Exception:
                        pass
                    setattr(self, attr_name, None)
            self.tray.stop()
            self.crash_analyzer.mark_clean_shutdown()
            if hasattr(self, "single_instance"):
                self.single_instance.release()
        except Exception:
            pass
        if self._show_startup_popups:
            helper_py = (
                "import os, signal, subprocess, sys, time\n"
                "old_pid = int(sys.argv[1])\n"
                "py_exe = sys.argv[2]\n"
                "deadline = time.monotonic() + 2.0\n"
                "while time.monotonic() < deadline:\n"
                "    try:\n"
                "        os.kill(old_pid, 0)\n"
                "    except OSError:\n"
                "        break\n"
                "    time.sleep(0.05)\n"
                "else:\n"
                "    for sig in (signal.SIGTERM, getattr(signal, 'SIGKILL', signal.SIGTERM)):\n"
                "        try:\n"
                "            os.kill(old_pid, sig)\n"
                "            time.sleep(0.15)\n"
                "        except OSError:\n"
                "            break\n"
                "subprocess.Popen([py_exe, '-m', 'astracradle'], start_new_session=True, close_fds=True)\n"
            )
            subprocess.Popen(
                [sys.executable, "-c", helper_py, str(os.getpid()), sys.executable],
                start_new_session=True,
                close_fds=True,
            )
        try:
            self.destroy()
        except Exception:
            pass
        try:
            self.quit()
        except Exception:
            pass
        if self._show_startup_popups:
            os._exit(0)

    def on_setup_and_restart_astrashield(self) -> None:
        """Configures AstraShield host + DNS sinkhole with auto-start on startup, then restarts AstraCradle."""
        dry = bool(self.dry_run_var.get())
        self.config_obj.astrashield_auto_start = True
        self.config_obj.astrashield_dns_enabled = True
        self.config_obj.astrashield_lan_tv_mode = True
        self.config_obj.astrashield_tv_auto_failsafe = True
        self.config_obj.astrashield_youtube_safe_prune = True
        ok_h, msg_h = self.adblock_shield.enable_hosts_sinkhole(
            self.config_obj.astrashield_categories, dry_run=dry
        )
        self.config_obj.astrashield_enabled = bool(ok_h and not dry)
        self.cfg_mgr.save(self.config_obj)
        if not self._show_startup_popups:
            self.show_toast(f"Setup complete ({msg_h}); ready for restart.")
            return
        if messagebox.askyesno(
            "AstraShield Configured — Restart Now?",
            f"Sinkhole setup complete ({msg_h}).\n"
            "Auto-Start Sinkhole on Startup & TV Failsafe Auto-Reset are now ON.\n\n"
            "Restart AstraCradle now so everything initializes fresh?",
        ):
            self.restart_application()

    def _prompt_sudo_password(self, title_text: str, reason_text: str) -> str | None:
        """Show the native sudo/admin password prompt cleanly on the Tk main thread."""
        if not self._show_startup_popups:
            return None

        def _open() -> str | None:
            dlg = SudoPasswordDialog(
                self,
                self.palette,
                self.fonts,
                title_text=title_text,
                reason_text=reason_text,
                pkexec_available=(platform.system() == "Linux" and bool(shutil.which("pkexec"))),
            )
            self.wait_window(dlg)
            return dlg.result

        if threading.current_thread() is threading.main_thread():
            return _open()
        done = threading.Event()
        holder: dict[str, str | None] = {"val": None}

        def _dispatch() -> None:
            try:
                holder["val"] = _open()
            finally:
                done.set()

        try:
            self.after(0, _dispatch)
            done.wait(timeout=180)
        except Exception:
            return None
        return holder["val"]

    def _on_save_diff_snapshot(self) -> None:
        out = self.baseline_diff.capture_snapshot(
            self._active_adapter(),
            self.config_obj,
            autoruns=self.autoruns_auditor,
        )
        self.show_toast(f"Saved PC snapshot -> {out.name}")
        self._render_modules()

    def _on_compare_snapshots(self) -> None:
        snaps = self.baseline_diff.list_snapshots()
        if len(snaps) < 2:
            self.baseline_diff.capture_snapshot(self._active_adapter(), self.config_obj, autoruns=self.autoruns_auditor)
            snaps = self.baseline_diff.list_snapshots()
        if len(snaps) < 2:
            self.show_toast("Saved initial baseline snapshot. Save one more later to compare changes!")
            return
        diff = self.baseline_diff.diff_snapshots(snaps[-2], snaps[-1])
        self.show_toast(diff.summary_lines[1])
        if self._show_startup_popups:
            messagebox.showinfo("What Changed Since My PC Was Fast?", "\n".join(diff.summary_lines))

    def _copy_text(self, text: str) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update()
            self.show_toast("Copied commands to clipboard!")
        except Exception:
            self.show_toast("Clipboard unavailable in headless display.")

    # ------------------------------------------------------------------
    # Command Deck: 1-Button Setup & Deploy Hub + Full Live Diagnostics
    # ------------------------------------------------------------------
    def _build_command_deck_deploy_hub(self) -> None:
        p = self.palette
        for c in self.dash_deploy_frame.winfo_children():
            c.destroy()
        hdr = ctk.CTkFrame(self.dash_deploy_frame, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(10, 4))
        ctk.CTkLabel(
            hdr,
            text="1-Button Automatic Setup & Deploy Control Center",
            font=self.fonts["body_bold"],
            text_color=p.accent_cyan,
        ).pack(side="left")
        ctk.CTkButton(
            hdr,
            text="Deploy All Toggled Fixes Now",
            height=30,
            fg_color=p.accent_jade,
            hover_color=p.accent_jade_hover,
            text_color="#071510",
            font=self.fonts["body_bold"],
            command=self._deploy_selected_command_deck_items,
        ).pack(side="right")

        ctk.CTkLabel(
            self.dash_deploy_frame,
            text=(
                "Toggle the items you want and click 'Deploy All Toggled Fixes Now', or hit any single "
                "'Auto Setup & Deploy' button below to solve it immediately."
            ),
            font=self.fonts["small"],
            text_color=p.text_secondary,
        ).pack(anchor="w", padx=16, pady=(0, 6))

        self._deploy_vars: dict[str, tk.BooleanVar] = {}
        items = [
            ("astrashield_yt", "AstraShield Ad/Tracker Blocker + YouTube Safe Ad-Prune", True),
            ("lan_tv_shield", "LAN Smart TV & Network Device YouTube Ad-Shield DNS", bool(getattr(self.config_obj, "astrashield_lan_tv_mode", False))),
            ("pihole_sync", "Download & Sync Standard Pi-hole Blocklists", True),
            ("stop_conflicts", "Turn Off Conflicting Background Tools (DNS/Fan/Optimizer)", True),
            ("badusb_guard", "BadUSB Pre-Connection Gate + Active Peripheral Ping (Default ON)", bool(self.config_obj.badusb_guard_enabled)),
            ("fast_dns", "Apply Fast-DNS (Cloudflare 1.1.1.1)", False),
            ("safe_fix_ram", "Free Standby RAM + 1-Click Safe Storage/Ghost Sweep", True),
            ("probalance", "Enable ProBalance CPU Hog Restraint", bool(self.config_obj.probalance_enabled)),
            ("shortcuts_icon", "Install App Menu & Tray Shortcuts (Asks Before Desktop Icon)", False),
        ]
        for key, label, default_on in items:
            var = tk.BooleanVar(value=default_on)
            self._deploy_vars[key] = var
            row = ctk.CTkFrame(self.dash_deploy_frame, fg_color=p.bg_elevated, corner_radius=8)
            row.pack(fill="x", padx=16, pady=2)
            ctk.CTkCheckBox(row, text=label, variable=var, font=self.fonts["small"]).pack(
                side="left", padx=10, pady=5
            )
            ctk.CTkButton(
                row,
                text="Auto Setup & Deploy",
                width=142,
                height=24,
                fg_color=p.accent_cyan,
                text_color="#071217",
                font=self.fonts["caption"],
                command=lambda k=key: self._run_single_setup_deploy(k),
            ).pack(side="right", padx=8, pady=4)
        ctk.CTkFrame(self.dash_deploy_frame, height=8, fg_color="transparent").pack()

    def _run_single_setup_deploy(self, key: str, quiet: bool = False) -> tuple[bool, str]:
        dry = bool(self.dry_run_var.get())
        if key == "astrashield_yt":
            rd = self.adblock_shield.load_rules()
            rd["youtube_safe_prune"] = True
            cats = set(rd.get("categories", [])) | {"ads", "youtube_ads", "trackers", "telemetry", "malware"}
            rd["categories"] = sorted(cats)
            self.adblock_shield.save_rules(rd)
            js_p, _ = self.adblock_shield.export_youtube_ad_prune_assets()
            ok_h, msg_h = self.adblock_shield.enable_hosts_sinkhole(rd["categories"], dry_run=dry)
            ok_d, msg_d = self.adblock_shield.start_dns_sinkhole(
                port=self.config_obj.astrashield_dns_port,
                upstream=self.config_obj.astrashield_upstream_dns,
            )
            self.config_obj.astrashield_enabled = bool(ok_h)
            self.config_obj.astrashield_youtube_safe_prune = True
            self.cfg_mgr.save(self.config_obj)
            res_msg = f"AstraShield + YouTube Ad-Pruner ready ({js_p.name}): {msg_h} | {msg_d}"
            if not quiet:
                self.show_toast(res_msg)
            return ok_h or ok_d, res_msg

        if key == "lan_tv_shield":
            self.config_obj.astrashield_lan_tv_mode = True
            self.cfg_mgr.save(self.config_obj)
            ok_tv, msg_tv = self.adblock_shield.start_lan_dns_sinkhole(
                port=53,
                fallback_port=self.config_obj.astrashield_dns_port,
                upstream=self.config_obj.astrashield_upstream_dns,
            )
            self._latest_lan_devices = self.lan_tv_shield.scan_lan_devices(self.adblock_shield, ssdp_timeout=0.5)
            full_tv_msg = f"{msg_tv} (Found {len(self._latest_lan_devices)} LAN device(s))"
            if not quiet:
                self.show_toast(full_tv_msg)
            return ok_tv, full_tv_msg

        if key == "pihole_sync":
            ok_p, msg_p, _ = self.adblock_shield.download_pihole_blocklists(timeout=10.0)
            if ok_p and self.adblock_shield.is_hosts_active() and not dry:
                self.adblock_shield.enable_hosts_sinkhole(self.config_obj.astrashield_categories, dry_run=False)
            if not quiet:
                self.show_toast(msg_p)
            return ok_p, msg_p

        if key == "stop_conflicts":
            conflicts = self.conflict_detector.scan_conflicts()
            if not conflicts:
                msg_c = "Zero conflicting programs or services running."
                if not quiet:
                    self.show_toast(msg_c)
                return True, msg_c
            stopped = 0
            last_msg = ""
            for cf in conflicts:
                ok_c, last_msg = self.conflict_detector.stop_conflict(cf, dry_run=dry, elevation=self.elevation)
                if ok_c:
                    stopped += 1
            msg_c = f"Processed {stopped}/{len(conflicts)} conflicting tool(s). {last_msg}"
            if not quiet:
                self.show_toast(msg_c)
                self.refresh_telemetry_async(include_dns=False, also_scan=False)
            return stopped > 0, msg_c

        if key == "badusb_guard":
            self.config_obj.badusb_guard_enabled = True
            self.config_obj.usb_strict_gate = True
            self.cfg_mgr.save(self.config_obj)
            ok_u, msg_u = self.usb_guard.set_strict_precheck_gate(True, dry_run=dry)
            if not quiet:
                self.show_toast(msg_u)
            return ok_u, msg_u

        if key == "fast_dns":
            ok_n, msg_n = self.net_dns_inspector.apply_dns_preset(
                "Cloudflare (1.1.1.1)", dry_run=dry, elevation=self.elevation
            )
            if not quiet:
                self.show_toast(msg_n)
            return ok_n, msg_n

        if key == "safe_fix_ram":
            ok_r, msg_r, _ = self.ram_standby_mgr.trim_standby_ram(dry_run=dry, elevation=self.elevation)
            _, _, notes = self.safe_fixer.run_fix_everything_safe(
                self._active_adapter(), self.config_obj, dry_run=dry
            )
            msg_all = f"{msg_r} | {' ; '.join(notes[:2])}"
            if not quiet:
                self.show_toast(msg_all)
            return ok_r, msg_all

        if key == "probalance":
            self.config_obj.probalance_enabled = True
            self.cfg_mgr.save(self.config_obj)
            msg_pb = "ProBalance CPU Hog Restraint enabled."
            if not quiet:
                self.show_toast(msg_pb)
            return True, msg_pb

        if key == "shortcuts_icon":
            repo_root = Path(__file__).resolve().parents[2]
            want_desktop = False
            if not quiet and self._show_startup_popups:
                want_desktop = self.confirm_yes_no(
                    "Add Desktop Icon?",
                    "Install App Menu & System Tray icons now. Also add an icon on your Desktop?",
                    yes_label="Yes, Add Desktop Icon",
                    no_label="No, Menu & Tray Only",
                    force_prompt=True,
                )
            created = self.lifecycle.install_shortcuts(repo_root, include_desktop_icon=want_desktop)
            self.tray.ensure_running()
            msg_s = f"Installed {len(created)} AstraCradle launcher shortcut(s) and refreshed system tray."
            if not quiet:
                self.show_toast(msg_s)
            return True, msg_s

        return False, f"Unknown setup action '{key}'."

    def _deploy_selected_command_deck_items(self) -> None:
        selected = [k for k, v in getattr(self, "_deploy_vars", {}).items() if v.get()]
        if not selected:
            self.show_toast("Toggle at least one setup item first.")
            return
        results: list[str] = []
        for k in selected:
            ok, msg = self._run_single_setup_deploy(k, quiet=True)
            results.append(f"{'OK' if ok else 'WARN'} [{k}]: {msg}")
        self.show_toast(f"Deployed {len(selected)} toggled setup action(s)!")
        if self._show_startup_popups:
            messagebox.showinfo("AstraCradle Batch Setup & Deploy Complete", "\n\n".join(results))
        self.refresh_telemetry_async(include_dns=True, also_scan=True)

    def _update_command_deck_diagnostics(self, snap: SystemSnapshot, gpu=None) -> None:
        update_command_deck_snapshot_inplace(self, snap, gpu)
        if self.current_nav == "monitoring" and update_monitoring_live is not None:
            update_monitoring_live(self)
            if refresh_monitoring_peripherals is not None:
                refresh_monitoring_peripherals(self)

    def on_export_forensic_crash_log(self, save_as: bool = False) -> dict:
        dest_file = None
        if save_as and self._show_startup_popups:
            chosen = filedialog.asksaveasfilename(
                title="Save Paste-Ready Forensic & Crash Log",
                defaultextension=".txt",
                initialfile="AstraCradle_Crash_Forensic_Log.txt",
                filetypes=[("Text / Markdown Log", "*.txt *.md"), ("All Files", "*.*")],
            )
            if not chosen:
                return {}
            dest_file = Path(chosen)
        res = self.ai_exporter.export_forensic_crash_log(
            config_obj=self.config_obj,
            self_heal_events=(self.latest_self_heal or self.self_heal.load_ledger()[:7]),
            self_audit=self.latest_audit,
            crash_report=asdict(self.startup_crash_report) if self.startup_crash_report else None,
            shield_status=asdict(self.adblock_shield.status()),
            tv_failsafe_state=self.lan_tv_shield.load_failsafe_state(),
            dest_file=dest_file,
        )
        self._copy_text(str(res["text"]))
        self.show_toast(
            f"Copied paste-ready Forensic & Crash Log ({res['line_count']} lines) -> {res['path']}"
        )
        if self._show_startup_popups:
            messagebox.showinfo(
                "Forensic & Crash Log Ready to Paste",
                f"Exported {res['line_count']} lines to:\n  {res['path']}\n"
                f"Latest mirror:\n  {res['latest_path']}\n\n"
                "The complete paste-ready log is already copied to your clipboard — just paste it here!",
            )
        return res

    def open_comprehensive_setup(self) -> None:
        ComprehensiveSetupDialog(
            self,
            self.palette,
            self.fonts,
            self.config_obj,
            on_apply=self._apply_comprehensive_setup,
        )

    def _apply_comprehensive_setup(
        self,
        preset_name: str,
        overrides: dict | None = None,
        create_shortcut: bool = False,
        sync_pihole: bool = False,
    ) -> list[str]:
        win_state = self._capture_window_state()
        applied = self.config_obj.apply_comprehensive_setup(preset_name, overrides=overrides)
        self.cfg_mgr.save(self.config_obj)
        self._apply_simple_mode(initial=False)
        if self.config_obj.show_tray_icon or self.config_obj.minimize_to_tray:
            self.tray.start()
        pkg_root = Path(__file__).resolve().parent
        repo_root = Path(__file__).resolve().parents[1]
        self.lifecycle.install_shortcuts(
            repo_root if (repo_root / "assets").exists() else pkg_root,
            include_desktop_icon=bool(create_shortcut),
        )
        self.lifecycle.set_launch_at_login(
            self.config_obj.launch_at_login,
            Path(__file__).resolve().parents[2],
            start_minimized=self.config_obj.start_minimized,
        )
        if sync_pihole:
            self._on_sync_pihole_lists()
        self.journal.log_event(
            "ComprehensiveSetup",
            "apply_setup",
            f"Applied Comprehensive Setup '{preset_name}' ({len(applied)} settings)",
            "User configured full AstraCradle suite in one pass",
            "ok",
        )
        self._hot_reload_ui(win_state=win_state)
        self.show_toast(f"Comprehensive Setup '{preset_name}' applied ({len(applied)} settings)!")
        return applied

    def on_export_ai_diagnostic_bundle(self) -> None:
        snap_dict = asdict(self.latest_snapshot) if self.latest_snapshot else {}
        gpu_live = GpuPowerAndFanController.probe_live_power_and_fan()
        conflicts_list = [asdict(c) for c in (self._latest_conflicts or self.conflict_detector.scan_conflicts())]
        shield_dict = asdict(self.adblock_shield.status())
        crash_dict = asdict(self.startup_crash_report) if self.startup_crash_report else {}
        audit_list = [asdict(a) for a in (self.latest_audit or [])]
        res = self.ai_exporter.export_ai_handoff_bundle(
            snapshot_data=snap_dict,
            sensors_data=self._latest_sensors,
            gpu_data=gpu_live,
            conflicts_data=conflicts_list,
            shield_status=shield_dict,
            crash_report=crash_dict,
            self_audit=audit_list,
        )
        msg = (
            f"Exported AI Diagnostic Log ({res['anomaly_count']} flag(s), {res['archived_count']} archived) -> {res['zip']}"
        )
        self._copy_text(str(res["markdown"]))
        self.show_toast(msg)
        if self._show_startup_popups:
            messagebox.showinfo(
                "AI Diagnostic & Forensic Archive Ready",
                f"Share either file below with Arena or any AI assistant to diagnose issues:\n\n"
                f"• Markdown Report: {res['markdown']}\n"
                f"• Full JSON Bundle: {res['json']}\n"
                f"• Complete Zip Archive: {res['zip']}\n\n"
                f"Report path copied to clipboard!",
            )

    def _on_stop_conflict(self, conflict) -> None:
        ok, msg = self.conflict_detector.stop_conflict(
            conflict, dry_run=bool(self.dry_run_var.get()), elevation=self.elevation
        )
        self.show_toast(msg, color=self.palette.accent_jade if ok else self.palette.accent_coral)
        self.refresh_telemetry_async(include_dns=False, also_scan=False)

    def _on_sync_pihole_lists(self) -> None:
        self.begin_task_progress("pihole", "Downloading standard Pi-hole blocklists (with YouTube playback safety)...")

        def worker() -> None:
            ok, msg, cnt = self.adblock_shield.download_pihole_blocklists(timeout=12.0)
            if ok and self.adblock_shield.is_hosts_active() and not bool(self.dry_run_var.get()):
                self.adblock_shield.enable_hosts_sinkhole(self.config_obj.astrashield_categories, dry_run=False)
            self._ui_queue.put(("pihole_synced", msg, cnt))

        threading.Thread(target=worker, daemon=True).start()

    def _on_toggle_youtube_safe_prune(self, enable: bool) -> None:
        rd = self.adblock_shield.load_rules()
        rd["youtube_safe_prune"] = bool(enable)
        self.adblock_shield.save_rules(rd)
        self.config_obj.astrashield_youtube_safe_prune = bool(enable)
        self.cfg_mgr.save(self.config_obj)
        self.show_toast(
            "YouTube Safe Ad-Prune ON (blocks ad beacons while protecting video playback)."
            if enable
            else "YouTube Safe Ad-Prune toggled OFF."
        )
        self._render_modules()

    def _on_export_youtube_adprune(self) -> None:
        js_path, flt_path = self.adblock_shield.export_youtube_ad_prune_assets()
        self._copy_text(str(js_path))
        self.show_toast(f"Generated YouTube Ad-Pruner: {js_path.name} & {flt_path.name}")
        if self._show_startup_popups:
            messagebox.showinfo(
                "YouTube Safe Ad-Pruner Ready",
                f"Generated browser-safe YouTube ad-pruning files:\n\n"
                f"1. Userscript (Tampermonkey / Violentmonkey):\n   {js_path}\n\n"
                f"2. uBlock Origin / AdGuard Filter List:\n   {flt_path}\n\n"
                f"Path copied to clipboard!",
            )

    def _on_trust_usb(self, dev) -> None:
        _, msg = self.usb_guard.trust_device(dev, self.config_obj, self.cfg_mgr)
        self.show_toast(msg)
        self.refresh_telemetry_async(include_dns=False, also_scan=False)

    def _on_toggle_badusb_guard(self, enable: bool) -> None:
        self.config_obj.badusb_guard_enabled = bool(enable)
        self.cfg_mgr.save(self.config_obj)
        self.show_toast(f"BadUSB Guard {'ENABLED (Default)' if enable else 'DISABLED'}.")
        self._render_modules()

    def _on_toggle_usb_strict_gate(self, enable: bool) -> None:
        self.config_obj.usb_strict_gate = bool(enable)
        self.cfg_mgr.save(self.config_obj)
        _, msg = self.usb_guard.set_strict_precheck_gate(enable, dry_run=bool(self.dry_run_var.get()))
        self.show_toast(msg)
        self._render_modules()

    def _on_toggle_lan_tv_dns(self, enable: bool) -> None:
        self.config_obj.astrashield_lan_tv_mode = bool(enable)
        self.cfg_mgr.save(self.config_obj)
        if enable:
            ok, msg = self.adblock_shield.start_lan_dns_sinkhole(
                port=53,
                fallback_port=self.config_obj.astrashield_dns_port,
                upstream=self.config_obj.astrashield_upstream_dns,
            )
            if not ok and getattr(self.config_obj, "astrashield_tv_auto_failsafe", True):
                tv_st = self.lan_tv_shield.load_failsafe_state()
                if tv_st and tv_st.get("active"):
                    _, rmsg = self.lan_tv_shield.restore_tv_settings(
                        reason="lan_tv_toggle_failed", shield=self.adblock_shield
                    )
                    msg = f"{msg} · {rmsg}"
            self.show_toast(msg)
        else:
            if getattr(self.config_obj, "astrashield_tv_auto_failsafe", True):
                tv_st = self.lan_tv_shield.load_failsafe_state()
                if tv_st and tv_st.get("active"):
                    self.lan_tv_shield.restore_tv_settings(
                        reason="lan_tv_dns_disabled", shield=self.adblock_shield
                    )
            _, msg = self.adblock_shield.stop_dns_sinkhole()
            self.show_toast(msg)
        self._render_modules()

    def _on_scan_lan_tvs(self) -> None:
        self.begin_task_progress("lan_tv", "Scanning Wi-Fi/LAN for Smart TVs and Bluetooth devices...")
        thresh = int(getattr(self.config_obj, "bluetooth_low_battery_threshold", 20) or 20)

        def _worker() -> None:
            devs = self.lan_tv_shield.scan_lan_devices(self.adblock_shield, ssdp_timeout=0.8)
            bt_report = self.lan_tv_shield.scan_and_track_bluetooth_batteries(low_threshold_pct=thresh)
            self._ui_queue.put(("lan_tv_scanned", devs, bt_report["devices"], bt_report))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_connect_protect_tv(self, dev) -> None:
        lan_ip = self.adblock_shield.get_lan_ipv4()
        listen_addr = self.adblock_shield.dns_listen_addr or ""
        port = 53
        if ":" in listen_addr:
            try:
                port = int(listen_addr.rsplit(":", 1)[-1])
            except Exception:
                port = 53
        _, msg, plan = self.lan_tv_shield.connect_and_protect_tv(dev, lan_ip=lan_ip, dns_port=port)
        self._copy_text(plan["dns_instruction"])
        self.show_toast(msg)
        self._render_modules()
        if self._show_startup_popups:
            body = "\n\n".join(plan["steps"])
            messagebox.showinfo(
                f"Smart TV Protected (Failsafe Armed) — {dev.brand} ({dev.ip})",
                f"Mode: {plan['companion_mode']}\n\n{body}\n\n"
                f"Failsafe Active: If AstraCradle closes or fails, TV resets back to router DNS ({plan['router_failsafe']}).\n"
                f"(DNS pair '{plan['dns_instruction']}' copied to clipboard!)",
            )

    def _on_restore_tv_failsafe(self) -> None:
        _, msg = self.lan_tv_shield.restore_tv_settings(reason="user_manual_reset", shield=self.adblock_shield)
        self.show_toast(msg)
        self._render_modules()

    def _on_connect_bluetooth(self, bt) -> None:
        ok, msg = self.lan_tv_shield.connect_bluetooth_device(bt.mac, connect=(not bt.connected))
        if ok:
            bt.connected = not bt.connected
        self.show_toast(msg, color=self.palette.accent_jade if ok else self.palette.accent_brass)
        self._render_modules()

    def on_setup_reboot_persistence(self) -> None:
        installed, _ = self.lifecycle.reboot_persistence_status()
        if installed:
            ok, msg = self.lifecycle.remove_reboot_persistence(elevation=self.elevation)
            if ok:
                self.config_obj.reboot_persistence_enabled = False
                if hasattr(self, "set_reboot_persist_var"):
                    self.set_reboot_persist_var.set(False)
        else:
            ok, msg = self.lifecycle.install_reboot_persistence(
                self.config_obj, elevation=self.elevation
            )
            if ok:
                self.config_obj.reboot_persistence_enabled = True
                if hasattr(self, "set_reboot_persist_var"):
                    self.set_reboot_persist_var.set(True)
        self.cfg_mgr.save(self.config_obj)
        if ok:
            self.updater.record_install_memory(
                reboot_persistence=bool(self.config_obj.reboot_persistence_enabled),
                step_note=("Enabled reboot persistence" if self.config_obj.reboot_persistence_enabled else "Removed reboot persistence"),
                config=self.config_obj,
            )
            self._refresh_install_memory_label()
        if hasattr(self, "reboot_persist_btn") and self.reboot_persist_btn.winfo_exists():
            now_inst, _ = self.lifecycle.reboot_persistence_status()
            self.reboot_persist_btn.configure(
                text=("Remove Root Reboot Service" if now_inst else "Setup Root Reboot Persistence (Sudo / Admin)")
            )
        self.show_toast(msg)

    def on_smart_stream_buffer_router_shield(self) -> dict:
        """1-Click Command Dashboard Action: Adaptive Video Buffer (5s->30s->120s),
        Live Gaming vs. Video Classifier, Multi-Device LAN Buffer & Sinkhole CDN Pre-Resolution,
        Router Outage/Reboot Redundancy + Daily 12:30 AM (00:30) Reset Schedule, and
        Hardware-Adaptive PC Calibration & Passive Self-Optimizing Co-Evolution."""
        ctrl = getattr(self, "stream_shield_ctrl", None)
        if ctrl is None:
            self.show_toast("Smart Stream, Buffer & Router Shield module is unavailable.")
            return {"ok": False}

        approved = True
        if getattr(self, "_show_startup_popups", True):
            approved = bool(
                messagebox.askyesno(
                    "Smart Stream, Buffer & Router Shield (1-Click Setup)",
                    "Activate all 10 Smart Stream, Buffer & Router Shield protections?\n\n"
                    "1. Adaptive Video Prebuffer: 5s Fast-Start -> 30s -> 120s (2-Minute Deep Cushion)\n"
                    "2. Live Gaming vs. Video Classifier: 0ms prebuffer delay for Sunshine/Moonlight (Tier 1 AC_VO) & automatic 30s paced mode during game streams\n"
                    "3. Multi-Device LAN Buffer & Sinkhole CDN Accelerator (192.168.0.193:53 & :8880)\n"
                    "4. Router Outage/Reboot Redundancy: RFC 8767 serve-stale DNS + 2-minute buffer bridge\n"
                    "5. Daily 12:30 AM (00:30) Router Reset Schedule with 12:28 AM Pre-Reboot 2-Minute Buffer Surge\n"
                    "6. Hardware-Adaptive PC Calibration & Passive Self-Optimizing Co-Evolution Engine\n"
                    "7. Stephen AI (Command Center Exclusive) <=15GB Non-Gaming / <=7GB Gaming VRAM Enforcer (1GB Anti-Stutter Buffer, OLLAMA_CONTEXT_LENGTH=16000; Astra=Pure Deterministic 0MB VRAM)\n"
                    "8. CachyOS Hybrid CPU (P-Core / E-Core) Affinity & Gaming Scheduler Tuner\n"
                    "9. Router Outage Failover Simulator & 12:28 AM -> 12:32 AM Reboot Verification Ledger\n"
                    "10. SPECTRUM.EXE 4-Path Home Wi-Fi & LAN Presence / Motion Radar (Existing Network Only, Zero Extra Hardware)\n\n"
                    "Click Yes to apply across local players/browsers and arm LAN/Router protection.",
                )
            )

        mpv_conf = Path.home() / ".config" / "mpv" / "mpv.conf"
        res = ctrl.execute_one_click_command_dashboard_setup(
            user_approved=approved,
            mpv_conf_path=mpv_conf if approved else None,
        )
        self.show_toast(res["summary"], color=self.palette.accent_jade)
        steps_txt = "\n".join(res.get("steps_completed", []))
        router_step = (
            res.get("router_qos_plan", {})
            .get("daily_router_reset_schedule", {})
            .get("router_ui_schedule_step", "Advanced -> System -> Reboot -> 00:30 Every Day")
        )
        self._copy_text(f"{res['summary']}\n\n{steps_txt}\n\nRouter Daily Reset Step: {router_step}")
        if getattr(self, "_show_startup_popups", True):
            messagebox.showinfo(
                "Smart Stream, Buffer & Router Shield Active",
                f"{res['summary']}\n\n"
                f"{steps_txt}\n\n"
                f"TP-Link Archer AX55 Daily 12:30 AM Reset Setting:\n{router_step}\n\n"
                "(Summary & Router checklist copied to clipboard!)",
            )
        return res


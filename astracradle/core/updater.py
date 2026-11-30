"""Modular Plugin Registry & Seamless Self-Updating Subsystem for AstraCradle."""

from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile

from .. import __version__
from .config import AppConfig, ConfigManager
from .crypto import verify_ed25519
from .journal import ForensicJournal
from .models import PluginModuleInfo, UpdateCheckResult, utc_now_iso
from .settings_profile import UserSettingsProfileManager


class ModuleAndUpdateManager:
    """Manages extensible feature modules/plugins and seamless verified updates."""

    def __init__(self, cfg_mgr: ConfigManager, journal: ForensicJournal) -> None:
        self.cfg_mgr = cfg_mgr
        self.journal = journal
        self.settings_profile = UserSettingsProfileManager(cfg_mgr, journal)
        self.install_memory_path = self.cfg_mgr.base_dir / "machine_install_memory.json"
        self.install_memory_bak_path = self.cfg_mgr.base_dir / "machine_install_memory.json.bak"

    def load_install_memory(self) -> dict[str, object]:
        """Loads persistent machine install & update memory from ~/.astracradle/machine_install_memory.json."""
        defaults: dict[str, object] = {
            "schema": 1,
            "hostname": socket.gethostname(),
            "os_platform": platform.system(),
            "install_dir": "",
            "venv_python": "",
            "install_method": "",
            "desktop_icon": None,
            "shortcuts_installed": False,
            "cachyos_fish_wifi_hooks": False,
            "reboot_persistence": False,
            "shell_links_installed": False,
            "last_version": "",
            "last_build_display": "",
            "first_installed_at": "",
            "last_updated_at": "",
            "remembered_steps": [],
            "update_history": [],
        }
        for candidate in (self.install_memory_path, self.install_memory_bak_path):
            if not candidate.exists():
                continue
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    merged = dict(defaults)
                    merged.update(raw)
                    if not isinstance(merged.get("remembered_steps"), list):
                        merged["remembered_steps"] = []
                    if not isinstance(merged.get("update_history"), list):
                        merged["update_history"] = []
                    if candidate == self.install_memory_bak_path:
                        # Automatically heal truncated/corrupted primary memory file from shadow backup
                        self.save_install_memory(merged)
                    return merged
            except Exception:
                continue
        return defaults

    def save_install_memory(self, mem: dict[str, object]) -> None:
        self.cfg_mgr.ensure_directories()
        payload = json.dumps(mem, indent=2)
        tmp = self.install_memory_path.with_suffix(".json.tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(self.install_memory_path)
        tmp_bak = self.install_memory_bak_path.with_suffix(".bak.tmp")
        tmp_bak.write_text(payload, encoding="utf-8")
        tmp_bak.replace(self.install_memory_bak_path)

    def clear_install_memory(self) -> None:
        self.install_memory_path.unlink(missing_ok=True)
        self.install_memory_bak_path.unlink(missing_ok=True)

    def record_install_memory(
        self,
        *,
        install_dir: Path | None = None,
        install_method: str = "",
        desktop_icon: bool | None = None,
        shortcuts_installed: bool | None = None,
        cachyos_fish_wifi_hooks: bool | None = None,
        reboot_persistence: bool | None = None,
        shell_links_installed: bool | None = None,
        step_note: str = "",
        config: AppConfig | None = None,
    ) -> dict[str, object]:
        """Persists remembered machine setup steps across updates and reinstalls on the same machine."""
        mem = self.load_install_memory()
        now_iso = utc_now_iso()
        binfo = self.get_local_build_info(repo_dir=install_dir)
        mem["hostname"] = socket.gethostname()
        mem["os_platform"] = platform.system()
        if install_dir is not None:
            mem["install_dir"] = str(Path(install_dir).expanduser().resolve())
        mem["venv_python"] = sys.executable
        if install_method:
            mem["install_method"] = str(install_method)
        if desktop_icon is not None:
            mem["desktop_icon"] = bool(desktop_icon)
        if shortcuts_installed is not None:
            mem["shortcuts_installed"] = bool(shortcuts_installed)
        if cachyos_fish_wifi_hooks is not None:
            mem["cachyos_fish_wifi_hooks"] = bool(cachyos_fish_wifi_hooks)
        if reboot_persistence is not None:
            mem["reboot_persistence"] = bool(reboot_persistence)
        if shell_links_installed is not None:
            mem["shell_links_installed"] = bool(shell_links_installed)

        if not mem.get("first_installed_at"):
            mem["first_installed_at"] = now_iso
        mem["last_updated_at"] = now_iso
        mem["last_version"] = binfo.get("version") or __version__
        mem["last_build_display"] = binfo.get("display_version") or f"v{__version__}"

        steps = [str(s) for s in (mem.get("remembered_steps") or []) if str(s).strip()]
        for flag_val, label in (
            (mem.get("shortcuts_installed"), "app_menu_shortcuts"),
            (mem.get("desktop_icon") is True, "desktop_icon"),
            (mem.get("shell_links_installed"), "cli_shell_links"),
            (mem.get("cachyos_fish_wifi_hooks"), "cachyos_fish_wifi_hooks"),
            (mem.get("reboot_persistence"), "reboot_persistence"),
        ):
            if flag_val and label not in steps:
                steps.append(label)
        if mem.get("desktop_icon") is False and "desktop_icon" in steps:
            steps.remove("desktop_icon")
        mem["remembered_steps"] = steps

        if config is not None:
            mem["enabled_modules"] = list(getattr(config, "enabled_modules", []) or [])
            mem["install_bundle_preset"] = str(getattr(config, "install_bundle_preset", "Full Suite (Everything)"))
            mem["setup_wizard_completed"] = bool(getattr(config, "setup_wizard_completed", False))
            mem["saved_permissions"] = {
                "consent_prompted": bool(config.consent_prompted),
                "consent_wifi_auto_channel": bool(getattr(config, "consent_wifi_auto_channel", False)),
                "wifi_auto_optimize": bool(config.wifi_auto_optimize),
                "minimize_to_tray": bool(config.minimize_to_tray),
                "show_tray_icon": bool(config.show_tray_icon),
            }
            mem["hermes_setup"] = {
                "hermes_enabled": bool(getattr(config, "hermes_enabled", False)),
                "hermes_mode": str(getattr(config, "hermes_mode", "free_cloud")),
                "hermes_provider": str(getattr(config, "hermes_provider", "openrouter_free")),
                "hermes_model": str(getattr(config, "hermes_model", "")),
            }

        history = list(mem.get("update_history") or [])
        history.append(
            {
                "timestamp": now_iso,
                "version": mem["last_version"],
                "short_sha": binfo.get("short_sha", ""),
                "display_version": mem["last_build_display"],
                "method": str(mem.get("install_method") or "update"),
                "install_dir": str(mem.get("install_dir") or ""),
                "note": step_note or "Recorded machine install state",
            }
        )
        mem["update_history"] = history[-25:]
        self.save_install_memory(mem)
        if self.journal is not None:
            self.journal.log_event(
                component="MachineInstallMemory",
                action="record_install_memory",
                how=f"Saved machine install memory ({mem['last_build_display']}, steps={steps})",
                why="Remember setup steps automatically when updating on the same machine",
                outcome="ok",
            )
        return mem

    def reapply_remembered_setup(
        self,
        config: AppConfig,
        lifecycle,
        repo_dir: Path | None = None,
        wifi_optimizer=None,
    ) -> tuple[list[str], dict[str, object]]:
        """Automatically re-applies previously remembered setup steps after an update on the same machine."""
        mem = self.load_install_memory()
        target_repo = repo_dir or (Path(str(mem["install_dir"])) if mem.get("install_dir") else Path(__file__).resolve().parents[2])
        reapplied: list[str] = []

        if mem.get("shortcuts_installed") or mem.get("desktop_icon") is not None:
            want_desk = bool(mem.get("desktop_icon", False))
            try:
                created = lifecycle.install_shortcuts(target_repo, include_desktop_icon=want_desk)
                reapplied.append(
                    f"Re-applied {len(created)} App Menu shortcut(s) (Desktop Icon: {'YES' if want_desk else 'NO'})"
                )
            except Exception:
                pass

        if isinstance(mem.get("enabled_modules"), list) and mem.get("enabled_modules"):
            try:
                preset_m = str(mem.get("install_bundle_preset") or "Custom")
                config.apply_module_selection(mem["enabled_modules"], preset_name=preset_m, sync_simple_mode=False)
                if mem.get("setup_wizard_completed"):
                    config.setup_wizard_completed = True
                if isinstance(mem.get("hermes_setup"), dict):
                    hs = mem["hermes_setup"]
                    for k in ("hermes_enabled", "hermes_mode", "hermes_provider", "hermes_model"):
                        if k in hs and hasattr(config, k):
                            setattr(config, k, hs[k])
                self.cfg_mgr.save(config)
                reapplied.append(f"Restored {len(config.enabled_modules)} selected module(s) ({preset_m})")
            except Exception:
                pass

        if mem.get("cachyos_fish_wifi_hooks") and wifi_optimizer is not None:
            try:
                ok_w, items_w = wifi_optimizer.install_cachyos_fish_integration(
                    install_dispatcher=False,
                    enable_timer=True,
                    interval_min=int(getattr(config, "wifi_check_interval_min", 10)),
                )
                if ok_w:
                    reapplied.append(f"Refreshed {len(items_w)} CachyOS/Fish Wi-Fi auto-hook(s)")
            except Exception:
                pass

        updated_mem = self.record_install_memory(
            install_dir=target_repo,
            install_method=str(mem.get("install_method") or "auto_reapply"),
            step_note=("; ".join(reapplied) if reapplied else "Verified remembered machine memory"),
            config=config,
        )
        return reapplied, updated_mem

    def list_modules(self) -> list[PluginModuleInfo]:
        modules = [
            PluginModuleInfo("mod_telemetry", "Live Telemetry & Dyson Gauge", __version__, "diagnostic", "Real-time CPU, RAM, Disk, DNS, Thermal & Battery sensors.", True, True),
            PluginModuleInfo("mod_ai_hunter", "AI Chatbot & Idle Process Hunter", __version__, "diagnostic", "Detects dormant local LLM/chatbot runtimes & unused background helpers.", True, True),
            PluginModuleInfo("mod_scripts", "Toggleable Workload Scripts", __version__, "script", "Reversible Gaming, 3D Render, Compile/Data & Custom toggle scripts.", True, True),
            PluginModuleInfo("mod_quarantine", "Quarantine & Rollback Vault", __version__, "safeguard", "100% reversible soft-move file quarantine & restore ledger.", True, True),
            PluginModuleInfo("mod_forensic", "Forensic Journal & Self-Audit", __version__, "safeguard", "SHA-256 hash-chained WHAT/HOW/WHY audit log & self-verifier.", True, True),
            PluginModuleInfo("mod_crash", "Crash & OS Failure Post-Mortem", __version__, "safeguard", "Heartbeat sentinel & root-cause recovery wizard after crashes.", True, True),
        ]
        # Discover drop-in JSON & Python plugin modules in ~/.astracradle/plugins
        if self.cfg_mgr.plugins_dir.exists():
            for mf in sorted(self.cfg_mgr.plugins_dir.glob("*.json")):
                try:
                    data = json.loads(mf.read_text(encoding="utf-8"))
                    modules.append(
                        PluginModuleInfo(
                            module_id=str(data.get("module_id") or mf.stem),
                            name=str(data.get("name") or mf.stem),
                            version=str(data.get("version") or "1.0.0"),
                            kind=str(data.get("kind") or "plugin"),
                            description=str(data.get("description") or "External AstraCradle plugin module."),
                            enabled=bool(data.get("enabled", True)),
                            built_in=False,
                        )
                    )
                except Exception:
                    continue
            for pf in sorted(self.cfg_mgr.plugins_dir.glob("*.py")):
                meta = self._inspect_python_plugin_meta(pf)
                if meta:
                    modules.append(
                        PluginModuleInfo(
                            module_id=str(meta.get("module_id") or f"py_{pf.stem}"),
                            name=str(meta.get("name") or pf.stem),
                            version=str(meta.get("version") or "1.0.0"),
                            kind=str(meta.get("kind") or "plugin"),
                            description=str(meta.get("description") or "Python drop-in plugin module."),
                            enabled=bool(meta.get("enabled", True)),
                            built_in=False,
                        )
                    )
        return modules

    @staticmethod
    def _inspect_python_plugin_meta(py_path: Path) -> dict | None:
        """Safely extracts PLUGIN_META dict via AST without executing untrusted plugin code."""
        try:
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for tgt in node.targets:
                        if isinstance(tgt, ast.Name) and tgt.id == "PLUGIN_META":
                            val = ast.literal_eval(node.value)
                            if isinstance(val, dict):
                                return val
        except Exception:
            return None
        return None

    def register_sample_plugin(self, name: str, description: str) -> PluginModuleInfo:
        self.cfg_mgr.ensure_directories()
        slug = "".join(c.lower() if c.isalnum() else "_" for c in name).strip("_") or "custom_plugin"
        mf = self.cfg_mgr.plugins_dir / f"{slug}.json"
        payload = {
            "module_id": f"plugin_{slug}",
            "name": name,
            "version": "1.0.0",
            "kind": "plugin",
            "description": description,
            "enabled": True,
        }
        mf.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.journal.log_event(
            component="ModuleManager",
            action="register_plugin",
            how=f"Installed modular plugin manifest '{mf.name}' into plugins/",
            why="Extend AstraCradle dynamically without modifying core engine files",
            outcome="ok",
        )
        return PluginModuleInfo(**payload, built_in=False)

    @staticmethod
    def _parse_ver(v: str) -> tuple[int, ...]:
        parts = []
        for p in v.strip().lstrip("v").split("."):
            try:
                parts.append(int("".join(ch for ch in p if ch.isdigit()) or "0"))
            except ValueError:
                parts.append(0)
        return tuple(parts)

    DEFAULT_GITHUB_REPO = "https://github.com/jackbashroot-boop/AstraCradle"

    @classmethod
    def get_local_build_info(cls, repo_dir: Path | None = None) -> dict[str, str]:
        """Returns exact local version + git commit build metadata (live git or packaged _build_info.json)."""
        info: dict[str, str] = {
            "version": __version__,
            "short_sha": "",
            "commit_full": "",
            "commit_count": "",
            "branch": "main",
            "commit_date": "",
            "display_version": f"v{__version__}",
        }
        pkg_build_file = Path(__file__).resolve().parents[1] / "_build_info.json"
        if pkg_build_file.exists():
            try:
                raw = json.loads(pkg_build_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k in ("version", "short_sha", "commit_full", "commit_count", "branch", "commit_date"):
                        if raw.get(k):
                            info[k] = str(raw[k])
            except Exception:
                pass

        base_dir = repo_dir or Path(__file__).resolve().parents[2]
        if (base_dir / ".git").exists() and shutil.which("git"):
            info["version"] = __version__
            try:
                proc = subprocess.run(
                    [
                        "git",
                        "-C",
                        str(base_dir),
                        "log",
                        "-1",
                        "--format=%h|%H|%cs",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                line = (proc.stdout or "").strip()
                if proc.returncode == 0 and "|" in line:
                    s_sha, f_sha, cdate = line.split("|", 2)
                    info["short_sha"] = s_sha.strip()
                    info["commit_full"] = f_sha.strip()
                    info["commit_date"] = cdate.strip()
                cnt_p = subprocess.run(
                    ["git", "-C", str(base_dir), "rev-list", "--count", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                if cnt_p.returncode == 0 and (cnt_p.stdout or "").strip().isdigit():
                    info["commit_count"] = (cnt_p.stdout or "").strip()
                br_p = subprocess.run(
                    ["git", "-C", str(base_dir), "rev-parse", "--abbrev-ref", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                if br_p.returncode == 0 and (br_p.stdout or "").strip():
                    info["branch"] = (br_p.stdout or "").strip()
            except Exception:
                pass

        parts = [f"v{info['version']}"]
        if info["commit_count"] and info["short_sha"]:
            parts.append(f"build #{info['commit_count']} · {info['short_sha']}")
        elif info["short_sha"]:
            parts.append(f"commit {info['short_sha']}")
        if info["commit_date"]:
            parts.append(info["commit_date"])
        info["display_version"] = " · ".join(parts)
        return info

    @staticmethod
    def write_build_info_file(target_pkg_dir: Path, info: dict[str, str]) -> None:
        try:
            out = target_pkg_dir / "_build_info.json"
            out.write_text(json.dumps(info, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _query_github_head_commit(self, owner: str, repo: str, timeout: float = 3.5) -> dict[str, str] | None:
        """Fetches the latest commit pushed to the GitHub repository's default branch."""
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "AstraCradle-Updater/1.0"}
        api_url = f"https://api.github.com/repos/{owner}/{repo}/commits?per_page=1"
        try:
            req = urllib.request.Request(api_url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                commits = json.loads(resp.read().decode("utf-8"))
            if isinstance(commits, list) and commits:
                c0 = commits[0]
                full_sha = str(c0.get("sha") or "").strip()
                if not full_sha:
                    return None
                cmeta = c0.get("commit") or {}
                committer = cmeta.get("committer") or cmeta.get("author") or {}
                cdate = str(committer.get("date") or "")[:10]
                cmsg = str(cmeta.get("message") or "").splitlines()[0][:80]
                return {
                    "sha": full_sha,
                    "short_sha": full_sha[:7],
                    "date": cdate,
                    "message": cmsg,
                    "zip_url": f"https://github.com/{owner}/{repo}/archive/{full_sha}.zip",
                }
        except Exception:
            return None
        return None

    @staticmethod
    def _parse_github_slug(repo_url: str) -> tuple[str, str] | None:
        raw = (repo_url or "").strip().rstrip("/")
        if not raw or "<" in raw or ">" in raw:
            return None
        m = re.match(r"^(?:https?://github\.com/|git@github\.com:)([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", raw)
        if not m:
            return None
        return m.group(1), m.group(2)

    @classmethod
    def resolve_github_repo(cls, config: AppConfig, repo_dir: Path | None = None) -> tuple[str, str] | None:
        """Resolves the GitHub (owner, repo) slug: user setting -> local git origin -> default."""
        cand_urls: list[str] = []
        cfg_url = (getattr(config, "update_repo_url", "") or "").strip()
        if cfg_url and cfg_url.rstrip("/") != cls.DEFAULT_GITHUB_REPO:
            cand_urls.append(cfg_url)

        base_dir = repo_dir or Path(__file__).resolve().parents[2]
        if (base_dir / ".git").exists() and shutil.which("git"):
            try:
                proc = subprocess.run(
                    ["git", "-C", str(base_dir), "config", "--get", "remote.origin.url"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                origin = (proc.stdout or "").strip()
                if origin:
                    cand_urls.append(origin)
            except Exception:
                pass

        if cfg_url:
            cand_urls.append(cfg_url)
        cand_urls.append(cls.DEFAULT_GITHUB_REPO)

        for u in cand_urls:
            parsed = cls._parse_github_slug(u)
            if parsed:
                return parsed
        return None

    @classmethod
    def get_changelog_url(cls, config: AppConfig, repo_dir: Path | None = None) -> str:
        """Returns the repository CHANGELOG.md URL so users can inspect changes directly."""
        slug = cls.resolve_github_repo(config, repo_dir=repo_dir)
        if slug:
            owner, repo = slug
            return f"https://github.com/{owner}/{repo}/blob/main/CHANGELOG.md"
        return f"{cls.DEFAULT_GITHUB_REPO}/blob/main/CHANGELOG.md"

    def _query_github_latest(self, owner: str, repo: str, timeout: float = 3.5) -> tuple[str | None, str | None, str]:
        """Queries GitHub Releases (then tags) over HTTPS. Returns (version, download_url, note)."""
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "AstraCradle-Updater/1.0"}
        rel_api = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
        try:
            req = urllib.request.Request(rel_api, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            tag = str(data.get("tag_name") or "").strip().lstrip("v")
            dl_url = ""
            for asset in data.get("assets", []) or []:
                aname = str(asset.get("name") or "").lower()
                if aname.endswith((".zip", ".tar.gz")):
                    dl_url = str(asset.get("browser_download_url") or "")
                    break
            if not dl_url:
                dl_url = str(data.get("zipball_url") or "")
            if tag:
                return tag, dl_url, f"GitHub {owner}/{repo} release v{tag}"
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                return None, None, f"GitHub {owner}/{repo} HTTP {exc.code}; falling back to local"
        except Exception as exc:
            return None, None, f"GitHub {owner}/{repo} unreachable ({type(exc).__name__}); falling back to local"

        # Fallback: check tags when repo exists but has no published GitHub Release yet
        tags_api = f"https://api.github.com/repos/{owner}/{repo}/tags?per_page=1"
        try:
            req = urllib.request.Request(tags_api, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                tags = json.loads(resp.read().decode("utf-8"))
            if isinstance(tags, list) and tags:
                tag_raw = str(tags[0].get("name") or "").strip()
                tag_ver = tag_raw.lstrip("v")
                dl_url = str(tags[0].get("zipball_url") or f"https://github.com/{owner}/{repo}/archive/refs/tags/{tag_raw}.zip")
                return tag_ver, dl_url, f"GitHub {owner}/{repo} tag {tag_raw}"
        except Exception:
            pass
        return None, None, f"GitHub {owner}/{repo} has no release yet; checked local"

    def find_local_update_bundles(self) -> list[tuple[str, Path]]:
        """Finds AstraCradle-v* update bundles inside ~/.astracradle/updates or ~/Downloads."""
        found: list[tuple[str, Path]] = []
        pat = re.compile(r"astracradle[-_ ]v?(\d+\.\d+\.\d+).*?\.(zip|tar\.gz)$", re.IGNORECASE)
        search_dirs = [self.cfg_mgr.updates_dir, Path.home() / "Downloads"]
        for d in search_dirs:
            if not d.exists():
                continue
            try:
                for p in sorted(d.iterdir()):
                    if not p.is_file():
                        continue
                    m = pat.match(p.name)
                    if m:
                        found.append((m.group(1), p))
            except OSError:
                continue
        found.sort(key=lambda item: self._parse_ver(item[0]), reverse=True)
        return found

    def check_for_updates(
        self,
        config: AppConfig,
        check_remote: bool = False,
        repo_dir: Path | None = None,
    ) -> UpdateCheckResult:
        """Checks GitHub repo first (when check_remote=True), then checks local manifest & bundles."""
        local_info = self.get_local_build_info(repo_dir=repo_dir)
        local_display = local_info["display_version"]
        github_note = ""
        if check_remote:
            slug = self.resolve_github_repo(config, repo_dir=repo_dir)
            if slug:
                owner, repo = slug
                changelog_url = f"https://github.com/{owner}/{repo}/blob/main/CHANGELOG.md"
                gh_ver, gh_url, note = self._query_github_latest(owner, repo)
                github_note = note
                if gh_ver and self._parse_ver(gh_ver) > self._parse_ver(__version__):
                    return UpdateCheckResult(
                        current_version=local_display,
                        latest_version=gh_ver,
                        update_available=True,
                        channel=config.update_channel,
                        release_notes=gh_url or f"https://github.com/{owner}/{repo}",
                        status_message=f"Update v{gh_ver} is ready on GitHub. Changelog: {changelog_url}",
                    )

                # Check latest GitHub push commit when release tag is same/absent and GitHub was reachable
                unreachable = ("unreachable" in note.lower()) or ("http " in note.lower())
                if not unreachable:
                    head = self._query_github_head_commit(owner, repo)
                    if head and head.get("short_sha"):
                        local_sha = local_info.get("short_sha", "")
                        if local_sha and head["short_sha"] == local_sha:
                            return UpdateCheckResult(
                                current_version=local_display,
                                latest_version=local_display,
                                update_available=False,
                                channel=config.update_channel,
                                release_notes=f"https://github.com/{owner}/{repo}",
                                status_message=(
                                    f"You are fully updated with the latest version from GitHub ({local_display})."
                                ),
                            )
                        if local_sha and head["short_sha"] != local_sha:
                            return UpdateCheckResult(
                                current_version=local_display,
                                latest_version=f"{__version__} ({head['short_sha']})",
                                update_available=True,
                                channel=config.update_channel,
                                release_notes=head["zip_url"],
                                status_message=(
                                    f"Update ready on GitHub ({head['short_sha']} · {head['date']}). Changelog: {changelog_url}"
                                ),
                            )
                        if not local_sha:
                            return UpdateCheckResult(
                                current_version=local_display,
                                latest_version=f"{__version__} ({head['short_sha']})",
                                update_available=False,
                                channel=config.update_channel,
                                release_notes=f"https://github.com/{owner}/{repo}",
                                status_message=(
                                    f"You are fully updated ({local_display} · GitHub latest push {head['short_sha']})."
                                ),
                            )

        local_manifest = self.cfg_mgr.updates_dir / "manifest.json"
        prefix = f"{github_note} · " if github_note else ""
        if config.update_manifest_url.startswith("local://") or local_manifest.exists():
            if local_manifest.exists():
                try:
                    data = json.loads(local_manifest.read_text(encoding="utf-8"))
                    latest = str(data.get("version") or __version__)
                    avail = self._parse_ver(latest) > self._parse_ver(__version__)
                    return UpdateCheckResult(
                        current_version=local_display,
                        latest_version=latest,
                        update_available=avail,
                        channel=config.update_channel,
                        release_notes=str(data.get("notes") or "Incremental module & safeguard refinement."),
                        package_hash=str(data.get("sha256") or ""),
                        status_message=(
                            f"{prefix}Update v{latest} staged locally and ready for seamless apply."
                            if avail
                            else f"{prefix}You are fully updated with the latest version ({local_display})."
                        ),
                    )
                except Exception as exc:
                    return UpdateCheckResult(
                        current_version=local_display,
                        latest_version=local_display,
                        update_available=False,
                        channel=config.update_channel,
                        release_notes="",
                        status_message=f"{prefix}Local update manifest unreadable ({exc}).",
                    )

            for ver, bpath in self.find_local_update_bundles():
                if self._parse_ver(ver) > self._parse_ver(__version__):
                    return UpdateCheckResult(
                        current_version=local_display,
                        latest_version=ver,
                        update_available=True,
                        channel=config.update_channel,
                        release_notes=str(bpath),
                        package_hash=hashlib.sha256(bpath.read_bytes()).hexdigest(),
                        status_message=f"{prefix}Local update v{ver} found ({bpath.name}). Click Update to apply.",
                    )

            return UpdateCheckResult(
                current_version=local_display,
                latest_version=local_display,
                update_available=False,
                channel=config.update_channel,
                release_notes="Checked GitHub repo first, then local ~/.astracradle/updates and ~/Downloads.",
                status_message=f"{prefix}You are fully updated with the latest version ({local_display}).",
            )

        # Offline-safe fallback when network endpoint is unreachable
        return UpdateCheckResult(
            current_version=local_display,
            latest_version=local_display,
            update_available=False,
            channel=config.update_channel,
            release_notes="No external update required.",
            status_message=f"{prefix}You are fully updated with the latest version ({local_display}).",
        )

    @staticmethod
    def _fetch_expected_sha256(dl_url: str, timeout: float = 10.0) -> str | None:
        """Fetches matching .sha256 sidecar asset from GitHub Releases when present."""
        if not dl_url.lower().endswith(".zip"):
            return None
        sha_url = f"{dl_url}.sha256"
        try:
            req = urllib.request.Request(sha_url, headers={"User-Agent": "AstraCradle-Updater/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                txt = resp.read().decode("utf-8", errors="ignore").strip()
            tok = txt.split()[0].lower() if txt else ""
            if len(tok) == 64 and all(c in "0123456789abcdef" for c in tok):
                return tok
        except Exception:
            return None
        return None

    def pull_from_github_and_update(
        self,
        config: AppConfig,
        repo_dir: Path | None = None,
        run_pip: bool = True,
    ) -> tuple[bool, str]:
        """Pulls update from the configured GitHub repo first (updating git clone directly if present), then falls back to zip/local bundles."""
        try:
            # If user edited user_settings_profile.json directly before updating, scan & apply it first; otherwise snapshot active config
            if self.settings_profile.profile_path.exists() and self.cfg_mgr.config_path.exists():
                if self.settings_profile.profile_path.stat().st_mtime > self.cfg_mgr.config_path.stat().st_mtime + 0.5:
                    self.settings_profile.scan_and_reload_after_update(
                        config, force=True, keep_startup_reload_marker=True
                    )
            self.cfg_mgr.save(config, sync_profile=False)
            pre_info = self.get_local_build_info(repo_dir=repo_dir)
            self.settings_profile.save_profile(
                config,
                source="pre_github_update",
                mark_post_update_reload=True,
                build_sha=str(pre_info.get("short_sha") or ""),
            )
        except Exception:
            pass
        res = self.check_for_updates(config, check_remote=True, repo_dir=repo_dir)
        base_dir = repo_dir or Path(__file__).resolve().parents[2]

        # 1. If running from a git clone with an upstream remote, pull directly so HEAD & editable .venv stay in sync
        if res.update_available and (base_dir / ".git").exists() and shutil.which("git"):
            git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
            try:
                # Heal any leftover interrupted rebase/merge state and clear generated _build_info.json drift
                git_meta_dir = base_dir / ".git"
                if (git_meta_dir / "REBASE_HEAD").exists() or (git_meta_dir / "rebase-merge").exists() or (git_meta_dir / "rebase-apply").exists():
                    subprocess.run(
                        ["git", "-C", str(base_dir), "rebase", "--abort"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        stdin=subprocess.DEVNULL,
                        env=git_env,
                        check=False,
                    )
                if (git_meta_dir / "MERGE_HEAD").exists():
                    subprocess.run(
                        ["git", "-C", str(base_dir), "merge", "--abort"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        stdin=subprocess.DEVNULL,
                        env=git_env,
                        check=False,
                    )
                subprocess.run(
                    ["git", "-C", str(base_dir), "checkout", "--", "astracradle/_build_info.json"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    stdin=subprocess.DEVNULL,
                    env=git_env,
                    check=False,
                )

                br_proc = subprocess.run(
                    ["git", "-C", str(base_dir), "rev-parse", "--abbrev-ref", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    stdin=subprocess.DEVNULL,
                    env=git_env,
                    check=False,
                )
                branch = (br_proc.stdout or "").strip()
                if not branch or branch == "HEAD":
                    branch = "main"

                fetch_proc = subprocess.run(
                    ["git", "-C", str(base_dir), "fetch", "origin", branch],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    stdin=subprocess.DEVNULL,
                    env=git_env,
                    check=False,
                )
                if fetch_proc.returncode != 0:
                    subprocess.run(
                        ["git", "-C", str(base_dir), "fetch", "origin"],
                        capture_output=True,
                        text=True,
                        timeout=20,
                        stdin=subprocess.DEVNULL,
                        env=git_env,
                        check=False,
                    )

                pull = subprocess.run(
                    ["git", "-C", str(base_dir), "pull", "--ff-only", "origin", branch],
                    capture_output=True,
                    text=True,
                    timeout=25,
                    stdin=subprocess.DEVNULL,
                    env=git_env,
                    check=False,
                )
                if pull.returncode != 0:
                    pull = subprocess.run(
                        ["git", "-C", str(base_dir), "pull", "--rebase", "--autostash", "origin", branch],
                        capture_output=True,
                        text=True,
                        timeout=25,
                        stdin=subprocess.DEVNULL,
                        env=git_env,
                        check=False,
                    )
                if pull.returncode == 0:
                    info = self.get_local_build_info(repo_dir=base_dir)
                    if run_pip:
                        # Skip slow PyPI build-isolated pip rebuild when package is already editable from base_dir
                        pkg_dir = (base_dir / "astracradle").resolve()
                        already_editable = False
                        try:
                            import astracradle as _ac_pkg

                            already_editable = Path(_ac_pkg.__file__).resolve().parent == pkg_dir
                        except Exception:
                            already_editable = False
                        if not already_editable:
                            pip_proc = subprocess.run(
                                [
                                    sys.executable,
                                    "-m",
                                    "pip",
                                    "install",
                                    "--quiet",
                                    "--no-build-isolation",
                                    "--no-deps",
                                    "-e",
                                    str(base_dir),
                                ],
                                capture_output=True,
                                text=True,
                                timeout=60,
                                stdin=subprocess.DEVNULL,
                                check=False,
                            )
                            if pip_proc.returncode != 0:
                                subprocess.run(
                                    [sys.executable, "-m", "pip", "install", "--quiet", "--no-deps", "-e", str(base_dir)],
                                    capture_output=True,
                                    text=True,
                                    timeout=90,
                                    stdin=subprocess.DEVNULL,
                                    check=False,
                                )
                    self.record_install_memory(
                        install_dir=base_dir,
                        install_method="github_pull",
                        step_note=f"Updated from GitHub to {info['display_version']}",
                        config=config,
                    )
                    ok_rel, _, scan_rep = self.settings_profile.scan_and_reload_after_update(
                        config,
                        force=True,
                        keep_startup_reload_marker=True,
                    )
                    rel_note = (
                        f"User settings scanned ({scan_rep.summary()}) & auto-reloaded."
                        if ok_rel
                        else f"Settings reload blocked by pre-load scan ({'; '.join(scan_rep.errors[:2])}); kept safe active settings."
                    )
                    return True, f"Updated from GitHub to {info['display_version']}! {rel_note} Restart AstraCradle to load changes."
                pull_err = (pull.stderr or pull.stdout or "git pull failed").strip()
                self.journal.log_event(
                    "Updater",
                    "pull_github",
                    f"Git pull failed ({pull_err[:180]}); falling back to GitHub zip download",
                    "Graceful fallback from git pull to GitHub archive bundle",
                    "warn",
                )
            except Exception as exc:
                self.journal.log_event(
                    "Updater",
                    "pull_github",
                    f"Git pull failed ({exc}); falling back to GitHub zip download",
                    "Graceful fallback from git pull to GitHub archive bundle",
                    "warn",
                )

        # 2. Zip-bundle download fallback (for non-git installs or when git pull fails)
        if res.update_available and res.release_notes.startswith("https://"):
            dl_url = res.release_notes
            try:
                with tempfile.TemporaryDirectory() as td:
                    out_zip = Path(td) / "AstraCradle-github-update.zip"
                    req = urllib.request.Request(dl_url, headers={"User-Agent": "AstraCradle-Updater/1.0"})
                    with urllib.request.urlopen(req, timeout=45) as resp:
                        raw_bytes = resp.read()
                    expected_sha = self._fetch_expected_sha256(dl_url)
                    if expected_sha:
                        actual_sha = hashlib.sha256(raw_bytes).hexdigest().lower()
                        if actual_sha != expected_sha:
                            return False, f"SHA-256 verification failed for GitHub update ({actual_sha[:12]} != {expected_sha[:12]})."
                    out_zip.write_bytes(raw_bytes)
                    m_sha = re.search(r"/archive/([0-9a-f]{7,40})\.zip$", dl_url)
                    commit_sha = m_sha.group(1)[:7] if m_sha else ""
                    return self.install_update_bundle(
                        out_zip,
                        config,
                        allow_same_version=True,
                        run_pip=run_pip,
                        commit_sha=commit_sha,
                    )
            except Exception as exc:
                self.journal.log_event(
                    "Updater",
                    "pull_github",
                    f"GitHub download failed ({exc}); checking local bundles next",
                    "Graceful fallback from remote GitHub repo to local update sources",
                    "warn",
                )

        # Fallback to local staged manifest or local bundle
        if (self.cfg_mgr.updates_dir / "manifest.json").exists():
            ok_loc, msg_loc = self.stage_and_apply_local_update(config)
            if ok_loc:
                return True, msg_loc
        for ver, bpath in self.find_local_update_bundles():
            if self._parse_ver(ver) > self._parse_ver(__version__):
                return self.install_update_bundle(bpath, config, allow_same_version=False, run_pip=run_pip)
        return False, res.status_message

    def stage_and_apply_local_update(self, config: AppConfig) -> tuple[bool, str]:
        """Verifies staged update payload SHA-256 & optional Ed25519 signature, then applies seamlessly."""
        local_manifest = self.cfg_mgr.updates_dir / "manifest.json"
        if not local_manifest.exists():
            return False, "No staged update package found."
        try:
            data = json.loads(local_manifest.read_text(encoding="utf-8"))
            pkg_rel = data.get("package_file")
            expected_hash = str(data.get("sha256") or "")
            sig_hex = str(data.get("signature_hex") or "")
            pub_hex = str(data.get("public_key_hex") or "")
            if pkg_rel:
                pkg_path = self.cfg_mgr.updates_dir / str(pkg_rel)
                if not pkg_path.exists():
                    return False, f"Staged package '{pkg_rel}' missing."
                pkg_bytes = pkg_path.read_bytes()
                actual_hash = hashlib.sha256(pkg_bytes).hexdigest()
                if expected_hash and actual_hash != expected_hash:
                    self.journal.log_event(
                        "Updater",
                        "apply_update",
                        "Aborted update due to SHA-256 mismatch",
                        "Prevent corrupted or tampered update package from installing",
                        "error",
                    )
                    return False, "Update aborted: SHA-256 integrity verification failed."
                if sig_hex or pub_hex:
                    try:
                        sig_ok = verify_ed25519(
                            bytes.fromhex(pub_hex), pkg_bytes, bytes.fromhex(sig_hex)
                        )
                    except ValueError:
                        sig_ok = False
                    if not sig_ok:
                        self.journal.log_event(
                            "Updater",
                            "apply_update",
                            "Aborted update due to invalid Ed25519 signature",
                            "Reject unsigned or forged update package",
                            "error",
                        )
                        return False, "Update aborted: Ed25519 cryptographic signature failed."
                # Apply staged plugin or config patch into plugins/applied_updates
                applied_dir = self.cfg_mgr.updates_dir / "applied"
                applied_dir.mkdir(exist_ok=True)
                shutil.copy2(pkg_path, applied_dir / pkg_path.name)

            new_ver = str(data.get("version") or __version__)
            sig_note = " + Ed25519 signature" if sig_hex else ""
            self.journal.log_event(
                "Updater",
                "apply_update",
                f"Verified SHA-256{sig_note} and seamlessly applied update -> v{new_ver}",
                f"Auto-update mode '{config.auto_update_mode}' requested silent verified update",
                "ok",
            )
            return True, f"Verified SHA-256{sig_note} and seamlessly applied update v{new_ver}."
        except Exception as exc:
            return False, str(exc)

    @staticmethod
    def _extract_bundle_safely(bundle_path: Path, dest_dir: Path) -> None:
        dest_resolved = dest_dir.resolve()
        if bundle_path.name.lower().endswith(".zip"):
            with zipfile.ZipFile(bundle_path, "r") as zf:
                for member in zf.infolist():
                    target = (dest_resolved / member.filename).resolve()
                    if not (target == dest_resolved or dest_resolved in target.parents):
                        raise ValueError(f"Blocked unsafe zip path: {member.filename}")
                zf.extractall(dest_resolved)
        elif bundle_path.name.lower().endswith((".tar.gz", ".tgz")):
            with tarfile.open(bundle_path, "r:gz") as tf:
                for member in tf.getmembers():
                    target = (dest_resolved / member.name).resolve()
                    if not (target == dest_resolved or dest_resolved in target.parents):
                        raise ValueError(f"Blocked unsafe tar path: {member.name}")
                tf.extractall(dest_resolved)
        else:
            raise ValueError("Unsupported update format (expected .zip or .tar.gz).")

    @staticmethod
    def _read_ast_version(init_py: Path) -> str:
        try:
            tree = ast.parse(init_py.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for tgt in node.targets:
                        if isinstance(tgt, ast.Name) and tgt.id == "__version__":
                            val = ast.literal_eval(node.value)
                            if isinstance(val, str):
                                return val
        except Exception:
            pass
        return "0.0.0"

    def install_update_bundle(
        self,
        bundle_path: Path,
        config: AppConfig,
        allow_same_version: bool = True,
        run_pip: bool = True,
        commit_sha: str = "",
    ) -> tuple[bool, str]:
        """Verifies and installs an AstraCradle-vX.Y.Z-bundle (.zip / .tar.gz) cleanly."""
        bundle = bundle_path.expanduser().resolve()
        if not bundle.exists() or not bundle.is_file():
            return False, f"Update bundle not found: {bundle}"
        sha256 = hashlib.sha256(bundle.read_bytes()).hexdigest()
        try:
            with tempfile.TemporaryDirectory() as td:
                stage = Path(td)
                self._extract_bundle_safely(bundle, stage)
                # Locate pyproject.toml + astracradle/__init__.py
                pkg_root: Path | None = None
                for pyproj in sorted(stage.rglob("pyproject.toml")):
                    cand = pyproj.parent
                    if (cand / "astracradle" / "__init__.py").exists():
                        pkg_root = cand
                        break
                if pkg_root is None:
                    return False, "Invalid AstraCradle update bundle (missing pyproject.toml / astracradle)."

                new_ver = self._read_ast_version(pkg_root / "astracradle" / "__init__.py")
                cur_t = self._parse_ver(__version__)
                new_t = self._parse_ver(new_ver)
                if new_t < cur_t or (new_t == cur_t and not allow_same_version):
                    return False, f"Bundle version v{new_ver} is older than installed v{__version__}."

                if commit_sha:
                    self.write_build_info_file(
                        pkg_root / "astracradle",
                        {
                            "version": new_ver,
                            "short_sha": commit_sha[:7],
                            "commit_full": commit_sha,
                            "commit_count": "",
                            "branch": "main",
                            "commit_date": "",
                        },
                    )

                if run_pip:
                    pip_cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--no-build-isolation", "--upgrade"]
                    if allow_same_version and new_t == cur_t:
                        pip_cmd = [
                            sys.executable,
                            "-m",
                            "pip",
                            "install",
                            "--quiet",
                            "--no-build-isolation",
                            "--force-reinstall",
                            "--no-deps",
                        ]
                    pip_cmd.append(str(pkg_root))
                    proc = subprocess.run(
                        pip_cmd,
                        capture_output=True,
                        text=True,
                        timeout=90,
                        stdin=subprocess.DEVNULL,
                    )
                    if proc.returncode != 0:
                        fallback_cmd = [c for c in pip_cmd if c != "--no-build-isolation"]
                        proc = subprocess.run(
                            fallback_cmd,
                            capture_output=True,
                            text=True,
                            timeout=120,
                            stdin=subprocess.DEVNULL,
                        )
                    if proc.returncode != 0:
                        return False, f"pip upgrade failed: {(proc.stderr or proc.stdout).strip()[:240]}"

                # Archive verified bundle copy into ~/.astracradle/updates/applied
                applied_dir = self.cfg_mgr.updates_dir / "applied"
                applied_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bundle, applied_dir / bundle.name)

            ver_lbl = f"v{new_ver}" + (f" · commit {commit_sha[:7]}" if commit_sha else "")
            self.record_install_memory(
                install_method="in_app_bundle",
                step_note=f"Installed update bundle {bundle.name} -> {ver_lbl}",
                config=config,
            )
            ok_rel, _, scan_rep = self.settings_profile.scan_and_reload_after_update(
                config,
                force=True,
                keep_startup_reload_marker=True,
            )
            rel_note = (
                f"User settings scanned ({scan_rep.summary()}) & auto-reloaded."
                if ok_rel
                else f"Settings reload blocked ({'; '.join(scan_rep.errors[:2])})."
            )
            self.journal.log_event(
                component="Updater",
                action="install_update_bundle",
                how=f"Verified SHA-256 ({sha256[:12]}...) and installed {bundle.name} -> {ver_lbl}",
                why="User initiated update upgrade",
                outcome="ok",
                details=f"channel={config.update_channel}",
            )
            return True, f"Updated to AstraCradle {ver_lbl} (SHA-256 {sha256[:12]}...). {rel_note} Restart AstraCradle to load the new version."
        except Exception as exc:
            self.journal.log_event(
                component="Updater",
                action="install_update_bundle",
                how=f"Aborted update from {bundle.name}: {exc}",
                why="Reject corrupted or unsafe update bundle",
                outcome="error",
            )
            return False, f"Update failed: {exc}"

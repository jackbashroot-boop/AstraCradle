"""Extracted UI controllers, lazy page registry, Recent-Changes 1-Click Rollback tracker, and Ctrl+K Command Palette."""

from __future__ import annotations

from dataclasses import dataclass
import importlib
import tkinter as tk
from typing import TYPE_CHECKING, Any, Callable

import customtkinter as ctk

if TYPE_CHECKING:
    from .app import AstraCradleApp


@dataclass
class PaletteCommand:
    cmd_id: str
    title: str
    subtitle: str
    category: str
    callback: Callable[[], Any]


class LazyPageRegistry:
    """Defer heavy page module imports & widget builds until first navigation visit."""

    def __init__(self) -> None:
        self._built: set[str] = set()
        self._builders: dict[str, Callable[[], None]] = {}

    def register(self, key: str, builder: Callable[[], None], *, already_built: bool = False) -> None:
        self._builders[key] = builder
        if already_built:
            self._built.add(key)

    def ensure_built(self, key: str) -> bool:
        if key in self._built:
            return False
        builder = self._builders.get(key)
        if builder is not None:
            builder()
            self._built.add(key)
            return True
        return False

    def is_built(self, key: str) -> bool:
        return key in self._built

    @staticmethod
    def import_page_attr(module_rel: str, attr_name: str) -> Any:
        mod = importlib.import_module(f".pages.{module_rel}", package="astracradle.ui")
        return getattr(mod, attr_name)


class RecentChangesTracker:
    """Tracks recent mutating actions so the UI can display a clean 1-click Undo / Rollback banner."""

    def __init__(self, max_items: int = 12) -> None:
        self._items: list[dict[str, Any]] = []
        self._max_items = max(1, int(max_items))

    def record(
        self,
        title: str,
        summary: str,
        *,
        undo_cb: Callable[[], Any] | None = None,
        rollback_entry_id: str = "",
    ) -> dict[str, Any]:
        item = {
            "title": str(title),
            "summary": str(summary),
            "undo_cb": undo_cb,
            "rollback_entry_id": str(rollback_entry_id or ""),
        }
        self._items.insert(0, item)
        del self._items[self._max_items :]
        return item

    def latest(self) -> dict[str, Any] | None:
        return self._items[0] if self._items else None

    def pop_latest(self) -> dict[str, Any] | None:
        return self._items.pop(0) if self._items else None

    def all_items(self) -> list[dict[str, Any]]:
        return list(self._items)


class SessionTimelineTracker:
    """Compact live session timeline of before/after changes, profile switches, and diagnostics."""

    def __init__(self, max_events: int = 80) -> None:
        self._events: list[dict[str, Any]] = []
        self._max_events = max(10, int(max_events))

    def record(
        self,
        category: str,
        title: str,
        *,
        before: str = "",
        after: str = "",
        detail: str = "",
    ) -> dict[str, Any]:
        from datetime import datetime, timezone

        ev = {
            "ts": datetime.now(timezone.utc).strftime("%H:%M:%S UTC"),
            "category": str(category or "system"),
            "title": str(title),
            "before": str(before or ""),
            "after": str(after or ""),
            "detail": str(detail or ""),
        }
        self._events.insert(0, ev)
        del self._events[self._max_events :]
        return ev

    def events(self, limit: int = 40) -> list[dict[str, Any]]:
        return list(self._events[: max(1, int(limit))])


def build_default_palette_commands(app: AstraCradleApp) -> list[PaletteCommand]:
    """Builds searchable static + live dynamic commands for the Ctrl+K Command Palette."""
    cmds: list[PaletteCommand] = [
        PaletteCommand(
            "nav:dashboard",
            "Go to Command Deck",
            "System health overview, telemetry, and 1-click diagnostics",
            "Navigation",
            lambda: app.switch_nav("dashboard"),
        ),
        PaletteCommand(
            "nav:peripherals",
            "Go to Bluetooth & Peripherals",
            "Discover Bluetooth/USB devices, match best drivers & audio profiles",
            "Navigation",
            lambda: app.switch_nav("peripherals"),
        ),
        PaletteCommand(
            "nav:hermes",
            "Go to Stephen AI Agent",
            "Chat with Stephen AI, inspect PC, manage local/cloud models",
            "Navigation",
            lambda: app.switch_nav("hermes"),
        ),
        PaletteCommand(
            "nav:monitoring",
            "Go to Live Monitoring",
            "Real-time CPU, GPU, RAM, network, and thermal charts",
            "Navigation",
            lambda: app.switch_nav("monitoring"),
        ),
        PaletteCommand(
            "nav:wifi",
            "Go to Wi-Fi, Failover & Mesh",
            "Optimize Wi-Fi channels, DNS, failover & mesh links",
            "Navigation",
            lambda: app.switch_nav("wifi"),
        ),
        PaletteCommand(
            "nav:safeguards",
            "Go to Forensic & Crash Vault",
            "Inspect chained forensic logs, crash post-mortems & rollback snapshots",
            "Navigation",
            lambda: app.switch_nav("safeguards"),
        ),
        PaletteCommand(
            "nav:settings",
            "Go to Settings & Packaging",
            "Theme, permissions, shell preference, Tray/Mini-Orb opt-in",
            "Navigation",
            lambda: app.switch_nav("settings"),
        ),
        PaletteCommand(
            "action:bt_integrate",
            "Bluetooth: Discover & Integrate All Natively",
            "Trust devices, connect, apply PipeWire A2DP & save native profiles",
            "Peripherals",
            lambda: (app.switch_nav("peripherals"), app.peripheral_drivers.integrate_device_natively("all")),
        ),
        PaletteCommand(
            "action:deep_scan",
            "Run Deep System Scan",
            "Inspect hardware, processes, thermals, and bottlenecks",
            "Diagnostics",
            lambda: app.on_deep_scan(),
        ),
        PaletteCommand(
            "action:stephen_drawer",
            "Open Stephen AI Quick Drawer",
            "Quick AI chat overlay without switching pages",
            "AI",
            lambda: app.open_ai_assistant_drawer(),
        ),
        PaletteCommand(
            "action:shell_fish",
            "Prefer Fish Shell for Commands",
            "Switch Stephen AI & command execution preference to fish",
            "Shell",
            lambda: app.set_preferred_shell("fish"),
        ),
        PaletteCommand(
            "action:shell_bash",
            "Prefer Bash Shell for Commands",
            "Switch Stephen AI & command execution preference to bash",
            "Shell",
            lambda: app.set_preferred_shell("bash"),
        ),
        PaletteCommand(
            "action:undo_recent",
            "Undo / Rollback Latest Change",
            "Revert the most recent recorded change if available",
            "Safety",
            lambda: app.undo_latest_change(),
        ),
        PaletteCommand(
            "action:chassis_smart_profile",
            "Apply Smart Desktop / Laptop Profile",
            "Auto-detect chassis, AC/battery & gaming peripherals and tune safely",
            "Hardware",
            lambda: app.on_apply_smart_chassis_profile(),
        ),
        PaletteCommand(
            "action:adaptive_mesh_setup",
            "Adaptive Mesh Storage: Scan & Sync Virtual Pool",
            "Unify physical drives non-destructively into ~/.astracradle/mesh_pool",
            "Storage",
            lambda: app.on_sync_adaptive_mesh(),
        ),
        PaletteCommand(
            "action:export_support_bundle",
            "Export Redacted Support & Diagnostics Bundle (.zip)",
            "Save sanitized config, forensic logs, peripheral & storage diagnostics",
            "Diagnostics",
            lambda: app.on_export_support_bundle(),
        ),
        PaletteCommand(
            "action:session_timeline",
            "Open Session Timeline Drawer",
            "Inspect chronological before/after changes made in this session",
            "Safety",
            lambda: app.open_session_timeline_drawer(),
        ),
    ]

    # Dynamic live Bluetooth devices
    try:
        lan_shield = getattr(getattr(app, "peripheral_drivers", None), "lan_tv_shield", None)
        if lan_shield is not None:
            for dev in lan_shield.scan_bluetooth_devices()[:6]:
                mac = str(getattr(dev, "mac", "") or "").strip()
                nm = str(getattr(dev, "name", "") or mac).strip()
                if mac:
                    cmds.append(
                        PaletteCommand(
                            f"bt:{mac}",
                            f"Bluetooth: Integrate {nm}",
                            f"Connect & apply saved PipeWire/PulseAudio profile ({mac})",
                            "Live Devices",
                            lambda m=mac: (app.switch_nav("peripherals"), app.peripheral_drivers.integrate_device_natively(m)),
                        )
                    )
    except Exception:
        pass

    # Dynamic recent Stephen AI sessions
    try:
        hm = getattr(app, "hermes_mgr", None)
        if hm is not None:
            for sess in hm.list_sessions(limit=5):
                sid = str(sess.get("session_id") or "").strip()
                stitle = str(sess.get("title") or sid).strip()
                if sid:
                    cmds.append(
                        PaletteCommand(
                            f"sess:{sid}",
                            f"Stephen Session: {stitle[:44]}",
                            "Jump straight back into this AI session",
                            "AI Sessions",
                            lambda s=sid: app.open_hermes_session(s),
                        )
                    )
    except Exception:
        pass
    return cmds


def eval_inline_math(expr: str) -> str | None:
    """Safely evaluates Raycast-style inline arithmetic (`= 1920*1080` or `256*1024`) via AST."""
    import ast
    import operator

    raw = expr.strip()
    if raw.startswith("="):
        raw = raw[1:].strip()
    if not raw or not any(ch.isdigit() for ch in raw):
        return None
    if not any(op in raw for op in ("+", "-", "*", "/", "%", "**")):
        return None
    ops = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
        ast.Pow: operator.pow,
    }

    def _ev(node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = _ev(node.operand)
            return v if isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            if isinstance(node.op, ast.Pow) and _ev(node.right) > 32:
                raise ValueError("Exponent too large")
            return float(ops[type(node.op)](_ev(node.left), _ev(node.right)))
        raise ValueError("Unsupported expression")

    try:
        tree = ast.parse(raw, mode="eval")
        val = _ev(tree.body)
        if abs(val - round(val)) < 1e-9:
            return f"{int(round(val)):,}"
        return f"{val:,.4f}".rstrip("0").rstrip(".")
    except Exception:
        return None


class ClipboardHistoryTracker:
    """Persistent searchable clipboard & snippet store with password-manager/secret exclusion."""

    _SENSITIVE_MARKERS = ("keepass", "1password", "bitwarden", "lastpass", "gnome-keyring", "pass ")

    def __init__(self, max_items: int = 40) -> None:
        self.max_items = max_items
        self._items: list[dict[str, str]] = []

    def record(self, text: str, *, source_app: str = "") -> bool:
        val = (text or "").strip()
        if not val or len(val) > 4000:
            return False
        low_src = source_app.lower()
        if any(m in low_src for m in self._SENSITIVE_MARKERS):
            return False
        from ..core.support_bundle import redact_sensitive_text

        if redact_sensitive_text(val) != val:
            return False  # Never store API tokens, Bearer secrets, etc.
        self._items = [x for x in self._items if x.get("text") != val]
        self._items.insert(0, {"text": val, "source": source_app or "clipboard"})
        self._items = self._items[: self.max_items]
        return True

    def search(self, query: str = "", limit: int = 8) -> list[dict[str, str]]:
        q = query.strip().lower()
        return [
            x
            for x in self._items
            if not q or q in x.get("text", "").lower() or q in x.get("source", "").lower()
        ][:limit]


class CommandPaletteModal(ctk.CTkToplevel):
    """Searchable Ctrl+K Command Palette modal for fast keyboard navigation & actions."""

    def __init__(self, app: AstraCradleApp) -> None:
        super().__init__(app)
        self.app = app
        p = app.palette
        f = app.fonts
        self.title("AstraCradle Command Palette")
        self.geometry("620x420")
        self.configure(fg_color=p.bg_canvas)
        self.transient(app)
        try:
            self.grab_set()
        except Exception:
            pass

        self._all_cmds = build_default_palette_commands(app)
        self._filtered: list[PaletteCommand] = list(self._all_cmds)
        self._selected_idx = 0

        top = ctk.CTkFrame(self, fg_color=p.bg_card, border_width=1, border_color=p.accent_cyan, corner_radius=12)
        top.pack(fill="both", expand=True, padx=14, pady=14)

        ctk.CTkLabel(
            top,
            text="Command Palette (Ctrl+K) — Type to filter pages, drivers, shells & rollback",
            font=f["small"],
            text_color=p.text_muted,
        ).pack(anchor="w", padx=12, pady=(10, 4))

        self._query_var = tk.StringVar(value="")
        self._entry = ctk.CTkEntry(
            top,
            textvariable=self._query_var,
            placeholder_text="Search commands (e.g. bluetooth, fish, undo, stephen, wifi)...",
            height=34,
            font=f["body"],
        )
        self._entry.pack(fill="x", padx=12, pady=(0, 8))

        self._list_frame = ctk.CTkScrollableFrame(top, fg_color="transparent")
        self._list_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self._query_var.trace_add("write", lambda *_a: self._refresh_list())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Return>", lambda _e: self._run_selected())
        self.bind("<Down>", lambda _e: self._move(1))
        self.bind("<Up>", lambda _e: self._move(-1))

        self._refresh_list()
        try:
            self._entry.focus_set()
        except Exception:
            pass

    def _move(self, delta: int) -> None:
        if not self._filtered:
            return
        self._selected_idx = (self._selected_idx + delta) % len(self._filtered)
        self._refresh_list()

    def _run_selected(self) -> None:
        if not self._filtered:
            return
        cmd = self._filtered[max(0, min(self._selected_idx, len(self._filtered) - 1))]
        try:
            self.destroy()
        except Exception:
            pass
        cmd.callback()

    def _refresh_list(self) -> None:
        q_raw = self._query_var.get().strip()
        q = q_raw.lower()
        self._filtered = [
            c
            for c in self._all_cmds
            if not q or q in c.title.lower() or q in c.subtitle.lower() or q in c.category.lower()
        ]
        math_res = eval_inline_math(q_raw)
        if math_res is not None:
            self._filtered.insert(
                0,
                PaletteCommand(
                    "calc:inline",
                    f"Calculator: {q_raw.lstrip('= ')} = {math_res}",
                    "Press Enter to copy result to clipboard",
                    "Calculator",
                    lambda val=math_res: self.app._copy_text(val),
                ),
            )
        if self._selected_idx >= len(self._filtered):
            self._selected_idx = 0
        for child in list(self._list_frame.winfo_children()):
            child.destroy()
        p = self.app.palette
        f = self.app.fonts
        if not self._filtered:
            ctk.CTkLabel(
                self._list_frame,
                text="No matching commands.",
                font=f["small"],
                text_color=p.text_muted,
            ).pack(anchor="w", padx=10, pady=10)
            return
        for idx, cmd in enumerate(self._filtered[:20]):
            active = idx == self._selected_idx
            btn = ctk.CTkButton(
                self._list_frame,
                text=f"[{cmd.category}]  {cmd.title}  —  {cmd.subtitle}",
                anchor="w",
                height=34,
                fg_color=p.bg_elevated if active else "transparent",
                hover_color=p.bg_elevated,
                text_color=p.accent_cyan if active else p.text_primary,
                font=f["small"],
                command=lambda c=cmd: (self.destroy(), c.callback()),
            )
            btn.pack(fill="x", padx=4, pady=2)

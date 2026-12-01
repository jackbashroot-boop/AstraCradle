"""Shared runtime utilities for AstraCradle: normalized subprocess execution,
bounded deduplicated background task runner, strict package/module identifier
validation, and rate-limited suppressed-exception logging.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import threading
import time
from typing import Any, Callable


_WIN_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SAFE_PKG_MOD_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9+._:@-]{0,95}$")

_SUPPRESSED_LOCK = threading.Lock()
_SUPPRESSED_LAST_SEEN: dict[str, float] = {}


@dataclass(slots=True)
class CommandResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    error: str = ""
    argv: tuple[str, ...] = ()


def validate_pkg_or_mod_name(token: str) -> bool:
    """Strictly validates package or kernel module identifiers before privileged execution."""
    clean = str(token or "").strip()
    if not clean or clean.startswith("-") or ".." in clean:
        return False
    return bool(_SAFE_PKG_MOD_RE.match(clean))


def sanitize_pkg_or_mod_list(items: list[str] | tuple[str, ...] | None) -> tuple[list[str], list[str]]:
    """Returns (valid_unique_items, rejected_items)."""
    valid: list[str] = []
    rejected: list[str] = []
    seen: set[str] = set()
    for raw in items or []:
        tok = str(raw or "").strip()
        if not tok:
            continue
        if validate_pkg_or_mod_name(tok):
            if tok not in seen:
                seen.add(tok)
                valid.append(tok)
        else:
            rejected.append(tok)
    return valid, rejected


def resolve_preferred_shell(preferred: str = "auto") -> tuple[str, list[str]]:
    """Resolves the active shell executable and command-flag prefix, honoring bash/fish/zsh/sh/auto."""
    pref = str(preferred or "auto").strip().lower()
    if platform.system() == "Windows":
        if pref in ("pwsh", "powershell"):
            exe = shutil.which("pwsh") or shutil.which("powershell")
            if exe:
                return Path(exe).name.lower(), [exe, "-NoProfile", "-Command"]
        return "cmd", ["cmd", "/c"]

    if pref == "auto":
        env_sh = Path(str(os.environ.get("SHELL") or "")).name.lower()
        pref = env_sh if env_sh in ("fish", "bash", "zsh", "sh") else "bash"

    if pref in ("fish", "bash", "zsh", "sh"):
        exe = shutil.which(pref)
        if exe:
            return pref, [exe, "-c"]
    for fallback in ("bash", "sh"):
        exe = shutil.which(fallback)
        if exe:
            return fallback, [exe, "-c"]
    return "sh", ["/bin/sh", "-c"]


def run_command(
    cmd: list[str] | tuple[str, ...] | str,
    *,
    timeout: float = 10.0,
    c_locale: bool = True,
    shell_preference: str | None = None,
    cwd: str | Path | None = None,
) -> CommandResult:
    """Executes an OS command with strict timeout, optional LC_ALL=C normalization, and zero shell=True."""
    if isinstance(cmd, str):
        _, prefix = resolve_preferred_shell(shell_preference or "auto")
        argv = [*prefix, cmd]
    else:
        argv = [str(x) for x in cmd]

    if not argv:
        return CommandResult(ok=False, returncode=-1, stdout="", stderr="", error="Empty command")

    env = os.environ.copy()
    if c_locale and platform.system() != "Windows":
        env["LC_ALL"] = "C"
        env["LANG"] = "C"

    try:
        pr = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=max(0.5, float(timeout)),
            env=env,
            cwd=str(cwd) if cwd else None,
            creationflags=_WIN_NO_WINDOW,
        )
        return CommandResult(
            ok=pr.returncode == 0,
            returncode=int(pr.returncode),
            stdout=pr.stdout or "",
            stderr=pr.stderr or "",
            argv=tuple(argv),
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", errors="ignore") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", errors="ignore") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return CommandResult(
            ok=False,
            returncode=-1,
            stdout=out,
            stderr=err,
            timed_out=True,
            error=f"Command timed out after {timeout}s",
            argv=tuple(argv),
        )
    except Exception as exc:
        return CommandResult(
            ok=False,
            returncode=-1,
            stdout="",
            stderr="",
            error=f"{type(exc).__name__}: {exc}",
            argv=tuple(argv),
        )


def log_suppressed(
    journal: Any,
    scope: str,
    exc: BaseException,
    *,
    cooldown_sec: float = 120.0,
) -> bool:
    """Logs an otherwise-suppressed exception to ForensicJournal with per-scope rate limiting."""
    now = time.monotonic()
    key = f"{scope}:{type(exc).__name__}"
    with _SUPPRESSED_LOCK:
        last = _SUPPRESSED_LAST_SEEN.get(key)
        if last is not None and (now - last) < max(0.0, float(cooldown_sec)):
            return False
        _SUPPRESSED_LAST_SEEN[key] = now
    if journal is not None and hasattr(journal, "log_event"):
        try:
            journal.log_event(
                "SuppressedDiagnostic",
                scope[:64],
                f"{type(exc).__name__}: {str(exc)[:180]}",
                "Rate-limited diagnostic trace for recovered fallback",
                "warning",
            )
        except Exception:
            return False
    return True


class TaskRunner:
    """Bounded ThreadPoolExecutor with key-based deduplication for background scans and UI refreshes."""

    def __init__(self, max_workers: int = 4, journal: Any = None) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max(1, int(max_workers)), thread_name_prefix="astra-task")
        self._lock = threading.Lock()
        self._in_flight: dict[str, Future[Any]] = {}
        self._journal = journal

    def in_flight_keys(self) -> list[str]:
        with self._lock:
            done_keys = [k for k, f in self._in_flight.items() if f.done()]
            for k in done_keys:
                self._in_flight.pop(k, None)
            return sorted(self._in_flight.keys())

    def submit_unique(
        self,
        key: str,
        fn: Callable[[], Any],
        *,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
    ) -> Future[Any] | None:
        """Submits fn under `key` unless a task with the same key is already running."""
        with self._lock:
            existing = self._in_flight.get(key)
            if existing is not None and not existing.done():
                return None

            def _wrapped() -> Any:
                try:
                    res = fn()
                    if on_done is not None:
                        try:
                            on_done(res)
                        except Exception as cb_exc:
                            log_suppressed(self._journal, f"task_done:{key}", cb_exc)
                    return res
                except Exception as exc:
                    log_suppressed(self._journal, f"task_run:{key}", exc)
                    if on_error is not None:
                        try:
                            on_error(exc)
                        except Exception:
                            pass
                    raise
                finally:
                    with self._lock:
                        cur = self._in_flight.get(key)
                        if cur is fut:
                            self._in_flight.pop(key, None)

            fut = self._pool.submit(_wrapped)
            self._in_flight[key] = fut
            return fut

    def shutdown(self, wait: bool = False) -> None:
        self._pool.shutdown(wait=wait, cancel_futures=True)


def atomic_write_json(
    path: Path,
    payload: Any,
    *,
    bak_path: Path | None = None,
    chmod_0600: bool = False,
    indent: int = 2,
) -> None:
    """Atomically serializes JSON to `path` (and optional `.bak`) via thread-scoped temp files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, indent=indent).encode("utf-8")
    tid = threading.get_ident()
    tmp = path.with_name(f".{path.name}.{tid}.tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)
    if bak_path is not None:
        bak_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_b = bak_path.with_name(f".{bak_path.name}.{tid}.tmp")
        tmp_b.write_bytes(raw)
        tmp_b.replace(bak_path)
    if chmod_0600 and os.name == "posix":
        for p in (path, bak_path):
            if p is not None and p.exists():
                try:
                    os.chmod(p, 0o600)
                except OSError:
                    pass

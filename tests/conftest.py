"""Pytest configuration separating headless logic/asset tests from live-display GUI smoke tests."""

from __future__ import annotations

import inspect
import os
import sys

import pytest


def _has_display() -> bool:
    if sys.platform in ("win32", "darwin"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


_GUI_MARKERS = ("AstraCradleApp(", "ctk.CTk(", "tk.Tk(", "HoverTooltip(")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    has_disp = _has_display()
    skip_gui = pytest.mark.skip(reason="GUI test requires $DISPLAY / $WAYLAND_DISPLAY (run under xvfb-run)")
    for item in items:
        is_gui = item.get_closest_marker("gui") is not None
        if not is_gui and isinstance(item, pytest.Function):
            try:
                src = inspect.getsource(item.obj)
                if any(tok in src for tok in _GUI_MARKERS):
                    item.add_marker(pytest.mark.gui)
                    is_gui = True
            except Exception:
                pass
        if is_gui and not has_disp:
            item.add_marker(skip_gui)

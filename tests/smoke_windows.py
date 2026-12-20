"""实际显示器、图标和配置的隐藏窗口验收。仅在独立 Python 进程运行。"""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
from contextlib import ExitStack
from unittest.mock import patch


def smoke():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    loader = importlib.machinery.SourceFileLoader("smoke_dock", str(root / "nanmu_dock.pyw"))
    d = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    hook = sys.excepthook
    loader.exec_module(d)
    sys.excepthook = hook
    app = d.QApplication([])
    screen = app.primaryScreen()
    with tempfile.TemporaryDirectory() as temp, ExitStack() as patches:
        source = Path(d.CONFIG_PATH)
        d.CONFIG_PATH = str(Path(temp) / "dock_config.json")
        d.LOG_PATH = str(Path(temp) / "errors.log")
        d.USAGE_PATH = str(Path(temp) / "usage.json")
        Path(d.CONFIG_PATH).write_bytes(source.read_bytes())
        for obj, key in [(d, "show_windows"), (d, "restore_shell"), (d, "taskbar_windows"),
                         (d, "desktop_icon_views"), (d.Dock, "register_hotkeys"),
                         (d.TrayHost, "start"), (d.WindowMonitor, "start"),
                         (d.user32, "RegisterShellHookWindow"), (d.user32, "DeregisterShellHookWindow"),
                         (d.user32, "UnregisterHotKey")]:
            patches.enter_context(patch.object(obj, key, return_value=None))
        d.HAVE_MEDIA = False
        cfg, first = d.load_config()
        assert not first
        original = json.loads(Path(d.CONFIG_PATH).read_text(encoding="utf-8"))
        dock = d.Dock(cfg, lambda *_: None)
        try:
            assert not dock.isVisible()
            assert len(dock.items) == len(original["items"])
            print("screen", screen.geometry(), "dpr", screen.devicePixelRatio(), "Hz", screen.refreshRate(),
                  "timer ms", dock.anim.interval(), "pinned", len(dock.items))
            dock.set_option("display_mode", "smart")
            dock._window_handles = tuple(h for h, _, _ in d.enum_app_windows())
            for h in dock._window_handles:
                if d.app_window(h):
                    d.visible_bounds(h)
                    d.fullscreen_window(h, int(dock.winId()))
            start = time.perf_counter()
            for _ in range(100):
                dock.check_obstruction()
            print("windows", len(dock._window_handles), "blocked", dock.should_hide(),
                  "ms/check", round((time.perf_counter()-start)*10, 3))
            for pos in ("bottom", "left", "right", "top"):
                dock.set_option("position", pos)
                dock.refresh_display()
                slots, bar, _ = dock.layout()
                bounds = dock.resting_bar()
                print(pos, dock.geometry(), "physical bar", bounds, "size", dock.B)
                assert screen.geometry().contains(dock.geometry())
                assert bar.left() >= 0 and bar.right() <= dock.L
                left, top, right, bottom = bounds
                scale = screen.devicePixelRatio()
                width = round(screen.geometry().width() * scale)
                height = round(screen.geometry().height() * scale)
                assert 0 <= left < right <= width and 0 <= top < bottom <= height
                if dock.taskbar_hidden:
                    gap = dict(top=top, left=left, bottom=height-bottom, right=width-right)[pos]
                    assert abs(gap - d.MARGIN*scale) <= 1, (pos, gap)
                if dock.tray_bar:
                    assert not dock.tray_bar.isVisible()
                    assert screen.geometry().contains(dock.tray_bar.geometry())
                assert not dock.grab().isNull()
                dock.mouse_pos = bar.center()
                dock.hover_amt = 1
                assert dock.resting_bar() == bounds
                assert not dock.grab().isNull()
                dock.hover_amt = 0
                dock.mouse_pos = None
                assert not dock.isVisible()
            dock.set_option("position", original["position"])
            dock.set_option("display_mode", "always")
        finally:
            dock.shutdown()
        saved = json.loads(Path(d.CONFIG_PATH).read_text(encoding="utf-8"))
        for key in ("items", "skin", "hide_taskbar", "hide_desktop_icons", "mascot_image"):
            assert saved[key] == original[key], key
        assert all(saved["hotkeys"][k] == v for k,v in original["hotkeys"].items())
        assert not Path(d.LOG_PATH).exists()
        print("PASS")


if __name__ == "__main__":
    smoke()

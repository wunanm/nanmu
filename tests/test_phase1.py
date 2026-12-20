"""Windows 离屏验收。单独进程运行，不执行 main 或连接现有 Dock。"""
import asyncio
import ctypes
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QEvent, QEventLoop, QTimer

os.environ["QT_QPA_PLATFORM"] = "offscreen"
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
loader = importlib.machinery.SourceFileLoader("dock_under_test", str(root / "nanmu_dock.pyw"))
d = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
old_hook = sys.excepthook
loader.exec_module(d)
sys.excepthook = old_hook
app = d.QApplication.instance() or d.QApplication([])
assert app.platformName() == "offscreen"


class Isolated(unittest.TestCase):
    def swap(self, obj, key, value):
        p = patch.object(obj, key, value)
        self.addCleanup(p.stop)
        return p.start()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for name in ("CONFIG_PATH", "LOG_PATH", "USAGE_PATH"):
            self.swap(d, name, str(Path(temp.name) / name))
        self.swap(d, "show_windows", Mock())
        self.swap(d, "desktop_icon_views", Mock(return_value=[9]))
        self.swap(d, "taskbar_windows", Mock(return_value=[8]))
        self.swap(d, "explorer_identity", Mock(return_value=(8, 20)))
        self.swap(d, "user32", Mock())
        self.swap(d, "win32gui", Mock())


class Recovery(Isolated):
    def test_tray_reregistration(self):
        host = d.TrayHost()
        data = d.SHELLTRAYDATA()
        data.dwSignature = 0x34753423
        data.dwMessage = d.NIM_ADD
        data.nid.hWnd = 100
        data.nid.uID = 2
        data.nid.uFlags = d.NIF_MESSAGE
        data.nid.uCallbackMessage = 1010
        packet = d.COPYDATASTRUCT()
        packet.cbData = ctypes.sizeof(data)
        packet.lpData = ctypes.addressof(data)
        host.handle(packet)
        host.handle(packet)
        self.assertEqual(len(host.icons), 1)
        d.win32gui.IsWindow.return_value = False
        host.cleanup()
        self.assertFalse(host.icons)

    def test_independent_restore(self):
        d.taskbar_windows.side_effect = OSError("stale")
        d.restore_shell()
        d.show_windows.assert_called_once_with([9], True)

    def test_cursor(self):
        self.swap(d.win32api, "GetCursorPos", Mock(side_effect=OSError(5, "denied")))
        self.assertIsNone(d.physical_cursor())
        dock = Mock()
        d.Dock.check_peek(dock)
        dock.peek_timer.stop.assert_not_called()
        widget, event, icon = Mock(), Mock(), Mock()
        widget.icon_at.return_value = (0, icon)
        widget.winId.return_value = 123
        widget.devicePixelRatioF.return_value = 1.5
        event.position.return_value = d.QPointF(20, 22)
        d.win32gui.ClientToScreen.return_value = (-130, 33)
        d.TrayBar.click(widget, event, "right")
        d.win32gui.ClientToScreen.assert_called_once_with(123, (30, 33))
        icon.send.assert_called_once_with("right", -130, 33)
        d.win32gui.ClientToScreen.side_effect = OSError()
        d.TrayBar.click(widget, event, "left")
        self.assertEqual(icon.send.call_count, 1)

    def test_media_reconnect(self):
        watcher = d.MediaWatcher()
        sleeps, requests, updates = [], [], []
        watcher.changed.connect(updates.append, d.Qt.DirectConnection)
        async def request():
            requests.append(1)
            if len(requests) < 3:
                raise OSError("cancelled")
            return object()
        async def read():
            if len(requests) == 3:
                raise OSError("stale")
            watcher._stop = True
            return {"title": "ok"}
        async def sleep(n):
            sleeps.append(n)
            self.assertLess(len(sleeps), 10)
        watcher.request_manager, watcher.read = request, read
        with patch.object(asyncio, "sleep", sleep):
            watcher.run()
        self.assertEqual(sleeps, [1, 2, 1, 1, 4, 1])
        self.assertEqual(updates, [{"title": "ok"}])
        self.assertIsNone(watcher.loop)

    def test_media_cancel(self):
        watcher = d.MediaWatcher()
        entered = threading.Event()
        async def request():
            entered.set()
            await asyncio.sleep(30)
        watcher.request_manager = request
        watcher.start()
        try:
            self.assertTrue(entered.wait(3))
            loop = watcher.loop
        finally:
            watcher.stop()
        self.assertFalse(watcher.isRunning())
        self.assertTrue(loop.is_closed())

    def test_config(self):
        for flag in (True, False):
            d.write_config(dict(auto_hide=flag, skin="mutsumi", items=[{"path":"x"}]))
            cfg, first = d.load_config()
            self.assertFalse(first)
            self.assertEqual(cfg["display_mode"], "auto" if flag else "always")
            self.assertEqual(cfg["items"], [{"path":"x"}])
            self.assertEqual(cfg["skin"], "mutsumi")
        source = root / "dock_config.json"
        if source.exists():
            Path(d.CONFIG_PATH).write_bytes(source.read_bytes())
            before = json.loads(Path(d.CONFIG_PATH).read_text(encoding="utf8"))
            cfg, first = d.load_config()
            self.assertFalse(first)
            d.write_config(cfg)
            after = d.load_config()[0]
            for k in ("items", "skin", "hide_taskbar", "hide_desktop_icons", "mascot_image"):
                self.assertEqual(before[k], after[k])
            for k,v in before["hotkeys"].items():
                self.assertEqual(after["hotkeys"][k],v)

    def test_fullscreen(self):
        self.swap(d, "app_window", Mock(return_value=True))
        self.swap(d, "visible_bounds", Mock(return_value=(0, 0, 1920, 1080)))
        self.swap(d, "win32api", Mock())
        d.win32api.MonitorFromWindow.return_value = 1
        d.win32api.GetMonitorInfo.return_value = {"Monitor": (0,0,1920,1080)}
        d.win32gui.GetWindowLong.return_value = 0
        d.win32gui.GetClientRect.return_value = (0, 0, 1920, 1080)
        d.win32gui.ClientToScreen.return_value = (0, 0)
        with patch.object(ctypes.windll.shell32, "SHQueryUserNotificationState", return_value=1):
            d.user32.IsZoomed.return_value = True
            self.assertFalse(d.fullscreen_window(1, 2))
            d.user32.IsZoomed.return_value = False
            self.assertTrue(d.fullscreen_window(1, 2))
            d.win32gui.GetWindowLong.return_value = d.win32con.WS_CAPTION
            self.assertFalse(d.fullscreen_window(1, 2))
            d.win32api.MonitorFromWindow.side_effect = [1,2]
            self.assertFalse(d.fullscreen_window(1, 2))

    def test_frame_rates(self):
        for hz, expected in [(0,17),(60,17),(120,8),(144,7),(165,6),(240,4)]:
            self.assertEqual(d.animation_interval("screen", hz), expected)
        self.assertEqual(d.animation_interval("eco", 165), 33)
        self.assertEqual(d.animation_interval("smooth", 144), 17)


class DockFixture(Isolated):
    def setUp(self):
        super().setUp()
        self.swap(d, "HAVE_MEDIA", False)
        self.swap(d.WindowMonitor, "start", Mock())
        self.swap(d.TrayHost, "start", Mock())
        self.swap(d, "autostart_enabled", lambda: False)
        self.swap(d, "fullscreen_window", Mock(return_value=False))
        d.win32gui.ClientToScreen.return_value = (-1200, 50)
        d.win32gui.GetWindowLong.return_value = 0
        d.win32gui.GetForegroundWindow.return_value = 10
        cfg, _ = d.load_config()
        cfg.update(items=[], tray_bar=False, hide_taskbar=True, hide_desktop_icons=True,
                   mascot_image=d.BUILTIN_MASCOT, skin="mutsumi", mascot_greet=False)
        self.w = d.Dock(cfg, Mock())
        self.addCleanup(self.finish)

    def finish(self):
        self.w.shutdown()
        self.w.close()
        self.w.deleteLater()
        d.QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def settle(self):
        for _ in range(60):
            if not self.w.anim.isActive():
                break
            self.w._last_tick = time.monotonic() - .03
            self.w.tick()
        self.assertFalse(self.w.anim.isActive())


class DockTest(DockFixture):
    def test_menu(self):
        m = d.QMenu()
        self.w.build_settings_menu(m)
        menus = {sub.title():sub for sub in m.findChildren(d.QMenu)}
        for label, key, values in [("显示模式","display_mode",["always","auto","smart"]),
                                   ("动画帧率","animation_mode",["eco","smooth","screen"])]:
            actions = menus[label].actions()
            self.assertEqual(len(actions), 3)
            for action, value in zip(actions, values):
                action.trigger()
                self.assertEqual(d.load_config()[0][key], value)
        self.assertTrue(self.w.avoid_timer.isActive())

    def test_smart(self):
        w = self.w
        w.set_option("display_mode", "smart")
        self.swap(d, "app_window", Mock(return_value=True))
        x,y,r,b = w.resting_bar()
        self.swap(d, "visible_bounds", Mock(return_value=(x,y-100,r,y)))
        w.check_obstruction()
        d.visible_bounds.return_value = (x,y-100,r,y+1)
        w.check_obstruction()
        self.assertFalse(w.should_hide())
        w.check_obstruction()
        self.settle()
        self.assertEqual(w.reveal, 0)
        self.assertEqual(w.resting_bar(), (x,y,r,b))
        for field in ("dragging","ext_drag","menu_open","hovered"):
            setattr(w, field, True)
            w.kick()
            self.settle()
            self.assertEqual(w.reveal, 1)
            setattr(w, field, False)
            w.kick()
            self.settle()
            self.assertEqual(w.reveal, 0)
        d.visible_bounds.return_value = (x,y-100,r,y)
        w.check_obstruction()
        w.check_obstruction()
        self.settle()
        self.assertEqual(w.reveal, 1)

    def test_wave_damage_and_motion(self):
        w = self.w
        img = d.make_app_icon(64).pixmap(64,64).toImage()
        w.items = [d.DockItem(str(i), str(i), image=img) for i in range(10)]
        w.apply_metrics()
        w.hovered = True
        w.hover_amt = 1
        slots, bar, _ = w.layout()
        x = slots[4][2] + w.B / 2
        w.mouse_pos = d.QPointF(x, bar.center().y())
        first, expanded, _ = w.layout()
        self.assertAlmostEqual(first[4][3], w.M*w.B)
        self.assertIsNone(w.wave_damage())
        self.assertFalse(w.grab().isNull())
        for offset in (1, 12, 20, 26, 30):
            w.mouse_pos = d.QPointF(x+offset, bar.center().y())
            current, rect, _ = w.layout()
            self.assertEqual(rect, expanded)
            damage = w.wave_damage()
            self.assertIsNotNone(damage)
            for old, new in zip(first, current):
                if old[2:] != new[2:]:
                    for slot in (old, new):
                        self.assertLessEqual(damage.left(),slot[2])
                        self.assertGreaterEqual(damage.right(),slot[2]+slot[3])
            first = current
        move = Mock()
        move.position.return_value = d.QPointF(x+40,bar.center().y())
        w.mouseMoveEvent(move)
        self.assertIsNotNone(w._pending_mouse)
        w.tick()
        self.assertEqual(w.mouse_pos,move.position.return_value)
        self.assertIsNone(w._pending_mouse)
        w.set_hovered(False)
        w._last_motion = 0
        self.settle()
        self.assertEqual(w.hover_amt,0)

    def test_hover_skin_cache(self):
        w = self.w
        img = d.make_app_icon(64).pixmap(64,64).toImage()
        w.items = [d.DockItem('demo','demo',image=img)]
        w.apply_metrics()
        w.hovered = True
        w.hover_amt = 1
        for pos in ("top","bottom","left","right"):
            w.set_option("position",pos)
            slots, bar, _ = w.layout()
            w.mouse_pos = d.QPointF(slots[0][2]+slots[0][3]/2,bar.center().y())
            for skin in d.SKINS:
                w.set_option("skin",skin)
                self.assertFalse(w._bar_cache)
                self.assertFalse(w._labels)
                self.assertFalse(w.grab().isNull())
                self.assertFalse(w.grab().isNull())
        self.assertTrue(any(isinstance(k,tuple) and k[0]=='raised' for k in w.items[0]._mips))

    def test_approach_edge(self):
        w = self.w
        w.set_option("display_mode", "auto")
        for position in ("bottom", "top", "left", "right"):
            w.set_option("position", position)
            w.hide_after = 0
            self.settle()
            self.assertEqual(w.reveal, 0)
            edge = w.win_pt(d.QPointF(w.L/2, w.C-1))
            image = w.grab().toImage()
            self.assertGreater(image.pixelColor(edge.toPoint()).alpha(), 0)
            e = Mock()
            e.position.return_value = edge
            w.enterEvent(e)
            self.settle()
            self.assertEqual(w.reveal, 1)
            w.leaveEvent(None)

    def test_tray_bar_relayout(self):
        w = self.w
        w.set_option("tray_bar", True)
        for pos in ("top", "bottom"):
            w.set_option("position", pos)
            w.refresh_display()
            self.assertTrue(app.primaryScreen().geometry().contains(w.tray_bar.geometry()))
            if pos == "top":
                self.assertGreater(w.tray_bar.y(), w.height())
        w.set_option("tray_bar", False)

    def test_group_and_scale(self):
        w = self.w
        img = d.make_app_icon(64).pixmap(64,64).toImage()
        children = [d.DockItem(str(i), str(i), image=img) for i in range(2)]
        group = d.GroupItem("test", children)
        w.items = [group] + [d.DockItem(str(i), str(i), image=img) for i in range(2,22)]
        w.set_option("position","left")
        w.set_option("display_mode","smart")
        self.assertLessEqual(w.needed_main(), w.L+1)
        self.assertEqual(d.load_config()[0]["items"][0], group.to_dict())
        bounds = w.resting_bar()
        w.mouse_pos = w.layout()[1].center()
        w.hover_amt = 1
        self.assertEqual(bounds, w.resting_bar())
        self.assertFalse(w.grab().isNull())

    def test_emergency_key(self):
        w = self.w
        key = w.cfg["hotkeys"]["emergency_restore"]
        self.assertEqual(d.parse_hotkey(key), (7, d.win32con.VK_F12))
        msg = d.wintypes.MSG(message=d.WM_HOTKEY, wParam=len(d.HOTKEY_ACTIONS))
        w.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg))
        self.assertTrue(w._shell_paused)
        self.assertTrue(w.cfg["hide_taskbar"])
        d.show_windows.assert_called_with([9], True)
        d.show_windows.reset_mock()
        w.apply_shell()
        d.show_windows.assert_not_called()

    def test_exception_recovery(self):
        w = self.w
        self.swap(d, "_shell_owner", w)
        with patch.object(sys, "__excepthook__"):
            d._excepthook(RuntimeError, RuntimeError("synthetic"), None)
        self.assertTrue(w._shell_paused)
        d.show_windows.assert_called_with([9], True)
        w.set_option("hide_taskbar", False)
        self.assertFalse(w._shell_paused)

    def test_environment(self):
        w = self.w
        w.tray_host = Mock()
        d.explorer_identity.return_value = (22, 88)
        w.refresh_explorer()
        w.refresh_explorer()
        w.tray_host.request_icons.assert_called_once()
        for message, param in [(0x218,18), (0x7E,0), (0x2E0,0), (d.TASKBAR_CREATED,0)]:
            msg = d.wintypes.MSG(message=message,wParam=param)
            timer = w._shell_refresh if message == d.TASKBAR_CREATED else w._display_timer
            timer.stop()
            w.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg))
            self.assertTrue(timer.isActive())
        w.refresh_display()
        w.emergency_restore()
        d.show_windows.reset_mock()
        w.apply_shell()
        d.show_windows.assert_not_called()
        self.assertTrue(w.cfg["hide_taskbar"])

    def test_render(self):
        w = self.w
        for pos in ("top","bottom","left","right"):
            w.set_option("position",pos)
            bar = w.resting_bar()
            self.assertGreater(bar[2],bar[0])
            self.assertGreater(bar[3],bar[1])
            for skin in d.SKINS:
                w.set_option("skin", skin)
                image = w.grab().toImage()
                self.assertFalse(image.isNull())
                self.assertGreater(image.pixelColor(w.win_rect(w.layout()[1]).center().toPoint()).alpha(), 0)
            self.assertEqual(w.resting_bar(),bar)

    def test_auto(self):
        w = self.w
        w.set_option("display_mode","auto")
        self.settle()
        self.assertEqual(w.reveal,0)
        w.attention_until = time.monotonic()+4
        w.kick()
        self.settle()
        self.assertTrue(w.hide_timer.isActive())
        self.assertEqual(w.reveal,1)
        w.set_option("display_mode","always")
        self.assertFalse(w.hide_timer.isActive())
        self.assertFalse(w.avoid_timer.isActive())

    def test_live_timers(self):
        w = self.w
        w.set_option("display_mode", "auto")
        w.hide_after = time.monotonic() + .2
        loop = QEventLoop()
        QTimer.singleShot(950, loop.quit)
        loop.exec()
        self.assertFalse(w.anim.isActive())
        self.assertEqual(w.reveal, 0)
        for popup in (w.preview, w.group_popup):
            with patch.object(popup, "isVisible", return_value=True):
                w.kick()
                self.settle()
                self.assertEqual(w.reveal, 1)
            w.kick()
            self.settle()
            self.assertEqual(w.reveal, 0)

    def test_fullscreen_transition(self):
        w = self.w
        w.set_option("display_mode", "smart")
        d.fullscreen_window.return_value = True
        w.check_fullscreen()
        self.assertTrue(w.fs_hidden)
        self.assertIsNotNone(w.fs_since)
        self.assertFalse(w.avoid_timer.isActive())
        d.fullscreen_window.return_value = False
        w.user_hidden = True
        w.check_fullscreen()
        self.assertFalse(w.fs_hidden)
        self.assertIsNone(w.fs_since)
        self.assertFalse(w.isVisible())


class NativeReadOnly(unittest.TestCase):
    def test_win32(self):
        hwnd = d.win32gui.GetDesktopWindow()
        self.assertIsInstance(d.win32gui.ClientToScreen(hwnd,(0,0)), tuple)
        self.assertEqual(len(d.visible_bounds(hwnd)), 4)
        self.assertIsInstance(d.user32.IsZoomed(d.wintypes.HWND(hwnd)), int)
        self.assertTrue(d.TASKBAR_CREATED)
        state = ctypes.c_int()
        self.assertEqual(ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)), 0)

    @unittest.skipUnless(d.HAVE_MEDIA, "WinRT not installed")
    def test_winrt_session(self):
        async def check():
            manager = await asyncio.wait_for(d.MediaWatcher().request_manager(), 10)
            self.assertIsNotNone(manager)
        asyncio.run(check())


if __name__ == "__main__":
    unittest.main(verbosity=2)

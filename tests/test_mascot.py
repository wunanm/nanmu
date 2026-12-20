"""看板娘与播报验收。只监听带随机后缀的独立测试管道。"""
import json
import os
import sys
import time
import uuid
import unittest
from pathlib import Path
from unittest.mock import patch

import test_phase1 as base
from test_phase1 import d, app, QTimer, QEventLoop
from mascot import Wardrobe, mood, STATES
from mascot_ipc import Announcements, channel, decode
from PySide6.QtCore import QProcess


def packet(text, state="notify"):
    return json.dumps(dict(text=text, state=state), ensure_ascii=False).encode()


def pump(milliseconds=60):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


class MascotTest(base.DockFixture):
    def setUp(self):
        super().setUp()
        self.w.set_option("mascot_pack", "@builtin")

    def test_art(self):
        wardrobe = self.w.wardrobe
        self.assertEqual(set(wardrobe.files), set(STATES))
        keys = set()
        for name in STATES:
            pix = wardrobe.sprite(name, 160)
            self.assertEqual(pix.width(), 120)
            self.assertEqual(pix.height(), 160)
            self.assertEqual(wardrobe.sprite(name, 160).cacheKey(), pix.cacheKey())
            keys.add(pix.cacheKey())
            image = pix.toImage()
            for x, y in [(0,0),(119,0),(119,159),(0,159)]:
                self.assertLess(image.pixelColor(x,y).alpha(), 10)
            self.assertGreater(image.pixelColor(60, 60).alpha(), 200)
            self.assertGreater(max(image.pixelColor(60,y).alpha() for y in range(149,157)), 100)
        self.assertEqual(len(keys), 8)
        self.assertEqual(wardrobe.sprite("music", 300).height(), 300)
        self.assertEqual(len(wardrobe.cache), 1)

    def test_all_states_render(self):
        w = self.w
        for pack in d.PACKS:
            w.set_option("mascot_pack",pack)
            for position in ("bottom", "top","left","right"):
                w.set_option("position", position)
                original = w.geometry()
                for name in STATES:
                    w.mascot_say("任务已完成", state=name)
                    self.assertEqual(w.current_mood(), name)
                    self.assertEqual(w.geometry(), original)
                    self.assertFalse(w.grab().isNull())
                    self.assertTrue(w.rect().intersects(w.mascot_rect(w.layout()[1]).toAlignedRect()))

    def test_color_menu(self):
        w = self.w
        original = w.cfg["mascot_image"]
        menu = d.QMenu()
        w.focus_menu(menu)
        actions = {a.text(): a for a in menu.actions()}
        for name, key in (("雾灰","@sage"),("薄荷绿","@builtin")):
            actions["若叶睦 · "+name].trigger()
            saved = d.load_config()[0]
            self.assertEqual(saved["mascot_pack"],key)
            self.assertEqual(saved["mascot_image"],original)
        actions["切回原单图"].trigger()
        self.assertIsNone(w.wardrobe)
        self.assertEqual(d.load_config()[0]["mascot_pack"],"")

    def test_shoe_anchors(self):
        for manifest in d.PACKS.values():
            pack = Wardrobe(manifest)
            for state in STATES:
                frame = pack.frame(state)
                xs = [x for x in range(frame.width()) if frame.pixelColor(x, 490).alpha()>128]
                self.assertLessEqual(abs((xs[0]+xs[-1])/2-192), 3)
                self.assertTrue(all(frame.pixelColor(x, 10).alpha() < 16 for x in (0,383)))
                self.assertFalse(any(frame.pixelColor(x, y).alpha() > 128
                                     for y in range(frame.height()) for x in (0,383)))

    def test_fallback(self):
        w = self.w
        w.set_option("mascot_pack","")
        self.assertIsNone(w.wardrobe)
        self.assertFalse(w.mascot_pixmap().isNull())
        folder = Path(d.CONFIG_PATH).parent
        image = d.QImage(d.BUILTIN_MASCOT)
        self.assertTrue(image.save(str(folder/"idle.png")))
        (folder/"bad.png").write_bytes(b"not an image")
        manifest = folder/"manifest.json"
        manifest.write_text(json.dumps({"states":{"idle":"idle.png","success":"bad.png","music":"../other.png"}}))
        custom = Wardrobe(manifest)
        for name in ("music","success","working"):
            self.assertEqual(custom.sprite(name,80).cacheKey(),custom.sprite("idle",80).cacheKey())
        w.set_option("mascot_pack", str(manifest))
        w.set_option("mascot_image", "")
        self.assertIsNone(w.wardrobe)
        self.assertIsNone(w.mascot_pixmap())

    def test_upgrade(self):
        d.write_config(dict(mascot_image=d.BUILTIN_MASCOT))
        cfg,_ = d.load_config()
        self.assertEqual(cfg["mascot_pack"],"@builtin")
        self.assertEqual(cfg["mascot_image"],d.BUILTIN_MASCOT)
        cfg["mascot_pack"] = ""
        d.write_config(cfg)
        self.assertEqual(d.load_config()[0]["mascot_pack"],"")

    def test_mood(self):
        self.assertEqual(mood(None,False,False,23),"sleepy")
        self.assertEqual(mood(None,False,False,5),"sleepy")
        self.assertEqual(mood(None,False,False,6),"idle")
        w = self.w
        w.on_media({"playing":True, "title":"test"})
        self.assertEqual(w.current_mood(),"music")
        w.poke_mascot()
        self.assertEqual(w.current_mood(),"happy")
        w._say_done()
        self.assertEqual(w.current_mood(),"music")
        w.focus_clock.start()
        self.assertEqual(w.current_mood(),"working")
        w.receive_say("消息","notify")
        self.assertEqual(w.current_mood(),"notify")
        w._say_done()
        self.assertEqual(w.current_mood(),"working")

    def test_clock(self):
        clock = self.w.focus_clock
        menu = d.QMenu()
        self.w.focus_menu(menu)
        menu.actions()[0].trigger()
        self.assertGreater(clock.remaining(),1498)
        self.assertLessEqual(clock.remaining(),1500)
        clock.pause()
        left = clock.remaining()
        pump()
        self.assertEqual(clock.remaining(),left)
        clock.resume()
        self.assertTrue(clock.timer.isActive())
        clock.cancel()
        self.assertEqual(clock.remaining(),0)
        clock.start(.04)
        pump(160)
        self.assertEqual(self.w.current_mood(),"success")
        self.assertIn("25 分钟",self.w.mascot_line)
        self.assertFalse(clock.timer.isActive())

    def test_defer(self):
        w = self.w
        w.fs_since = time.monotonic()
        w.fs_hidden = True
        self.assertTrue(w.receive_say("恢复工作", "success"))
        w.focus_done()
        self.assertTrue(w.focus_pending)
        self.assertFalse(w.speech_timer.isActive())
        w.fs_hidden = False
        w.fs_since = None
        w.flush_deferred()
        self.assertIn("25 分钟", w.mascot_line)
        w._say_done()
        self.assertEqual(w.mascot_line,"恢复工作")
        self.assertFalse(w.deferred)
        w.cfg["mascot_local"] = False
        self.assertFalse(w.receive_say("不要显示","error"))

    def test_limit(self):
        server = Announcements(self.w,self.w.receive_say)
        self.assertTrue(server.deliver(packet("完成")))
        self.assertTrue(server.deliver(packet("完成")))
        self.assertFalse(self.w._say_queue)
        for i in range(3):
            self.assertTrue(server.deliver(packet(str(i))))
        self.assertFalse(server.deliver(packet("第5条")))
        s2 = Announcements(self.w, lambda *_: True)
        self.assertTrue(all(s2.deliver(packet(str(i))) for i in range(5)))
        self.assertFalse(s2.deliver(packet("限流")))
        for data in (b"", b"restore", b"[]", b"\xff", b"{}", packet("x"*121), packet("a","bad"),
                     packet("a\x00b"), packet(" "*2048), packet(" \t ")):
            self.assertFalse(server.deliver(data))
        self.assertEqual(decode(packet("你好\n世界")),("你好 世界","notify"))

    def open_pipe(self):
        name = channel()+"_test_"+uuid.uuid4().hex
        server = Announcements(self.w, self.w.receive_say)
        self.assertTrue(server.listen(name))
        self.addCleanup(server.close)
        return name,server

    def test_fragments(self):
        name,server = self.open_pipe()
        sock = d.QLocalSocket()
        sock.connectToServer(name)
        self.assertTrue(sock.waitForConnected(1000))
        data = packet("restore 编译成功", "success")+b"\n"
        sock.write(data[:21])
        sock.flush()
        pump()
        self.assertFalse(self.w.speech_timer.isActive())
        sock.write(data[21:])
        sock.flush()
        pump(160)
        self.assertEqual(bytes(sock.readAll()), b"OK")
        self.assertEqual(self.w.mascot_line,"restore 编译成功")
        self.assertTrue(self.w.cfg["hide_taskbar"])
        self.assertTrue(self.w.cfg["hide_desktop_icons"])
        self.assertFalse(server.clients)

    def test_subprocess_cli(self):
        name,server = self.open_pipe()
        proc = QProcess()
        proc.setWorkingDirectory(str(base.root))
        # 子进程只替换管道名；真实命令行解析、消息发送、回执、退出码全部经过产品代码。
        code = ("import runpy,mascot_ipc;mascot_ipc.channel=lambda:"+repr(name)+
                ";runpy.run_path('nanmu_dock.pyw', run_name='__main__')")
        proc.start(sys.executable, ["-B","-c",code,"--say","AI 回复完成","--state","success"])
        loop = QEventLoop()
        proc.finished.connect(loop.quit)
        QTimer.singleShot(20000, loop.quit)
        loop.exec()
        self.assertEqual(proc.state(), QProcess.NotRunning)
        self.assertEqual(proc.exitCode(),0,bytes(proc.readAllStandardError()))
        self.assertEqual(self.w.mascot_line,"AI 回复完成")
        self.assertEqual(self.w.current_mood(),"success")


if __name__ == "__main__":
    unittest.main(verbosity=2)

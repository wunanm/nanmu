"""同一 Windows 用户下的本地播报。与旧版 show / restore 管道完全分离。"""
import json
import time
from collections import deque

import win32api
import win32con
import win32security
from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from mascot import STATES

MAX_BYTES = 1024


def channel():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
        return "NanmuDock_Say_v1_" + win32security.ConvertSidToStringSid(sid)
    finally:
        token.Close()


def decode(data):
    if len(data) > MAX_BYTES:
        raise ValueError("too large")
    obj = json.loads(data.decode("utf-8"))
    if not isinstance(obj, dict) or set(obj) != {"text", "state"}:
        raise ValueError("invalid fields")
    text, state = obj["text"], obj["state"]
    if not isinstance(text, str) or not isinstance(state, str) or state not in STATES:
        raise ValueError("invalid message")
    text = " ".join(text.split())
    if not 1 <= len(text) <= 120 or not text.isprintable():
        raise ValueError("invalid text")
    return text, state


def send(text, state="notify", name=None):
    """返回 0 表示入队、已延迟或已合并。2 参数错误，3 未连接，4 被拒绝或超时。"""
    try:
        data = json.dumps(dict(text=text, state=state), ensure_ascii=False).encode("utf-8")
        decode(data)
    except (TypeError, ValueError):
        return 2
    sock = QLocalSocket()
    sock.connectToServer(name or channel())
    if not sock.waitForConnected(600):
        return 3
    sock.write(data + b"\n")
    sock.flush()
    if not sock.bytesAvailable():
        sock.waitForReadyRead(1500)
    ok = bytes(sock.readAll()) == b"OK"
    sock.abort()
    return 0 if ok else 4


class Announcements(QLocalServer):
    def __init__(self, parent, receive, enabled=lambda: True):
        super().__init__(parent)
        self.enabled = enabled
        self.receive = receive
        self.setSocketOptions(QLocalServer.UserAccessOption)
        self.setMaxPendingConnections(8)
        self.newConnection.connect(self.accept_messages)
        self.recent = deque(maxlen=8)
        self.clients = set()

    def deliver(self, data):
        if not self.enabled():
            return False
        try:
            text, state = decode(data)
        except (ValueError, RecursionError):
            return False
        now = time.monotonic()
        if any((text, state) == pair and now - ts < 3 for ts, pair in self.recent):
            return True
        if sum(now - ts < 5 for ts, _ in self.recent) >= 5:
            return False
        if not self.receive(text, state):
            return False
        self.recent.append((now, (text, state)))
        return True

    def accept_messages(self):
        while self.hasPendingConnections():
            sock = self.nextPendingConnection()
            if len(self.clients) >= 8:
                sock.abort()
                sock.deleteLater()
                continue
            self.watch(sock)

    def watch(self, sock):
        self.clients.add(sock)
        sock.setReadBufferSize(MAX_BYTES + 2)
        timer = QTimer(sock, singleShot=True, interval=2000)
        timer.timeout.connect(sock.abort)

        def cleanup():
            self.clients.discard(sock)
            sock.deleteLater()

        def read():
            if not timer.isActive():
                return
            if not sock.canReadLine() and sock.bytesAvailable() <= MAX_BYTES:
                return
            timer.stop()
            data = bytes(sock.readAll())
            ok = data.endswith(b"\n") and b"\n" not in data[:-1] and self.deliver(data[:-1])
            sock.write(b"OK" if ok else b"NO")
            sock.disconnectFromServer()

        sock.disconnected.connect(cleanup)
        sock.readyRead.connect(read)
        timer.start()
        read()

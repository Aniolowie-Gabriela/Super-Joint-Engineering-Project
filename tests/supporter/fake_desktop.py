"""Atrapa pulpitu Windows: kolejność Z, WS_EX_TOPMOST, pierwszy plan, monitory. Nic nie dotyka prawdziwego pulpitu.

``FakeUser32``/``FakeKernel32`` podstawiamy za ``win32._user32``/``win32._kernel32``, więc testowane są też opakowania
ctypes. ``attach_qt`` odtwarza na atrapie to, co wtyczka Qt 6.12.1 robi na Windows (qwindowswindow.cpp):
  - zmiana flag (create -> setWindowFlags_sys -> initialize, w. 1010-1027): SetWindowPos(HWND_TOPMOST albo HWND_NOTOPMOST),
    i tylko wtedy, gdy flagi różnią się od zapamiętanych (w. 2601);
  - show (w. 2031-2041): ShowWindow(SW_SHOWNOACTIVATE);  hide (w. 1349): SetWindowPos(SWP_HIDEWINDOW | SWP_NOZORDER);
  - raise (w. 1355): SetWindowPos(HWND_TOP, SWP_NOACTIVATE).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

EU4, OTHER, SELF = 500, 600, os.getpid()
TOP, NOTOPMOST, TOPMOST = 0, -2, -1
TOPMOST_BIT = 0x8


@dataclass
class Win:
    hwnd: int
    pid: int
    rect: tuple[int, int, int, int]
    topmost: bool = False
    visible: bool = True
    iconic: bool = False
    title: str = ""
    ex: int = 0


@dataclass
class Desktop:
    show_raises: bool = True      # ShowWindow bez aktywacji: na górę swojej grupy albo bez zmiany kolejności
    topmost_again_raises: bool = True   # drugi HWND_TOPMOST: przesuwa na górę grupy albo nie robi nic
    z: list[Win] = field(default_factory=list)      # od góry
    foreground: int = 0
    exe: dict[int, str] = field(default_factory=lambda: {EU4: "eu4.exe", OTHER: "chrome.exe", SELF: "pythonw.exe"})
    calls: list[tuple] = field(default_factory=list)
    monitors: tuple = ((0, 0, 1920, 1080), (1920, 0, 3840, 1200))

    def get(self, hwnd) -> Win | None:
        hwnd = int(getattr(hwnd, "value", hwnd) or 0)
        return next((w for w in self.z if w.hwnd == hwnd), None)

    def _insert_top(self, w: Win) -> None:
        if w in self.z:
            self.z.remove(w)
        at = 0 if w.topmost else next((i for i, o in enumerate(self.z) if not o.topmost), len(self.z))
        self.z.insert(at, w)

    def add(self, w: Win) -> Win:
        self._insert_top(w)
        return w

    def destroy(self, hwnd: int) -> None:
        self.z = [w for w in self.z if w.hwnd != hwnd]
        if self.foreground == hwnd:
            self.foreground = 0

    def order(self, hwnd: int, after: int) -> None:
        """SetWindowPos bez SWP_NOZORDER, według dokumentacji."""
        w = self.get(hwnd)
        self.calls.append(("order", int(hwnd), after))
        if after == TOPMOST:
            if w.topmost and not self.topmost_again_raises:
                return
            w.topmost = True
        elif after == NOTOPMOST:
            if not w.topmost:
                return                       # „no effect if the window is already a non-topmost window”
            w.topmost = False
        self._insert_top(w)

    def show(self, hwnd: int) -> None:
        w = self.get(hwnd)
        w.visible = True
        if self.show_raises:
            self._insert_top(w)

    def activate(self, hwnd: int) -> None:
        """Klik albo SetForegroundWindow: okno idzie na górę SWOJEJ grupy."""
        w = self.get(hwnd)
        w.iconic = False
        self._insert_top(w)
        self.foreground = hwnd

    def minimize(self, hwnd: int, then: int) -> None:
        self.get(hwnd).iconic = True
        self.activate(then)

    def monitor(self, w: Win) -> int:
        def area(m):
            return max(0, min(w.rect[2], m[2]) - max(w.rect[0], m[0])) * max(0, min(w.rect[3], m[3]) - max(w.rect[1], m[1]))
        best = max(range(len(self.monitors)), key=lambda i: area(self.monitors[i]))
        return best + 1 if not w.iconic and area(self.monitors[best]) else 0

    def covered_by(self, hwnd: int) -> list[int]:
        """Widoczne okna, które leżą nad ``hwnd`` i go zasłaniają."""
        me, out = self.get(hwnd), []
        for w in self.z:
            if w is me:
                break
            a, b = w.rect, me.rect
            if w.visible and not w.iconic and a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                out.append(w.hwnd)
        return out


class FakeUser32:
    def __init__(self, d: Desktop) -> None:
        self.d = d

    def EnumWindows(self, proc, _l):
        for w in list(self.d.z):
            if not proc(w.hwnd, 0):
                return 0
        return 1

    def IsWindow(self, h): return self.d.get(h) is not None
    def IsWindowVisible(self, h): return bool((w := self.d.get(h)) and w.visible)
    def IsIconic(self, h): return bool((w := self.d.get(h)) and w.iconic)
    def GetForegroundWindow(self): return self.d.foreground
    def GetAncestor(self, h, _f): return h
    def GetAsyncKeyState(self, _k): return 0
    def AttachThreadInput(self, *_a): return 1
    def RegisterHotKey(self, *_a): return 1
    def UnregisterHotKey(self, *_a): return 1
    def SystemParametersInfoW(self, *_a): return 0

    def GetWindowThreadProcessId(self, h, ref):
        w = self.d.get(h)
        if ref is not None:
            ref._obj.value = w.pid if w else 0
        return w.pid * 10 if w else 0

    def GetWindowTextW(self, h, buf, _n):
        buf.value = self.d.get(h).title
        return len(buf.value)

    def GetClientRect(self, h, ref):
        w = self.d.get(h)
        if w is None:
            return 0
        r = ref._obj
        r.left = r.top = 0
        r.right, r.bottom = (0, 0) if w.iconic else (w.rect[2] - w.rect[0], w.rect[3] - w.rect[1])
        return 1

    def ClientToScreen(self, h, ref):
        w = self.d.get(h)
        ref._obj.x, ref._obj.y = (-32000, -32000) if w.iconic else w.rect[:2]
        return 1

    def SetForegroundWindow(self, h):
        self.d.activate(int(h))
        return 1

    def GetWindowLongPtrW(self, h, _i):
        w = self.d.get(h)
        return (w.ex | (TOPMOST_BIT if w.topmost else 0)) if w else 0

    def SetWindowLongPtrW(self, h, _i, style):
        w = self.d.get(h)
        if w:
            w.ex = style & ~TOPMOST_BIT      # tego bitu nie da się zmienić stylem
        return 1

    def MonitorFromWindow(self, h, _flag):
        w = self.d.get(h)
        return self.d.monitor(w) if w else 0

    def SetWindowPos(self, h, after, _x, _y, _w, _h, flags):
        assert flags & 0x10, "bez SWP_NOACTIVATE okno zabrałoby fokus grze"
        assert flags & 0x3 == 0x3, "tylko kolejność, bez ruszania położenia"
        self.d.order(int(h), int(after or 0))
        return 1


class FakeKernel32:
    def __init__(self, d: Desktop) -> None:
        self.d = d

    def OpenProcess(self, _a, _i, pid): return pid if pid in self.d.exe else 0
    def CloseHandle(self, _h): return 1
    def GetCurrentThreadId(self): return SELF * 10

    def QueryFullProcessImageNameW(self, h, _f, buf, _size):
        buf.value = "C:\\x\\" + self.d.exe[h]
        return 1


def attach_qt(monkeypatch, d: Desktop, overlay_class) -> None:
    """Python-owe show/hide/raise_/setWindowFlags/setGeometry nakładki odbijają się na atrapie jak w Qt 6.12.1."""
    applied: dict[int, bool] = {}
    events = d.calls

    def hwnd(w) -> int:
        return int(QWidget.winId(w))

    def show(w):
        was = QWidget.isVisible(w)
        QWidget.show(w)
        h = hwnd(w)
        want = bool(w.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        if d.get(h) is None:
            d.add(Win(h, SELF, (0, 0, 1, 1), visible=False))
            applied[h] = False
        if applied[h] != want:
            applied[h] = want
            d.order(h, TOPMOST if want else NOTOPMOST)
        if not was:
            events.append(("show", type(w).__name__))
            d.show(h)
        rect(w)

    def rect(w):
        if (x := d.get(hwnd(w))) is not None:
            g = w.geometry()
            x.rect = (g.x(), g.y(), g.x() + g.width(), g.y() + g.height())

    def hide(w):
        if QWidget.isVisible(w):
            events.append(("hide", type(w).__name__))
        QWidget.hide(w)
        if (x := d.get(hwnd(w))) is not None:
            x.visible = False
            if d.foreground == x.hwnd:
                d.foreground = 0

    def flags(w, f):
        visible = QWidget.isVisible(w)
        QWidget.setWindowFlags(w, f)          # Qt chowa okno; flagi trafiają do Windows dopiero przy show()
        if visible:
            events.append(("hide", type(w).__name__))
            if (x := d.get(hwnd(w))) is not None:
                x.visible = False
                if d.foreground == x.hwnd:
                    d.foreground = 0

    def raise_(w):
        QWidget.raise_(w)
        if d.get(hwnd(w)) is not None:
            d.order(hwnd(w), TOP)

    def geometry(w, *a):
        QWidget.setGeometry(w, *a)
        rect(w)

    for name, fn in (("show", show), ("hide", hide), ("setWindowFlags", flags), ("raise_", raise_),
                     ("setGeometry", geometry)):
        monkeypatch.setattr(overlay_class, name, fn, raising=False)

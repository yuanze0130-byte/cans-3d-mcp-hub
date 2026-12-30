"""Session-only, click-through viewport overlay. Runs on Max's Qt thread."""
import builtins
import ctypes as ct
from ctypes import wintypes
import math
import os
import time

import qtmax
from pymxs import runtime as rt
try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    from PySide2 import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt
Point = QtCore.QPointF
user = ct.windll.user32
COLORS = ("#FC7C08", "#089CFC", "#46DDA9", "#C598FF", "#FF6489")
LABELS = {"added": "创建", "geometryChanged": "编辑", "topologyChanged": "拓扑",
          "controllerOtherEvent": "变换", "materialOtherEvent": "材质",
          "materialStructured": "材质", "modelStructured": "修改器",
          "controllerStructured": "变换", "modelOtherEvent": "参数"}

# Keep the native callback short. Coalesce related events after the scene is idle.
REGISTER = """(
global cansSwarmQueue = #()
global cansSwarmListener
fn cansSwarmCollect kind handles = (
    if cansSwarmQueue.count < 64 do (
        for i = 1 to (amin handles.count 12) do (
            append cansSwarmQueue #(kind as string, handles[i])
        )
    )
)
cansSwarmListener = NodeEventCallback delay:80 added:cansSwarmCollect geometryChanged:cansSwarmCollect topologyChanged:cansSwarmCollect modelStructured:cansSwarmCollect modelOtherEvent:cansSwarmCollect controllerStructured:cansSwarmCollect controllerOtherEvent:cansSwarmCollect materialStructured:cansSwarmCollect materialOtherEvent:cansSwarmCollect
true
)"""


class Swarm(QtWidgets.QWidget):
    def __init__(self):
        super().__init__(qtmax.GetQMaxMainWindow(),
                         Qt.Tool | Qt.FramelessWindowHint | Qt.WindowTransparentForInput |
                         Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        for attr in (Qt.WA_TranslucentBackground, Qt.WA_TransparentForMouseEvents,
                     Qt.WA_ShowWithoutActivating):
            self.setAttribute(attr)
        self.setWindowTitle("CansSwarm-" + str(os.getpid()))
        self.winId()  # Hub discovers this native window even when idle.
        self.items = {}
        self.serial = 0
        self.count = 0
        self.bounds = None
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.tick)

    def start(self):
        rt.execute(REGISTER)
        self.timer.start(120)

    def stop(self):
        self.timer.stop()
        self.hide()
        self.setWindowTitle("")
        self.deleteLater()
        builtins._cans_swarm = None
        rt.execute("(if cansSwarmListener != undefined do cansSwarmListener.enabled = false; cansSwarmListener = undefined; cansSwarmQueue = #())")

    def add(self, handle, label, pos, when):
        if handle not in self.items:
            self.serial += 1
        index = self.items[handle][0] if handle in self.items else self.serial
        self.items[handle] = (index, label, pos, when)
        while len(self.items) > 6:
            del self.items[next(iter(self.items))]

    def preview(self):
        owner = self.parentWidget()
        if owner.isMinimized():
            owner.setWindowState(owner.windowState() & ~Qt.WindowMinimized)
        owner.raise_()
        owner.activateWindow()
        self.items.clear()
        for i, pos in enumerate(((.32,.42), (.56,.30), (.65,.59), (.40,.69))):
            self.add(-1-i, "预览  " + ("创建", "编辑", "变换", "材质")[i],
                     pos, time.monotonic() + 1.5 + i * .25)
        self.timer.start(30)

    def receive(self, now):
        if not len(rt.cansSwarmQueue):
            return
        events = rt.execute("(local batch = cansSwarmQueue; cansSwarmQueue = #(); batch)")
        changes = {}
        for kind, handle in events:
            if handle not in changes or kind == "added":
                changes[handle] = str(kind)
        for handle, kind in list(changes.items())[:6]:
            try:
                node = rt.getAnimByHandle(handle)
                if not rt.isValidNode(node):
                    continue
                old = self.items.get(handle)
                label = LABELS.get(kind, "编辑") + "  " + str(node.name)[:18]
                start = now
                if old and now - old[3] < .65:
                    start, label = old[3], old[1]
                self.add(handle, label, node.center, start)
                self.count += 1
            except Exception:
                continue

    def tick(self):
        try:
            now = time.monotonic()
            self.receive(now)
            self.items = {k:v for k,v in self.items.items() if now-v[3] < 2.8}
            if not self.items or self.parentWidget().isMinimized():
                self.hide()
                self.timer.setInterval(120)
                return
            self.timer.setInterval(33)
            view = wintypes.HWND(int(rt.viewport.getHWnd()))
            rect, pt = wintypes.RECT(), wintypes.POINT()
            if not (user.IsWindowVisible(view) and user.GetClientRect(view, ct.byref(rect))
                    and user.ClientToScreen(view, ct.byref(pt))):
                self.hide()
                return
            bounds = pt.x, pt.y, rect.right, rect.bottom
            if not self.isVisible() or bounds != self.bounds:
                self.bounds = bounds
                owner = self.parentWidget()
                user.ScreenToClient(wintypes.HWND(int(owner.winId())), ct.byref(pt))
                scale = owner.devicePixelRatioF()
                origin = owner.mapToGlobal(QtCore.QPoint(round(pt.x/scale), round(pt.y/scale)))
                self.setGeometry(origin.x(), origin.y(), round(rect.right/scale), round(rect.bottom/scale))
                self.show()
            self.frame = []
            rt.gw.setTransform(rt.matrix3(1))
            for handle, (idx, label, pos, start) in self.items.items():
                if handle > 0:
                    p = rt.gw.wTransPoint(pos)
                    x, y = p.x / rt.gw.getWinSizeX(), p.y / rt.gw.getWinSizeY()
                else:
                    x, y = pos
                if 0 <= x <= 1 and 0 <= y <= 1 and now >= start:
                    self.frame.append((idx, label, x*self.width(), y*self.height(), now-start))
            self.update()
        except Exception:
            import traceback
            traceback.print_exc()
            self.stop()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        try:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setFont(QtGui.QFont("Microsoft YaHei UI", 9, QtGui.QFont.Bold))
            occupied = []
            for idx, label, x, y, age in getattr(self, "frame", ()):
                color = QtGui.QColor(COLORS[(idx-1) % len(COLORS)])
                t = min(1., age/.65)
                painter.setOpacity(min(1., age*8, (2.8-age)*2))
                u = (1-t)**3
                angle = idx * 2.4
                tip = Point(x + 155*u*math.cos(angle), y + 115*u*math.sin(angle) - 30*math.sin(math.pi*t))
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QtGui.QPen(color, 1.6))
                if age < 1.25:
                    r = 5 + max(0., age-.65)*32
                    painter.drawEllipse(Point(x,y), r, r)
                    painter.drawLine(Point(x,y), tip)
                painter.setBrush(color)
                painter.setPen(QtGui.QPen(QtGui.QColor("#111111"), 1.8))
                arrow = QtGui.QPolygonF([tip+Point(a,b) for a,b in
                    [(0,0),(7,23),(12,14),(22,10)]])
                painter.drawPolygon(arrow)
                w = painter.fontMetrics().horizontalAdvance(label)+20
                box = QtCore.QRectF(max(2,min(tip.x()+16,self.width()-w-3)),
                                    max(2,min(tip.y()+19,self.height()-30)), w, 26)
                for step in range(1, 7):
                    if not any(box.intersects(other) for other in occupied):
                        break
                    offset = step * 31
                    box.moveTop(tip.y()+19+offset if tip.y()+49+offset < self.height()
                                else max(2, tip.y()-offset))
                occupied.append(box)
                if abs(box.top()-tip.y()) > 28:
                    painter.drawLine(tip+Point(12,14), box.center())
                painter.drawRoundedRect(box, 7, 7)
                painter.drawText(box, Qt.AlignCenter, label)
        finally:
            painter.end()


def control(action):
    current = getattr(builtins, "_cans_swarm", None)
    if action == "stop":
        if current:
            current.stop()
        return
    if not current:
        current = Swarm()
        try:
            current.start()
        except Exception:
            current.setWindowTitle("")
            current.deleteLater()
            raise
        builtins._cans_swarm = current
    if action == "preview":
        current.preview()

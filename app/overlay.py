"""PySide6 透明点击穿透浮层。只在内容变化时重绘，纯信号驱动（可跨线程）。"""
import ctypes
import html
import math
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QTextDocument
from PySide6.QtWidgets import QLabel, QWidget

from .vision.match import QUALITY_LABEL

WM_HOTKEY = 0x0312
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010

# 卡片底色：浅暖白，40% 不透明
CARD_BG = QColor(252, 248, 238, 102)
CARD_RADIUS = 12.0
PAD_X, PAD_Y = 10, 8

STYLE = """
QLabel#content { color: #3f3a30; font-size: 22px; background: transparent; }
"""

ICON_PX = 30


def _load_icon_urls(icons_dir) -> dict:
    urls = {}
    if not icons_dir:
        return urls
    d = Path(icons_dir)
    if not d.is_dir():
        return urls
    for p in d.glob("*.png"):
        urls[p.stem] = QUrl.fromLocalFile(str(p)).toString()
    return urls


def _icon(urls, cat):
    src = urls.get(cat)
    if not src:
        return ""
    return (f'<img src="{src}" width="{ICON_PX}" height="{ICON_PX}" '
            f'style="vertical-align:middle">')


def _card_html(recipe: dict, icon_urls: dict) -> str:
    name = html.escape(recipe["name"])
    tier = html.escape(recipe["tier"])
    badge = "" if recipe.get("verified") else '<span style="color:#c25b2e"> [未校对]</span>'
    lines = [f'<b style="color:#8a5a1f">{name}</b> · <b>{tier}</b>{badge}',
             f'厨具：<b style="color:#2b6ea6">{html.escape(recipe["utensil"])}</b>']
    examples = recipe.get("examples") or {}
    for s in recipe["slots"]:
        parts = [_icon(icon_urls, c) + html.escape(c) for c in s["any_of"]]
        cats = " / ".join(parts)
        q = s["min_quality"]
        exs = [examples[c] for c in s["any_of"] if examples.get(c)]
        ext = "".join(f"　例：{html.escape(e)}" for e in exs)
        lines.append(f'· {cats}　品质 <b style="color:#2f8f3f">{QUALITY_LABEL.get(q, q)}</b>{ext}')
    lines.append(f'力气 +{recipe.get("stamina") or "?"}')
    lines.append('<span style="color:#9a8f7d; font-size:15px">Ctrl+Alt+J 纠错</span>')
    return "<br>".join(lines)


class OverlaySignals(QObject):
    card = Signal(object)      # recipe dict 或 None
    rect = Signal(object)      # (x0,y0,x1,y1) 重设几何（跨线程排队到 Qt 线程）
    hotkey = Signal(int)       # RegisterHotKey 的 id
    toggle = Signal()          # 手动显隐请求（跨线程排队到 Qt 线程）
    quit = Signal()            # 退出请求（跨线程排队到 Qt 线程）


class Overlay(QWidget):
    def __init__(self, rect, hotkey_ids, icons_dir=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setObjectName("card")
        self.setStyleSheet(STYLE)
        self.icon_urls = _load_icon_urls(icons_dir)
        self._icons_dir = Path(icons_dir) if icons_dir else None
        self._icons_mtime = (self._icons_dir.stat().st_mtime
                             if self._icons_dir and self._icons_dir.is_dir() else 0)
        self.label = QLabel(self)
        self.label.setObjectName("content")
        self.label.setWordWrap(True)
        self._recipe = None
        self.set_rect(tuple(rect))
        self.signals = OverlaySignals()
        self.signals.card.connect(self._apply)
        self.signals.rect.connect(self.set_rect)
        self.signals.toggle.connect(self.toggle_manual)
        self.hotkey_ids = hotkey_ids
        self._current = None
        self.hidden_manually = False

    def _refresh_icons(self):
        if not self._icons_dir:
            return
        try:
            mtime = self._icons_dir.stat().st_mtime
        except OSError:
            return
        if mtime == self._icons_mtime:
            return
        self._icons_mtime = mtime
        self.icon_urls = _load_icon_urls(self._icons_dir)

    def paintEvent(self, event):
        # 纯 QWidget 子类不会自动绘制样式表背景，需手动画圆角半透明底
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(CARD_BG)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, CARD_RADIUS, CARD_RADIUS)

    def set_rect(self, rect):
        """rect=(x0,y0,x1,y1)：位置锚点 + 最大边界，窗口实际大小按内容收缩。"""
        x0, y0, x1, y1 = (int(v) for v in rect)
        self._bounds = (x0, y0, x1, y1)
        self.setGeometry(x0, y0, x1 - x0, y1 - y0)
        self.label.setGeometry(PAD_X, PAD_Y, (x1 - x0) - 2 * PAD_X, (y1 - y0) - 2 * PAD_Y)
        if self._recipe is not None and not self.hidden_manually:
            self._current = None
            self._apply(self._recipe)

    def _fit_size(self):
        """按文字实际尺寸收缩窗口，内容外只留 PAD 边距。"""
        x0, y0, x1, y1 = self._bounds
        max_w = max(80, (x1 - x0) - 2 * PAD_X)
        self.label.ensurePolished()
        doc = QTextDocument()
        doc.setDefaultFont(self.label.font())
        doc.setHtml(self._current)
        doc.setTextWidth(-1)
        text_w = max(40, min(max_w, math.ceil(doc.idealWidth())))
        doc.setTextWidth(text_w)
        text_h = math.ceil(doc.size().height())
        w = min(x1 - x0, text_w + 2 * PAD_X)
        h = min(y1 - y0, text_h + 2 * PAD_Y)
        self.setGeometry(x0, y0, w, h)
        self.label.setGeometry(PAD_X, PAD_Y, text_w, text_h)

    def set_card(self, recipe):
        self.signals.card.emit(recipe)

    def _apply(self, recipe):
        if recipe is None or self.hidden_manually:
            self._current = None
            self._recipe = None
            self.hide()
            return
        self._refresh_icons()
        new_html = _card_html(recipe, self.icon_urls)
        if new_html == self._current:
            return
        self._current = new_html
        self._recipe = recipe
        self.label.setText(new_html)
        self._fit_size()
        self.show()
        hwnd = int(self.winId())
        ctypes.windll.user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        ctypes.windll.user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                          SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)

    def toggle_manual(self):
        self.hidden_manually = not self.hidden_manually
        if self.hidden_manually:
            self.hide()
        return self.hidden_manually

    def nativeEvent(self, event_type, message):
        try:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in self.hotkey_ids:
                self.signals.hotkey.emit(int(msg.wParam))
                return True, 0
        except (ValueError, TypeError):
            pass
        return super().nativeEvent(event_type, message)

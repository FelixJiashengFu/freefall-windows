"""Click-through transparent virtual-desktop overlay for Guide & draw lines."""

from __future__ import annotations

import ctypes
import logging
import math
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

log = logging.getLogger(__name__)

NAMED_COLORS: dict[str, str] = {
    "red": "#ef4444",
    "orange": "#f97316",
    "yellow": "#eab308",
    "green": "#22c55e",
    "mint": "#34d399",
    "teal": "#14b8a6",
    "cyan": "#06b6d4",
    "blue": "#3b82f6",
    "indigo": "#6366f1",
    "purple": "#a855f7",
    "pink": "#ec4899",
    "brown": "#a16207",
    "gray": "#94a3b8",
    "white": "#f8fafc",
    "black": "#0f172a",
}

DEFAULT_FADE_MS = 6500
FADE_OUT_S = 1.2
MAX_VISIBLE_ITEMS = 24
MAX_KEPT_ITEMS = 8


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        out = float(val)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _item_opacity(item: DrawItem, now: float) -> float:
    if item.expires_at is None:
        return 1.0
    rem = item.expires_at - now
    if rem <= 0:
        return 0.0
    if rem < FADE_OUT_S:
        return max(0.0, min(1.0, rem / FADE_OUT_S))
    return 1.0


def resolve_color(spec: str | None, fallback: str = "#f97316") -> QtGui.QColor:
    if not spec:
        return QtGui.QColor(fallback)
    s = spec.strip().lower()
    if s in NAMED_COLORS:
        return QtGui.QColor(NAMED_COLORS[s])
    if s.startswith("#"):
        if len(s) == 9:
            # Protocol uses #RRGGBBAA; QColor expects #AARRGGBB.
            rgb, aa = s[1:7], s[7:9]
            c = QtGui.QColor(f"#{aa}{rgb}")
            if c.isValid():
                return c
        c = QtGui.QColor(s)
        if c.isValid():
            return c
    return QtGui.QColor(fallback)


@dataclass
class DrawItem:
    item_id: str
    verb: str
    data: dict[str, Any]
    keep: bool
    expires_at: float | None
    created_at: float = field(default_factory=time.monotonic)


class OverlayWindow(QtWidgets.QWidget):
    """Frameless transparent click-through overlay spanning the virtual desktop."""

    def __init__(self, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self._items: list[DrawItem] = []
        self._origin = QtCore.QPoint(0, 0)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowFlags(
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.WindowTransparentForInput
            | QtCore.Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self._sweep = QtCore.QTimer(self)
        self._sweep.setInterval(250)
        self._sweep.timeout.connect(self._expire_items)
        self._sweep.start()
        self._sync_geometry()

    def _sync_geometry(self) -> None:
        app = QtWidgets.QApplication.instance()
        if app is None:
            return
        screens = app.screens()
        if not screens:
            return
        vg = screens[0].virtualGeometry()
        if vg.width() > 0 and vg.height() > 0:
            self._origin = vg.topLeft()
            self.setGeometry(vg)

    def _apply_win32_exstyle(self) -> None:
        if sys.platform != "win32":
            return
        app = QtGui.QGuiApplication.instance()
        if app is not None and app.platformName() == "offscreen":
            return
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            gwl_exstyle = -20
            ws_ex_transparent = 0x00000020
            ws_ex_layered = 0x00080000
            ws_ex_noactivate = 0x08000000
            ex = user32.GetWindowLongW(hwnd, gwl_exstyle)
            user32.SetWindowLongW(hwnd, gwl_exstyle, ex | ws_ex_transparent | ws_ex_layered | ws_ex_noactivate)
        except (OSError, ValueError, RuntimeError) as exc:
            log.debug("Failed setting Win32 overlay exstyle: %s", exc)

    @property
    def item_count(self) -> int:
        return len(self._items)

    def add_draw(self, data: dict[str, Any]) -> None:
        verb = str(data.get("verb") or "").lower()
        if verb == "clear":
            self.clear()
            return
        if verb == "erase":
            target_id = data.get("id")
            if target_id:
                self._items = [it for it in self._items if it.item_id != target_id]
                if not self._items:
                    self.hide()
                else:
                    self.update()
            return

        keep = bool(data.get("keep", False))
        ttl_ms = data.get("ttl_ms")
        now = time.monotonic()
        expires_at = (
            None if keep else now + (float(ttl_ms) / 1000.0 if ttl_ms is not None else DEFAULT_FADE_MS / 1000.0)
        )
        item_id = str(data.get("id") or f"_anon_{uuid.uuid4().hex[:8]}")

        # Replace existing drawing with the same explicit @id.
        if data.get("id"):
            self._items = [it for it in self._items if it.item_id != item_id]

        if keep:
            kept = [it for it in self._items if it.keep]
            while len(kept) >= MAX_KEPT_ITEMS:
                oldest = kept.pop(0)
                self._items.remove(oldest)

        self._items.append(DrawItem(item_id=item_id, verb=verb, data=dict(data), keep=keep, expires_at=expires_at))
        while len(self._items) > MAX_VISIBLE_ITEMS:
            # Drop oldest non-kept first; otherwise oldest item.
            non_kept = next((it for it in self._items if not it.keep), self._items[0])
            self._items.remove(non_kept)

        self._sync_geometry()
        if not self.isVisible():
            self.show()
            self._apply_win32_exstyle()
        self.raise_()
        self.update()

    def clear(self) -> None:
        if not self._items:
            return
        self._items.clear()
        self.update()
        self.hide()

    def _expire_items(self) -> None:
        if not self._items:
            return
        now = time.monotonic()
        before = len(self._items)
        self._items = [it for it in self._items if it.expires_at is None or it.expires_at > now]
        if len(self._items) != before:
            if not self._items:
                self.hide()
            else:
                self.update()

    def _to_local_pt(self, px: float, py: float) -> QtCore.QPointF:
        """Convert physical global pixels into local logical Qt coordinates."""
        app = QtWidgets.QApplication.instance()
        dpr = max(1.0, float(self.devicePixelRatioF()))
        if app is not None:
            for scr in app.screens():
                sdpr = max(1.0, float(scr.devicePixelRatio()))
                g = scr.geometry()
                p_left = g.x() * sdpr
                p_top = g.y() * sdpr
                p_right = p_left + g.width() * sdpr
                p_bottom = p_top + g.height() * sdpr
                if p_left <= px <= p_right and p_top <= py <= p_bottom:
                    lx = g.x() + (px - p_left) / sdpr
                    ly = g.y() + (py - p_top) / sdpr
                    return QtCore.QPointF(lx - self._origin.x(), ly - self._origin.y())
        return QtCore.QPointF(px / dpr - self._origin.x(), py / dpr - self._origin.y())

    def _to_local_size(self, pw: float, ph: float) -> tuple[float, float]:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        return pw / dpr, ph / dpr

    def paintEvent(self, _event: QtGui.QPaintEvent) -> None:  # noqa: N802
        if not self._items:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing, True)

        now = time.monotonic()
        painter.save()
        for item in self._items:
            opacity = _item_opacity(item, now)
            if opacity <= 0.0:
                continue
            painter.setOpacity(opacity)
            self._draw_item(painter, item)
        painter.restore()

    def _draw_item(self, painter: QtGui.QPainter, item: DrawItem) -> None:
        d = item.data
        verb = item.verb
        color = resolve_color(d.get("color"))
        width = max(1.0, min(48.0, _safe_float(d.get("width"), 14.0 if verb == "marker" else 3.0)))

        if verb in ("box", "highlight", "ellipse"):
            pt = self._to_local_pt(_safe_float(d.get("x")), _safe_float(d.get("y")))
            w, h = self._to_local_size(_safe_float(d.get("w"), 40.0), _safe_float(d.get("h"), 30.0))
            rect = QtCore.QRectF(pt.x(), pt.y(), max(4.0, w), max(4.0, h))
            fill = QtGui.QColor(color)
            fill.setAlpha(42)
            pen = QtGui.QPen(color, width)
            painter.setPen(pen)
            painter.setBrush(fill)
            if verb == "ellipse":
                painter.drawEllipse(rect)
            else:
                painter.drawRoundedRect(rect, 8.0, 8.0)
            if d.get("text"):
                self._draw_badge_text(
                    painter, QtCore.QPointF(rect.left(), max(4.0, rect.top() - 28)), str(d["text"]), color
                )

        elif verb == "circle":
            c = self._to_local_pt(_safe_float(d.get("x")), _safe_float(d.get("y")))
            r, _ = self._to_local_size(_safe_float(d.get("r"), 24.0), 0)
            r = max(6.0, r)
            fill = QtGui.QColor(color)
            fill.setAlpha(36)
            painter.setPen(QtGui.QPen(color, width))
            painter.setBrush(fill)
            painter.drawEllipse(c, r, r)
            if d.get("text"):
                self._draw_badge_text(
                    painter, QtCore.QPointF(c.x() - r, max(4.0, c.y() - r - 30)), str(d["text"]), color
                )

        elif verb in ("line", "arrow"):
            p1 = self._to_local_pt(_safe_float(d.get("x1")), _safe_float(d.get("y1")))
            p2 = self._to_local_pt(_safe_float(d.get("x2")), _safe_float(d.get("y2")))
            pen = QtGui.QPen(color, width, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            if verb == "line" or d.get("straight"):
                painter.drawLine(p1, p2)
                tip_dir = QtCore.QPointF(p2.x() - p1.x(), p2.y() - p1.y())
            else:
                mid = QtCore.QPointF((p1.x() + p2.x()) / 2.0, (p1.y() + p2.y()) / 2.0)
                dx, dy = p2.x() - p1.x(), p2.y() - p1.y()
                ctrl = QtCore.QPointF(mid.x() - dy * 0.16, mid.y() + dx * 0.16)
                path = QtGui.QPainterPath(p1)
                path.quadTo(ctrl, p2)
                painter.drawPath(path)
                tip_dir = QtCore.QPointF(p2.x() - ctrl.x(), p2.y() - ctrl.y())

            if verb == "arrow":
                self._draw_arrowhead(painter, p2, tip_dir, color, width)
            if d.get("text"):
                mid = QtCore.QPointF((p1.x() + p2.x()) / 2.0, (p1.y() + p2.y()) / 2.0 - 16)
                self._draw_badge_text(painter, mid, str(d["text"]), color)

        elif verb in ("stroke", "pen", "marker"):
            raw_pts = d.get("points") or []
            valid_pts = [p for p in raw_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(valid_pts) >= 2:
                pts = [self._to_local_pt(_safe_float(p[0]), _safe_float(p[1])) for p in valid_pts]
                c = QtGui.QColor(color)
                if verb == "marker":
                    c.setAlpha(96)
                pen = QtGui.QPen(
                    c,
                    width,
                    QtCore.Qt.PenStyle.SolidLine,
                    QtCore.Qt.PenCapStyle.RoundCap,
                    QtCore.Qt.PenJoinStyle.RoundJoin,
                )
                painter.setPen(pen)
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                path = QtGui.QPainterPath(pts[0])
                for p in pts[1:]:
                    path.lineTo(p)
                painter.drawPath(path)

        elif verb == "step":
            pt = self._to_local_pt(_safe_float(d.get("x")), _safe_float(d.get("y")))
            step_num = str(d.get("step") or 1)
            r = 15.0
            painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2.0))
            painter.setBrush(color)
            painter.drawEllipse(pt, r, r)
            font = QtGui.QFont("Segoe UI", 11, QtGui.QFont.Weight.Bold)
            painter.setFont(font)
            painter.drawText(
                QtCore.QRectF(pt.x() - r, pt.y() - r, r * 2, r * 2), QtCore.Qt.AlignmentFlag.AlignCenter, step_num
            )
            if d.get("text"):
                self._draw_badge_text(painter, QtCore.QPointF(pt.x() + r + 8, pt.y() - 13), str(d["text"]), color)

        elif verb == "point":
            pt = self._to_local_pt(_safe_float(d.get("x")), _safe_float(d.get("y")))
            painter.setPen(QtGui.QPen(color, 3.0))
            painter.setBrush(QtGui.QColor(color.red(), color.green(), color.blue(), 60))
            painter.drawEllipse(pt, 18.0, 18.0)
            painter.setBrush(color)
            painter.drawEllipse(pt, 5.0, 5.0)
            if d.get("text"):
                self._draw_badge_text(painter, QtCore.QPointF(pt.x() + 24, pt.y() - 13), str(d["text"]), color)

        elif verb in ("label", "text"):
            pt = self._to_local_pt(_safe_float(d.get("x")), _safe_float(d.get("y")))
            self._draw_badge_text(painter, pt, str(d.get("text") or ""), color)

        elif verb in ("card", "answer"):
            text = str(d.get("text") or "").strip()
            if not text:
                return
            if "x" in d and "y" in d:
                pt = self._to_local_pt(_safe_float(d["x"]), _safe_float(d["y"]))
            else:
                pt = QtCore.QPointF(32.0, 32.0)
            self._draw_card(painter, pt, text, color, wide=(verb == "answer"))

    def _draw_arrowhead(
        self,
        painter: QtGui.QPainter,
        tip: QtCore.QPointF,
        direction: QtCore.QPointF,
        color: QtGui.QColor,
        width: float,
    ) -> None:
        angle = math.atan2(direction.y(), direction.x())
        size = max(11.0, width * 3.2)
        p_a = QtCore.QPointF(tip.x() - size * math.cos(angle - 0.45), tip.y() - size * math.sin(angle - 0.45))
        p_b = QtCore.QPointF(tip.x() - size * math.cos(angle + 0.45), tip.y() - size * math.sin(angle + 0.45))
        poly = QtGui.QPolygonF([tip, p_a, p_b])
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(poly)

    def _draw_badge_text(
        self,
        painter: QtGui.QPainter,
        pos: QtCore.QPointF,
        text: str,
        accent: QtGui.QColor,
    ) -> None:
        font = QtGui.QFont("Microsoft YaHei UI", 10, QtGui.QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = QtGui.QFontMetricsF(font)
        tw = min(420.0, fm.horizontalAdvance(text))
        th = fm.height()
        pad_x, pad_y = 10.0, 5.0
        box = QtCore.QRectF(
            max(8.0, min(pos.x(), max(8.0, self.width() - tw - pad_x * 2 - 8.0))),
            max(8.0, min(pos.y(), max(8.0, self.height() - th - pad_y * 2 - 8.0))),
            tw + pad_x * 2,
            th + pad_y * 2,
        )
        painter.setPen(QtGui.QPen(accent, 1.5))
        painter.setBrush(QtGui.QColor(15, 17, 23, 224))
        painter.drawRoundedRect(box, 8.0, 8.0)
        painter.setPen(QtGui.QColor("#f8fafc"))
        painter.drawText(
            box.adjusted(pad_x, pad_y, -pad_x, -pad_y),
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
            text,
        )

    def _draw_card(
        self,
        painter: QtGui.QPainter,
        pos: QtCore.QPointF,
        text: str,
        accent: QtGui.QColor,
        *,
        wide: bool,
    ) -> None:
        font = QtGui.QFont("Microsoft YaHei UI", 10)
        painter.setFont(font)
        max_w = 520.0 if wide else 360.0
        fm = QtGui.QFontMetricsF(font)
        bounds = fm.boundingRect(QtCore.QRectF(0, 0, max_w - 28, 800), QtCore.Qt.TextFlag.TextWordWrap, text)
        w = min(max_w, max(180.0, bounds.width() + 28))
        h = min(float(self.height()) - 40.0, max(56.0, bounds.height() + 24))
        x = max(12.0, min(pos.x(), max(12.0, self.width() - w - 12.0)))
        y = max(12.0, min(pos.y(), max(12.0, self.height() - h - 12.0)))
        rect = QtCore.QRectF(x, y, w, h)
        painter.setPen(QtGui.QPen(accent, 1.8))
        painter.setBrush(QtGui.QColor(15, 17, 23, 232))
        painter.drawRoundedRect(rect, 12.0, 12.0)
        painter.setPen(QtGui.QColor("#f1f5f9"))
        painter.drawText(rect.adjusted(14, 12, -14, -12), QtCore.Qt.TextFlag.TextWordWrap, text)

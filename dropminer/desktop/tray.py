"""Windows / masaüstü sistem tepsisi (system tray) ikonu ve bildirim köprüsü."""

from __future__ import annotations

import asyncio
import sys
import webbrowser
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QObject, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon


_TRAY_PALETTES = {
    "idle": ("#9146FF", "#53FC18", None),
    "active": ("#22C55E", "#53FC18", "#FFFFFF"),
    "fetching": ("#38BDF8", "#6366F1", "#FDE047"),
    "error": ("#EF4444", "#F59E0B", "#FEF08A"),
}


def _build_tray_icon(state: str = "idle") -> QIcon:
    c1, c2, dot_color = _TRAY_PALETTES.get(state, _TRAY_PALETTES["idle"])
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor(c1))
    grad.setColorAt(1.0, QColor(c2))

    painter.setBrush(grad)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, size - 8, size - 8, 16, 16)

    # Ortada stilize damla / drop simgesi
    path = QPainterPath()
    path.moveTo(32, 14)
    path.cubicTo(45, 30, 48, 37, 48, 42)
    path.arcTo(16, 26, 32, 26, 0, -180)
    path.cubicTo(16, 37, 19, 30, 32, 14)
    painter.setBrush(QColor("#0B0E14"))
    painter.drawPath(path)

    if dot_color:
        painter.setBrush(QColor(dot_color))
        painter.drawEllipse(42, 6, 16, 16)

    painter.end()
    return QIcon(pixmap)


class _TrayBridge(QObject):
    notify_signal = pyqtSignal(str, str)


class TrayIcon(QSystemTrayIcon):
    """Menüsü, durum rengi ve bildirimleriyle tepsi simgesi; masaüstü penceresi ve yalnız tepsi modu ortak kullanır."""

    def __init__(
        self,
        app: QApplication,
        *,
        open_items: list[tuple[str, Callable[[], object]]],
        loop: asyncio.AbstractEventLoop,
        on_start_all: Callable[[], object],
        on_stop_all: Callable[[], object],
        on_quit: Callable[[], None],
        get_tooltip: Callable[[], str],
        register_notifier: Callable[[Callable[[str, str], None]], None],
        get_state: Callable[[], str] | None = None,
    ) -> None:
        self._icons = {state: _build_tray_icon(state) for state in _TRAY_PALETTES}
        super().__init__(self._icons["idle"], app)
        self._state = "idle"
        self._get_tooltip = get_tooltip
        self._get_state = get_state
        self.setToolTip("streamdropminer — Hazır")

        self._menu = QMenu()
        for label, action in open_items:
            self._add(label, action)
        self._menu.addSeparator()
        self._add("Tümünü Başlat", lambda: asyncio.run_coroutine_threadsafe(on_start_all(), loop))  # type: ignore[arg-type]
        self._add("Tümünü Durdur", lambda: asyncio.run_coroutine_threadsafe(on_stop_all(), loop))  # type: ignore[arg-type]
        self._menu.addSeparator()
        self._add("Çıkış", lambda: (self.hide(), on_quit(), app.quit()))
        self.setContextMenu(self._menu)

        clicks = (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger)
        self.activated.connect(lambda reason: open_items[0][1]() if reason in clicks else None)

        # Bildirimler madencilik iş parçacığından gelir; sinyal onları arayüz iş parçacığına taşır
        self._bridge = _TrayBridge()
        self._bridge.notify_signal.connect(self.notify)
        register_notifier(self._bridge.notify_signal.emit)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(4000)

    def _add(self, label: str, action: Callable[[], object]) -> None:
        self._menu.addAction(label).triggered.connect(lambda: action())

    def notify(self, title: str, message: str, seconds: float = 6) -> None:
        self.showMessage(title, message, self.icon(), int(seconds * 1000))

    def _refresh(self) -> None:
        self.setToolTip(self._get_tooltip()[:120])
        state = self._get_state() if self._get_state is not None else self._state
        if state != self._state and state in self._icons:
            self._state = state
            self.setIcon(self._icons[state])


def run_tray(*, url: str, **options: Any) -> None:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    tray = TrayIcon(app, open_items=[("Paneli Aç (Tarayıcı)", lambda: webbrowser.open(url))], **options)
    tray.show()
    tray.notify("streamdropminer", "Arka planda çalışıyor. İkona tıklayıp paneli açabilirsiniz.", 3.5)
    app.exec()

"""Windows / masaüstü sistem tepsisi (system tray) ikonu ve bildirim köprüsü."""

from __future__ import annotations

import asyncio
import sys
import webbrowser
from typing import Callable

from PyQt6.QtCore import QObject, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap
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


def run_tray(
    *,
    url: str,
    loop: asyncio.AbstractEventLoop,
    on_start_all: Callable[[], object],
    on_stop_all: Callable[[], object],
    on_quit: Callable[[], None],
    get_tooltip: Callable[[], str],
    register_notifier: Callable[[Callable[[str, str], None]], None],
    get_state: Callable[[], str] | None = None,
) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    icons = {k: _build_tray_icon(k) for k in _TRAY_PALETTES}
    icon = icons["idle"]
    last_state = ["idle"]
    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip("streamdropminer — Hazır")

    menu = QMenu()
    open_act = QAction("Paneli Aç (Tarayıcı)", menu)
    open_act.triggered.connect(lambda: webbrowser.open(url))
    menu.addAction(open_act)

    menu.addSeparator()

    start_act = QAction("Tümünü Başlat", menu)
    start_act.triggered.connect(lambda: asyncio.run_coroutine_threadsafe(on_start_all(), loop))  # type: ignore[arg-type]
    menu.addAction(start_act)

    stop_act = QAction("Tümünü Durdur", menu)
    stop_act.triggered.connect(lambda: asyncio.run_coroutine_threadsafe(on_stop_all(), loop))  # type: ignore[arg-type]
    menu.addAction(stop_act)

    menu.addSeparator()

    quit_act = QAction("Çıkış", menu)

    def _quit() -> None:
        tray.hide()
        on_quit()
        app.quit()

    quit_act.triggered.connect(_quit)
    menu.addAction(quit_act)

    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: webbrowser.open(url)
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger)
        else None
    )

    bridge = _TrayBridge()
    bridge.notify_signal.connect(lambda title, msg: tray.showMessage(title, msg, icon, 6000))
    register_notifier(lambda title, msg: bridge.notify_signal.emit(title, msg))

    def _refresh_tray() -> None:
        tray.setToolTip(get_tooltip()[:120])
        if get_state is not None:
            st = get_state()
            if st != last_state[0] and st in icons:
                last_state[0] = st
                tray.setIcon(icons[st])

    timer = QTimer()
    timer.timeout.connect(_refresh_tray)
    timer.start(4000)

    tray.show()
    tray.showMessage("streamdropminer", "Arka planda çalışıyor. İkona tıklayıp paneli açabilirsiniz.", icon, 3500)
    app.exec()

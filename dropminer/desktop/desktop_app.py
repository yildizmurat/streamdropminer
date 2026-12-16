"""Windows ve Linux için yerel masaüstü penceresi (PyQt6-WebEngine + sistem tepsisi)."""

from __future__ import annotations

import asyncio
import sys
import webbrowser
from typing import Callable

from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QCloseEvent
from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu, QSystemTrayIcon
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PyQt6.QtWebEngineWidgets import QWebEngineView

from .tray import _build_tray_icon


class _DesktopBridge(QObject):
    notify_signal = pyqtSignal(str, str)


class _ExternalLinkPage(QWebEnginePage):
    def __init__(self, profile: QWebEngineProfile, local_prefix: str, parent: QObject | None = None) -> None:
        super().__init__(profile, parent)
        self._local_prefix = local_prefix

    def createWindow(self, _wtype: QWebEnginePage.WebWindowType) -> QWebEnginePage:
        popup = QWebEnginePage(self.profile(), self)

        def _open_ext(url: QUrl) -> None:
            text = url.toString()
            if text.startswith(("http://", "https://")) and not text.startswith(self._local_prefix):
                webbrowser.open(text)
            popup.deleteLater()

        popup.urlChanged.connect(_open_ext)
        return popup


class DesktopMainWindow(QMainWindow):
    def __init__(self, url: str, icon, *, has_tray: bool, on_minimized_to_tray: Callable[[], None], on_close_quit: Callable[[], None]) -> None:
        super().__init__()
        self._really_quit = False
        self._has_tray = has_tray
        self._on_minimized = on_minimized_to_tray
        self._on_close_quit = on_close_quit
        self._notified_hide = False
        self.setWindowTitle("streamdropminer — Düşük Kotalı Drop Madencisi")
        self.setWindowIcon(icon)
        self.resize(1280, 820)
        self.setMinimumSize(920, 620)
        self.setStyleSheet("background:#0B0E14;")

        profile = QWebEngineProfile("StreamDropMinerDesktop", self)
        page = _ExternalLinkPage(profile, url.rstrip("/"), self)
        self.view = QWebEngineView(self)
        self.view.setPage(page)
        self.view.setUrl(QUrl(url))
        self.setCentralWidget(self.view)

    def force_quit(self) -> None:
        self._really_quit = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._really_quit:
            event.accept()
            return
        if not self._has_tray:
            self._on_close_quit()
            event.accept()
            return
        event.ignore()
        self.hide()
        if not self._notified_hide:
            self._notified_hide = True
            self._on_minimized()


def run_desktop(
    *,
    url: str,
    loop: asyncio.AbstractEventLoop,
    on_start_all: Callable[[], object],
    on_stop_all: Callable[[], object],
    on_quit: Callable[[], None],
    get_tooltip: Callable[[], str],
    register_notifier: Callable[[Callable[[str, str], None]], None],
    get_state: Callable[[], str] | None = None,
    start_minimized: bool = False,
) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("streamdropminer")
    has_tray = QSystemTrayIcon.isSystemTrayAvailable()
    app.setQuitOnLastWindowClosed(not has_tray)

    icons = {k: _build_tray_icon(k) for k in ("idle", "active", "fetching", "error")}
    icon = icons["idle"]
    last_state = ["idle"]
    app.setWindowIcon(icon)
    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip("streamdropminer — Hazır")

    win = DesktopMainWindow(
        url,
        icon,
        has_tray=has_tray,
        on_minimized_to_tray=lambda: tray.showMessage(
            "streamdropminer",
            "Uygulama sistem tepsisine küçültüldü ve arka planda çalışmaya devam ediyor.",
            icon,
            3000,
        ),
        on_close_quit=lambda: (on_quit(), app.quit()),
    )

    def _show_window() -> None:
        win.showNormal()
        win.raise_()
        win.activateWindow()

    menu = QMenu()
    show_act = QAction("Pencereyi Göster", menu)
    show_act.triggered.connect(_show_window)
    menu.addAction(show_act)

    browser_act = QAction("Tarayıcıda Aç", menu)
    browser_act.triggered.connect(lambda: webbrowser.open(url))
    menu.addAction(browser_act)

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
        win.force_quit()
        app.quit()

    quit_act.triggered.connect(_quit)
    menu.addAction(quit_act)

    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: _show_window()
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger)
        else None
    )

    bridge = _DesktopBridge()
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
    if start_minimized and has_tray:
        win.hide()
    else:
        win.show()
    app.exec()

"""Windows ve Linux için yerel masaüstü penceresi (PyQt6-WebEngine + sistem tepsisi)."""

from __future__ import annotations

import sys
import webbrowser
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QObject, QUrl
from PyQt6.QtGui import QCloseEvent, QIcon
from PyQt6.QtWidgets import QApplication, QMainWindow, QSystemTrayIcon
from PyQt6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView

from .tray import TrayIcon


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
    def __init__(
        self,
        url: str,
        icon: QIcon,
        *,
        has_tray: bool,
        on_minimized_to_tray: Callable[[], None],
        on_close_quit: Callable[[], None],
        on_download: Callable[[str], None],
    ) -> None:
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
        self.setStyleSheet("background:#0C0F14;")

        profile = QWebEngineProfile("StreamDropMinerDesktop", self)
        profile.downloadRequested.connect(self._save_download)
        self._on_download = on_download
        page = _ExternalLinkPage(profile, url.rstrip("/"), self)
        self.view = QWebEngineView(self)
        self.view.setPage(page)
        # Paneldeki "Kodu kopyala" düğmesi panoya yazabilsin
        page.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)
        self.view.setUrl(QUrl(url))
        self.setCentralWidget(self.view)

    def _save_download(self, item: QWebEngineDownloadRequest) -> None:
        """Paneldeki indirmeler (tanılama dosyası) İndirilenler klasörüne kaydedilir; Qt izin verilmezse yok sayar."""
        path = f"{item.downloadDirectory()}/{item.downloadFileName()}"
        item.isFinishedChanged.connect(lambda: self._on_download(path) if item.isFinished() else None)
        item.accept()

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


def run_desktop(*, url: str, on_quit: Callable[[], None], start_minimized: bool = False, **options: Any) -> None:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("streamdropminer")
    has_tray = QSystemTrayIcon.isSystemTrayAvailable()
    app.setQuitOnLastWindowClosed(not has_tray)

    def show_window() -> None:
        win.showNormal()
        win.raise_()
        win.activateWindow()

    def leave() -> None:
        on_quit()
        win.force_quit()

    tray = TrayIcon(
        app,
        open_items=[("Pencereyi Göster", show_window), ("Tarayıcıda Aç", lambda: webbrowser.open(url))],
        on_quit=leave,
        **options,
    )
    app.setWindowIcon(tray.icon())
    win = DesktopMainWindow(
        url,
        tray.icon(),
        has_tray=has_tray,
        on_minimized_to_tray=lambda: tray.notify(
            "streamdropminer", "Uygulama sistem tepsisine küçültüldü ve arka planda çalışmaya devam ediyor.", 3
        ),
        on_close_quit=lambda: (on_quit(), app.quit()),
        on_download=lambda path: tray.notify("streamdropminer", f"Kaydedildi: {path}"),
    )
    tray.show()
    if not (start_minimized and has_tray):
        win.show()
    app.exec()

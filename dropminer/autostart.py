"""İşletim sistemi başlangıcına ekleme (Windows Registry / Linux XDG autostart) ve tek-örnek kilidi."""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path
from typing import IO, Any

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "streamdropminer"


def _launch_command(*, minimized_tray: bool = False) -> str:
    extra = " --tray" if minimized_tray else ""
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return f'"{exe}" --desktop{extra}'
    project_root = Path(__file__).resolve().parent.parent
    main_py = project_root / "main.py"
    py_exe = Path(sys.executable).resolve()
    if sys.platform == "win32":
        pyw = py_exe.with_name("pythonw.exe")
        if pyw.exists():
            py_exe = pyw
    return f'"{py_exe}" "{main_py}" --desktop{extra}'


def set_os_autostart(enabled: bool, *, minimized_tray: bool = False) -> tuple[bool, str | None]:
    """Windows HKCU Run anahtarını veya Linux ~/.config/autostart/.desktop dosyasını günceller."""
    cmd = _launch_command(minimized_tray=minimized_tray)
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                else:
                    with contextlib.suppress(FileNotFoundError):
                        winreg.DeleteValue(key, RUN_VALUE_NAME)
            return True, None
        except OSError as exc:
            return False, f"Windows başlangıç kaydı güncellenemedi: {exc}"

    if sys.platform.startswith("linux"):
        try:
            cfg_home = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
            desktop_file = cfg_home / "autostart" / "streamdropminer.desktop"
            if enabled:
                desktop_file.parent.mkdir(parents=True, exist_ok=True)
                content = (
                    "[Desktop Entry]\n"
                    "Type=Application\n"
                    "Name=streamdropminer\n"
                    "Comment=Low-bandwidth stream drop miner\n"
                    f"Exec={cmd}\n"
                    "Terminal=false\n"
                    "X-GNOME-Autostart-enabled=true\n"
                )
                desktop_file.write_text(content, encoding="utf-8")
            else:
                desktop_file.unlink(missing_ok=True)
            return True, None
        except OSError as exc:
            return False, f"Linux autostart dosyası güncellenemedi: {exc}"

    return False, "Bu işletim sisteminde otomatik başlangıç kaydı desteklenmiyor."


class InstanceLock:
    """Aynı veri klasörü üzerinde birden fazla streamdropminer çalışmasını önleyen dosya kilidi."""

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = lock_path
        self._fp: IO[Any] | None = None

    def acquire(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fp = open(self.lock_path, "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                fp.seek(0)
                if self.lock_path.stat().st_size == 0:
                    fp.write(b"0")
                    fp.flush()
                    fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fp.close()
            return False
        self._fp = fp
        with contextlib.suppress(OSError):
            fp.seek(0)
            fp.write(f"{os.getpid():<16}\n".encode("ascii"))
            fp.flush()
        return True

    def release(self) -> None:
        fp = self._fp
        self._fp = None
        if fp is None:
            return
        with contextlib.suppress(OSError):
            if sys.platform == "win32":
                import msvcrt

                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            fp.close()

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
import sys
from pathlib import Path
from typing import Any

from .models import AppConfig, ClaimedRecord, QueueItem

if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_protect(raw: bytes) -> bytes | None:
    if sys.platform != "win32":
        return None
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            ctypes.c_wchar_p,
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptProtectData.restype = ctypes.wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        in_blob = _DataBlob(len(raw), ctypes.create_string_buffer(raw, len(raw)))
        out_blob = _DataBlob()
        if not crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "StreamDropMinerSession",
            None,
            None,
            None,
            0x01,  # CRYPTPROTECT_UI_FORBIDDEN
            ctypes.byref(out_blob),
        ):
            return None
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
    except Exception:
        return None


def _dpapi_unprotect(enc: bytes) -> bytes | None:
    if sys.platform != "win32":
        return None
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptUnprotectData.restype = ctypes.wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        in_blob = _DataBlob(len(enc), ctypes.create_string_buffer(enc, len(enc)))
        out_blob = _DataBlob()
        if not crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            0x01,
            ctypes.byref(out_blob),
        ):
            return None
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
    except Exception:
        return None


def _restrict_permissions(path: Path) -> None:
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    _restrict_permissions(tmp)
    tmp.replace(path)


class LocalStore:
    """Yapılandırma, oturum (Windows'ta DPAPI ile şifreli) ve istatistik deposu."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or DATA_DIR
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self.sessions_path = self.data_dir / "sessions.dat"
        self.stats_path = self.data_dir / "stats.json"
        self.history_path = self.data_dir / "claimed_history.json"
        self.queue_path = self.data_dir / "queue.json"
        self.sub_rewards_state_path = self.data_dir / "sub_rewards_state.json"
        self.log_path = self.data_dir / "streamdropminer.log"
        self.sessions_encrypted = False

    def load_config(self) -> AppConfig:
        if not self.config_path.exists():
            cfg = AppConfig()
            self.save_config(cfg)
            return cfg
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            cfg = AppConfig.model_validate(raw)
            defaults = AppConfig().enabled_platforms
            for k, v in defaults.items():
                cfg.enabled_platforms.setdefault(k, v)
            return cfg
        except Exception:
            return AppConfig()

    def save_config(self, config: AppConfig) -> None:
        _atomic_write_text(
            self.config_path,
            json.dumps(config.model_dump(mode="json"), indent=2, ensure_ascii=False),
        )

    def load_sessions(self) -> dict[str, dict[str, Any]]:
        if not self.sessions_path.exists():
            return {}
        try:
            envelope = json.loads(self.sessions_path.read_text(encoding="utf-8"))
            encoding = envelope.get("encoding")
            payload = envelope.get("payload", "")
            if encoding == "dpapi_b64":
                decrypted = _dpapi_unprotect(base64.b64decode(payload))
                if decrypted is None:
                    return {}
                self.sessions_encrypted = True
                data = json.loads(decrypted.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            if encoding == "plain" and isinstance(payload, dict):
                self.sessions_encrypted = False
                return payload
        except Exception:
            return {}
        return {}

    def save_sessions(self, sessions: dict[str, dict[str, Any]]) -> None:
        raw_bytes = json.dumps(sessions, ensure_ascii=False).encode("utf-8")
        protected = _dpapi_protect(raw_bytes)
        if protected is not None:
            envelope: dict[str, Any] = {
                "version": 1,
                "encoding": "dpapi_b64",
                "payload": base64.b64encode(protected).decode("ascii"),
            }
            self.sessions_encrypted = True
        else:
            envelope = {
                "version": 1,
                "encoding": "plain",
                "payload": sessions,
            }
            self.sessions_encrypted = False
        _atomic_write_text(self.sessions_path, json.dumps(envelope, indent=2, ensure_ascii=False))

    def load_stats(self) -> dict[str, dict[str, Any]]:
        if not self.stats_path.exists():
            return {}
        try:
            raw = json.loads(self.stats_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def save_stats(self, raw: dict[str, dict[str, Any]]) -> None:
        _atomic_write_text(self.stats_path, json.dumps(raw, indent=2, ensure_ascii=False))

    def load_claimed_history(self) -> list[ClaimedRecord]:
        if not self.history_path.exists():
            return []
        try:
            raw = json.loads(self.history_path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return []
            return [ClaimedRecord.model_validate(item) for item in raw[-200:]]
        except Exception:
            return []

    def append_claimed(self, record: ClaimedRecord) -> None:
        items = self.load_claimed_history()
        items.append(record)
        _atomic_write_text(
            self.history_path,
            json.dumps([i.model_dump(mode="json") for i in items[-200:]], indent=2, ensure_ascii=False),
        )

    def load_queue(self) -> list[QueueItem]:
        if not self.queue_path.exists():
            return []
        try:
            raw = json.loads(self.queue_path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return []
            items: list[QueueItem] = []
            for row in raw:
                item = QueueItem.model_validate(row)
                # Önceki oturumda 'live' kalan öğeleri yeniden başlatıldığında sıraya geri al
                if item.status == "live":
                    item.status = "queued"
                items.append(item)
            return items
        except Exception:
            return []

    def save_queue(self, items: list[QueueItem]) -> None:
        _atomic_write_text(
            self.queue_path,
            json.dumps([i.model_dump(mode="json") for i in items], indent=2, ensure_ascii=False),
        )

    def load_sub_rewards_state(self) -> dict[str, list[str]]:
        if not self.sub_rewards_state_path.exists():
            return {"seen": [], "dismissed": []}
        try:
            raw = json.loads(self.sub_rewards_state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                seen = [str(x) for x in raw.get("seen") or []][-1000:]
                dismissed = [str(x) for x in raw.get("dismissed") or []][-1000:]
                return {"seen": seen, "dismissed": dismissed}
        except Exception:
            pass
        return {"seen": [], "dismissed": []}

    def save_sub_rewards_state(self, seen: set[str], dismissed: set[str]) -> None:
        _atomic_write_text(
            self.sub_rewards_state_path,
            json.dumps(
                {"seen": sorted(seen)[-1000:], "dismissed": sorted(dismissed)[-1000:]},
                indent=2,
                ensure_ascii=False,
            ),
        )

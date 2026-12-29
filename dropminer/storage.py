from __future__ import annotations

import base64
import contextlib
import ctypes
import ctypes.wintypes
import json
import os
import sys
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from .models import AppConfig, ClaimedRecord, DailyStats, QueueItem, keep_valid

Row = TypeVar("Row", bound=BaseModel)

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


def _read_rows(model: type[Row], raw: Any) -> list[Row]:
    """Listeden okunabilen satırları alır; tek bozuk satır bütün geçmişi ya da kuyruğu sildirmez."""
    rows: list[Row] = []
    for item in raw if isinstance(raw, list) else []:
        with contextlib.suppress(ValidationError):
            rows.append(model.model_validate(item))
    return rows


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
        self.daily_path = self.data_dir / "daily_stats.json"
        self.sub_rewards_state_path = self.data_dir / "sub_rewards_state.json"
        self.log_path = self.data_dir / "streamdropminer.log"
        self.sessions_encrypted = False
        self.problems: list[str] = []  # açılışta okunamayanlar; motor bunları günlüğe yazar
        self._written: dict[Path, int] = {}  # dosya -> son yazılan içeriğin özeti

    def _write_changed(self, path: Path, text: str) -> None:
        """Düzenli kayıtlar değişmediyse dosyaya dokunmaz (SD karttan çalışan cihazlarda yazma ömrü için)."""
        if self._written.get(path) == hash(text) and path.exists():
            return
        _atomic_write_text(path, text)
        self._written[path] = hash(text)

    def _set_aside(self, path: Path) -> str:
        """Okunamayan dosyanın bir kopyasını saklar; üzerine yazılınca içeriği kaybolmasın."""
        backup = path.with_name(f"{path.stem}.bozuk{path.suffix}")
        with contextlib.suppress(OSError):
            backup.write_bytes(path.read_bytes())
            _restrict_permissions(backup)
        return backup.name

    def load_config(self) -> AppConfig:
        if not self.config_path.exists():
            cfg = AppConfig()
            self.save_config(cfg)
            return cfg
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            raw.setdefault("setup_done", True)  # sihirbazdan önceki sürümden gelen kurulum
            raw, dropped = keep_valid(AppConfig, raw)
            cfg = AppConfig.model_validate(raw)
        except Exception:
            self.problems.append(f"Ayar dosyası okunamadı, varsayılan ayarlarla açıldı. Eskisi: data/{self._set_aside(self.config_path)}")
            return AppConfig()
        if dropped:
            copy = self._set_aside(self.config_path)
            self.problems.append(f"Geçersiz ayarlar varsayılana döndü: {', '.join(dropped)}. Dosyanın önceki hali: data/{copy}")
        for name, enabled in AppConfig().enabled_platforms.items():
            cfg.enabled_platforms.setdefault(name, enabled)
        return cfg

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
                    self.problems.append(
                        "Kayıtlı oturumlar açılamadı: dosya başka bir Windows hesabında ya da bilgisayarda şifrelenmiş. "
                        f"Hesaplarınıza yeniden giriş yapın. Kopyası: data/{self._set_aside(self.sessions_path)}"
                    )
                    return {}
                self.sessions_encrypted = True
                data = json.loads(decrypted.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            if encoding == "plain" and isinstance(payload, dict):
                self.sessions_encrypted = False
                return payload
        except Exception:
            self.problems.append("Oturum dosyası okunamadı. Hesaplarınıza yeniden giriş yapın.")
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

    def load_json(self, name: str, default: Any) -> Any:
        try:
            raw = json.loads((self.data_dir / name).read_text(encoding="utf-8"))
            return raw if isinstance(raw, type(default)) else default
        except Exception:
            return default

    def save_json(self, name: str, data: Any) -> None:
        _atomic_write_text(self.data_dir / name, json.dumps(data, indent=2, ensure_ascii=False))

    def load_stats(self) -> dict[str, dict[str, Any]]:
        if not self.stats_path.exists():
            return {}
        try:
            raw = json.loads(self.stats_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def save_stats(self, raw: dict[str, dict[str, Any]]) -> None:
        self._write_changed(self.stats_path, json.dumps(raw, indent=2, ensure_ascii=False))

    def load_daily(self) -> dict[str, DailyStats]:
        try:
            raw = json.loads(self.daily_path.read_text(encoding="utf-8"))
            days: dict[str, DailyStats] = {}
            for day, row in raw.items():
                with contextlib.suppress(ValidationError):
                    days[str(day)] = DailyStats.model_validate(row)
            return days
        except Exception:
            return {}

    def save_daily(self, days: dict[str, DailyStats]) -> None:
        recent = {day: days[day].model_dump() for day in sorted(days)[-30:]}
        self._write_changed(self.daily_path, json.dumps(recent, indent=2))

    def load_claimed_history(self) -> list[ClaimedRecord]:
        if not self.history_path.exists():
            return []
        try:
            raw = json.loads(self.history_path.read_text(encoding="utf-8"))
            # Bir drop aynı hesapta iki kez alınamaz; eski sürümün yazdığı tekrarlar burada ayıklanır.
            # Bir kampanyada aynı adlı ayrı ödüller olabildiği için ad, yalnızca kimliksiz eski kayıtlarda ölçüttür.
            unique: dict[tuple[str, ...], ClaimedRecord] = {}
            for rec in _read_rows(ClaimedRecord, raw):
                names = (rec.platform, rec.campaign_name, rec.game_name, rec.reward_name)
                unique.setdefault((rec.platform, rec.reward_id) if rec.reward_id else names, rec)
            return list(unique.values())[-200:]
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
            items = _read_rows(QueueItem, json.loads(self.queue_path.read_text(encoding="utf-8")))
            for item in items:
                # Önceki oturumda 'live' kalan öğeleri yeniden başlatıldığında sıraya geri al
                if item.status == "live":
                    item.status = "queued"
            return items
        except Exception:
            return []

    def save_queue(self, items: list[QueueItem]) -> None:
        self._write_changed(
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

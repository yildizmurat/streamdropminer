"""Panel dosyalarının birbiriyle tutarlılığı: çeviriler, düğme karşılıkları ve öğe kimlikleri."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import get_args

from fastapi.testclient import TestClient

from dropminer.engine import MinerEngine
from dropminer.models import AppConfig, Connection, PlatformState, PriorityMode
from dropminer.storage import LocalStore
from dropminer.web.server import create_app

STATIC = Path(__file__).resolve().parent.parent / "dropminer" / "web" / "static"
SCRIPTS = ("ui-core.js", "views.js", "settings.js", "login.js", "app.js")


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


class PanelConsistencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.html = _read("index.html")
        self.js = {name: _read(name) for name in SCRIPTS}
        self.all_js = "\n".join(self.js.values())
        i18n = _read("i18n.js")
        self.lang_count = len(re.findall(r'\{ code: "', i18n))
        self.strings = {
            key: json.loads(row)
            for key, row in re.findall(r"^    ([a-z_0-9]+): (\[.*\]),$", i18n, flags=re.MULTILINE)
        }

    def test_every_string_is_translated(self) -> None:
        self.assertEqual(self.lang_count, 8)
        self.assertGreater(len(self.strings), 200)
        for key, row in self.strings.items():
            with self.subTest(key=key):
                self.assertEqual(len(row), self.lang_count)
                self.assertTrue(all(text.strip() for text in row))
                placeholders = {frozenset(re.findall(r"\{(\w+)\}", text)) for text in row}
                self.assertEqual(len(placeholders), 1, "dillerde farklı yer tutucular var")

    def test_used_keys_exist(self) -> None:
        used = set(re.findall(r'data-i18n(?:-title|-placeholder)?="([a-z_0-9]+)"', self.html))
        used |= set(re.findall(r'\bt\("([a-z_0-9]+)"', self.all_js))
        # t(koşul ? "a" : "b") biçimindeki anahtarlar
        for call in re.findall(r"\bt\(([^()`]*\?[^()`]*)", self.all_js):
            used |= set(re.findall(r'[?:]\s*"([a-z_0-9]+)"', call))
        modes = [m.value for m in PriorityMode]
        used |= {f"state_{s.value}" for s in PlatformState}
        used |= {f"mode_{m}" for m in modes} | {f"mode_{m}_hint" for m in modes}
        used |= {f"attention_{k}" for k in ("auth", "challenge", "rate_limit", "connection")}
        used |= {f"acc_mode_{m}" for m in ("drops", "drops_points", "points")}
        used |= {f"conn_{c or 'general'}" for c in get_args(Connection)} | {f"vpn_{s}" for s in ("starting", "ready", "error")}
        used |= {f"group_{g}" for g in ("sleep", "daily_summary", "remote")}
        used |= {f"q_{s}" for s in ("queued", "live", "paused", "retry", "finished", "stopped")}
        used |= {f"tier_{x}" for x in ("full", "drops_live", "watchlist")}
        used |= {f"ws_{x}" for x in ("online", "connecting", "reconnecting", "locked")}
        used |= {f"page_{x}" for x in re.findall(r'id="page-(\w+)"', self.html)}
        settings = self.js["settings.js"]
        used |= {f"set_{k}" for k in self._setting_keys()}
        used |= set(re.findall(r'"((?:opt|theme|u)_\w+)"', settings))
        used |= {f"nav_set_{k}" for k in json.loads(re.search(r"const NAV = (\[.*?\]);", settings).group(1))}
        self.assertEqual(sorted(used - self.strings.keys()), [])

    def _setting_keys(self) -> set[str]:
        settings = self.js["settings.js"]
        keys = set(re.findall(r'\b(?:toggle|number|text|time|list|select)\("(\w+)"', settings))
        return keys | {"language", "reference_bitrate_mbps", "debug_dump", "reset_stats", "test_notification"}

    def test_every_config_field_is_reachable(self) -> None:
        elsewhere = {"priority_mode", "priority_games", "excluded_games", "enabled_platforms", "extra_accounts", "account_settings", "game_lists", "setup_done", "platform_data_modes", "telegram_allowed_users", "steam_profile", "steam_api_key"}
        keys = self._setting_keys() - {"debug_dump", "reset_stats", "test_notification"}
        self.assertEqual(keys | elsewhere, set(AppConfig.model_fields))

    def test_every_button_has_a_handler(self) -> None:
        markup = self.html + self.all_js
        actions = set(re.findall(r'data-action="([a-z-]+)"', markup))
        actions |= set(re.findall(r', "([a-z]+-[a-z]+)"\)(?=\)| :)', self.js["views.js"]))  # segments()/pills() son argümanı
        actions |= set(re.findall(r'\bbutton\("([a-z-]+)"', self.js["views.js"] + self.js["settings.js"]))  # sıra, hesap ve Telegram izin düğmeleri
        actions |= set(re.findall(r'action: "([a-z-]+)"', self.js["settings.js"]))
        table = self.js["app.js"].split("const ACTIONS = {", 1)[1].split("\n  };", 1)[0]
        handlers = {a or b for a, b in re.findall(r'^    (?:"([a-z-]+)"|(\w+)):', table, flags=re.MULTILINE)}
        self.assertEqual(sorted(actions - handlers), [])
        self.assertEqual(sorted(handlers - actions), [])

    def test_every_looked_up_id_exists(self) -> None:
        ids = set(re.findall(r'\bid="([\w-]+)"', self.html))
        looked_up = set(re.findall(r'(?:\$|onInput|setStatus)\("([\w-]+)"', self.all_js))
        self.assertEqual(sorted(looked_up - ids), [])

    def test_mini_app_never_asks_for_full_screen(self) -> None:
        self.assertIn('call("exit_fullscreen")', self.js["app.js"])
        self.assertNotIn("request_fullscreen", self.all_js)

    def test_service_worker_caches_every_script(self) -> None:
        worker = _read("sw.js")
        for src in re.findall(r'(?:src|href)="(/static/[\w.-]+\.(?:js|css))"', self.html):
            self.assertIn(f'"{src}"', worker)


class DesktopAndServerTests(unittest.TestCase):
    def test_own_options_are_not_passed_to_qt(self) -> None:
        # Qt "--platform twitch" seçeneğini kendi üstüne alıp giriş penceresini çökertiyordu
        for path in (STATIC.parent.parent / "desktop").glob("*.py"):
            for args in re.findall(r"QApplication\((sys\.argv[^)]*)\)", path.read_text(encoding="utf-8")):
                self.assertEqual(args, "sys.argv[:1]", path.name)

    def test_panel_files_are_revalidated_after_an_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(MinerEngine(store=LocalStore(Path(tmp)))))
            for url in ("/", "/static/views.js", "/sw.js"):
                res = client.get(url)
                self.assertEqual((res.status_code, res.headers.get("cache-control")), (200, "no-cache"), url)
            self.assertEqual(client.get("/static/views.js", headers={"If-None-Match": client.get("/static/views.js").headers["etag"]}).status_code, 304)


if __name__ == "__main__":
    unittest.main()

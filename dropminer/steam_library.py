"""Steam kitaplığını okur ve oyunları platformların kategori adlarıyla eşleştirir.

İki kaynak vardır: bağlı Steam hesabının tamamı (`SteamProvider.fetch_owned_games`) ve programın
çalıştığı bilgisayarda kurulu olan oyunlar (`read_installed_games`, giriş gerektirmez).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .models import game_key

_VDF_PAIR = re.compile(r'^\s*"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"\s*$', re.M)
_MARKS = re.compile(r"[™®©]")
_TOOLS = ("steamworks common", "proton ", "steam linux runtime", "steamvr")

# Steam'deki adı Twitch kategorisinden farklı olan, sık drop veren oyunlar
_CATEGORY_NAMES = {
    "tom clancys rainbow six siege": "Rainbow Six Siege",
    "tom clancys rainbow six siege x": "Rainbow Six Siege",
    "counter strike 2": "Counter-Strike",
    "grand theft auto v legacy": "Grand Theft Auto V",
    "grand theft auto v enhanced": "Grand Theft Auto V",
}
_LOOSE_WORDS = {
    "tom", "clancys", "sid", "meiers", "the", "edition", "definitive", "deluxe", "ultimate", "standard", "complete", "goty",
}


class SteamGame(BaseModel):
    appid: int
    name: str
    playtime_minutes: int = 0


def clean_name(name: str) -> str:
    return " ".join(_MARKS.sub("", name).split())


def _loose_key(name: str) -> str:
    return " ".join(w for w in game_key(name).split() if w not in _LOOSE_WORDS)


class CategoryMatcher:
    """Steam oyununun, bilinen kampanyalardaki karşılığını bulur."""

    def __init__(self, categories: Iterable[str]) -> None:
        self._exact: dict[str, str] = {}
        self._loose: dict[str, str] = {}
        for category in categories:
            self._exact.setdefault(game_key(category), category)
            if loose := _loose_key(category):
                self._loose.setdefault(loose, category)

    def category_for(self, name: str) -> str:
        """Listeye eklenecek ad: varsa platformun kategorisi, yoksa Steam adının sade hali."""
        key = game_key(name)
        wanted = _CATEGORY_NAMES.get(key, "")
        return self._exact.get(key) or self._exact.get(game_key(wanted)) or wanted or self._loose.get(_loose_key(name)) or clean_name(name)


def _vdf_values(path: Path, *keys: str) -> list[tuple[str, str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    return [(k.lower(), re.sub(r"\\(.)", r"\1", v)) for k, v in _VDF_PAIR.findall(text) if k.lower() in keys]


def steam_root() -> Path | None:
    """Bu bilgisayardaki Steam klasörü; kurulu değilse `None`."""
    home = Path.home()
    candidates = [home / ".steam/steam", home / ".local/share/Steam", home / "Library/Application Support/Steam"]
    if sys.platform == "win32":
        import winreg

        candidates = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                candidates.append(Path(str(winreg.QueryValueEx(key, "SteamPath")[0])))
        except OSError:
            pass
    return next((p for p in candidates if (p / "steamapps").is_dir()), None)


def read_installed_games() -> list[SteamGame]:
    root = steam_root()
    if root is None:
        return []
    folders = {root}
    index = root / "steamapps" / "libraryfolders.vdf"
    if index.is_file():
        folders.update(Path(path) for _, path in _vdf_values(index, "path"))
    games: dict[int, SteamGame] = {}
    for folder in folders:
        for manifest in (folder / "steamapps").glob("appmanifest_*.acf"):
            try:
                info = dict(reversed(_vdf_values(manifest, "appid", "name")))  # aynı ad iç bölümlerde yinelenirse ilki geçerli
                game = SteamGame(appid=int(info["appid"]), name=clean_name(info["name"]))
            except (OSError, KeyError, ValueError):
                continue
            if game.name and not game.name.lower().startswith(_TOOLS):
                games[game.appid] = game
    return sorted(games.values(), key=lambda g: g.name.lower())


def parse_owned_games(payload: Any) -> list[SteamGame]:
    rows = ((payload or {}).get("response") or {}).get("games") or []
    games: dict[int, SteamGame] = {}
    for row in rows:
        if isinstance(row, dict) and row.get("appid") and clean_name(str(row.get("name") or "")):
            appid = int(row["appid"])
            games[appid] = SteamGame(
                appid=appid, name=clean_name(str(row["name"])), playtime_minutes=int(row.get("playtime_forever") or 0)
            )
    return list(games.values())

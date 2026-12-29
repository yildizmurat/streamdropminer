"""Herkese açık Steam profilindeki oyunları oturum açmadan okur.

Steam, "Oyunlar" sayfasını yalnızca oturum açana gösterir. Profil herkese açıksa rozet, inceleme ve ekran
görüntüsü sayfaları yine de açıktır; oyunların bir kısmı buradan toplanır. Ödül verdiği halde bu sayfalarda
çıkmayan oyunların başarım sayfasına tek tek bakılır: kazanılmış başarım, oyunun oynandığını gösterir. Steam bu
sayfaları sık isteyeni sınırladığı için denetim arka planda, ağır ağır yürür (`AccountFeatures.check_steam_games`).
"""

from __future__ import annotations

import asyncio
import html
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any
from xml.etree import ElementTree

import httpx
from pydantic import BaseModel

from .providers.base import ProviderError, RateLimitedError
from .steam_library import CategoryMatcher, SteamGame, clean_name

Fetch = Callable[[str, dict[str, Any]], Awaitable[httpx.Response]]

_COMMUNITY = "https://steamcommunity.com"
_TOTAL = re.compile(r'/games/?\?tab=all"[^>]*>.{0,200}?count_link_total">\s*([\d.,\s]+?)\s*<', re.S)
_APP = re.compile(r"/app/(\d+)")
_BADGE_APP = re.compile(r"/gamecards/(\d+)/")
_BADGE_TITLE = re.compile(r'class="badge_title">\s*(.*?)\s*(?:&nbsp;|<)', re.S)
_REVIEW_COUNT = re.compile(r"Showing\s+\d+-(\d+)\s+of\s+([\d.,]+)")
_SCREENSHOT_APP = re.compile(r"'appid':\s*'(\d+)'\s*\}\);?\"[^>]*>\s*([^<]+?)\s*<")
_HOURS = re.compile(r"([\d.,]+)\s*hrs")
_EARNED = 'closed="1"'
_MAX_REVIEW_PAGES = 40
_NAMES_PER_REQUEST = 100
_RETRY_DELAYS = (1.0, 3.0, 6.0, 12.0)  # Steam tek tük istekleri 429 ile çevirir; kısa süre sonra aynı istek geçer


class SteamProfile(BaseModel):
    path: str  # `id/ad` ya da `profiles/7656…`
    steam_id: str
    name: str
    total: int = 0  # Steam'in profilde gösterdiği oyun sayısı


def _number(text: str) -> int:
    return int(re.sub(r"\D", "", text) or 0)


def _minutes(text: str) -> int:
    match = _HOURS.search(text or "")
    return round(float(match[1].replace(",", "")) * 60) if match else 0


def parse_identity(text: str, path: str) -> tuple[SteamProfile, list[SteamGame]]:
    """Profilin kimliğini ve en çok oynanan oyunlarını verir."""
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ProviderError("Steam profil sayfası okunamadı. Biraz sonra yeniden deneyin.") from exc
    if root.tag != "profile":
        raise ProviderError("Bu adreste bir Steam profili bulunamadı. Adresi kontrol edin.")
    if (root.findtext("privacyState") or "").strip() != "public":
        raise ProviderError(
            "Bu Steam profili herkese açık değil. Steam'de Profili Düzenle > Gizlilik Ayarları bölümünde profili herkese açın."
        )
    games = []
    for row in root.iterfind("mostPlayedGames/mostPlayedGame"):
        app = re.search(r"/app/(\d+)", row.findtext("gameLink") or "")
        if app and (name := clean_name(row.findtext("gameName") or "")):
            hours = (row.findtext("hoursOnRecord") or "0").replace(",", "")
            games.append(SteamGame(appid=int(app[1]), name=name, playtime_minutes=round(float(hours or 0) * 60)))
    profile = SteamProfile(path=path, steam_id=(root.findtext("steamID64") or "").strip(), name=(root.findtext("steamID") or "").strip())
    return profile, games


def parse_badges(text: str) -> list[SteamGame]:
    games = []
    for row in text.split('class="badge_row_overlay"')[1:]:
        app, title = _BADGE_APP.search(row.partition(">")[0]), _BADGE_TITLE.search(row)
        if app and title and (name := clean_name(html.unescape(title[1]))):
            games.append(SteamGame(appid=int(app[1]), name=name, playtime_minutes=_minutes(row)))
    return games


def parse_screenshot_games(text: str) -> list[SteamGame]:
    return [SteamGame(appid=int(app), name=clean_name(html.unescape(name))) for app, name in _SCREENSHOT_APP.findall(text) if app != "0"]


def parse_reviews(text: str) -> tuple[dict[int, int], int]:
    """İncelenen oyunlar (kimlik -> oynanan dakika) ve toplam sayfa sayısı; sayfada oyun adı yazmaz."""
    found = {int(app[1]): _minutes(box) for box in text.split('class="review_box"')[1:] if (app := _APP.search(box))}
    shown = _REVIEW_COUNT.search(text)
    per_page = max(int(shown[1]), 1) if shown else 1
    return found, -(-_number(shown[2]) // per_page) if shown else 1


class ProfileReader:
    def __init__(self, fetch: Fetch) -> None:
        self._fetch = fetch
        self._gate = asyncio.Semaphore(3)  # Steam, art arda gelen istekleri kısa sürede sınırlar

    async def _page(self, url: str, **params: Any) -> str:
        async with self._gate:
            for delay in (*_RETRY_DELAYS, None):
                reply = await self._fetch(url, params)
                if reply.status_code != 429 or delay is None:
                    break
                await asyncio.sleep(delay)
        if reply.status_code == 429:
            raise RateLimitedError("Steam çok sık istek yapıldığını bildirdi. Birkaç dakika sonra yeniden deneyin.", 300.0)
        if reply.status_code != 200:
            raise ProviderError(f"Steam yanıt vermedi (HTTP {reply.status_code}). Biraz sonra yeniden deneyin.")
        return "" if reply.url.path.startswith("/login") else reply.text

    async def identity(self, path: str) -> tuple[SteamProfile, list[SteamGame]]:
        (profile, games), page = await asyncio.gather(self._identity(path), self._page(f"{_COMMUNITY}/{path}/", l="english"))
        if match := _TOTAL.search(page):
            profile.total = _number(match[1])
        return profile, games

    async def _identity(self, path: str) -> tuple[SteamProfile, list[SteamGame]]:
        return parse_identity(await self._page(f"{_COMMUNITY}/{path}/", xml="1"), path)

    async def public_games(self, path: str) -> list[SteamGame]:
        """Rozet, ekran görüntüsü ve inceleme sayfalarında geçen oyunlar."""
        base = f"{_COMMUNITY}/{path}"
        badges, shots, (reviewed, pages) = await asyncio.gather(
            self._page(f"{base}/badges/", l="english"),
            self._page(f"{base}/screenshots/", l="english"),
            self._reviews(base, 1),
        )
        numbers = range(2, min(pages, _MAX_REVIEW_PAGES) + 1)
        rest = await asyncio.gather(*(self._reviews(base, number) for number in numbers), return_exceptions=True)
        games: dict[int, SteamGame] = {}
        for game in [*parse_badges(badges), *parse_screenshot_games(shots)]:
            known = games.setdefault(game.appid, game)
            known.playtime_minutes = max(known.playtime_minutes, game.playtime_minutes)
        for page in rest:
            if not isinstance(page, BaseException):  # açılmayan sayfa, bulunanları silmesin
                reviewed |= page[0]
        names = await self._names([app for app in reviewed if app not in games])
        for app, minutes in reviewed.items():
            if app in games:
                games[app].playtime_minutes = max(games[app].playtime_minutes, minutes)
            elif name := names.get(app):
                games[app] = SteamGame(appid=app, name=name, playtime_minutes=minutes)
        return list(games.values())

    async def _reviews(self, base: str, number: int) -> tuple[dict[int, int], int]:
        return parse_reviews(await self._page(f"{base}/recommended/", p=number, l="english"))

    async def _names(self, apps: list[int]) -> dict[int, str]:
        names: dict[int, str] = {}
        for start in range(0, len(apps), _NAMES_PER_REQUEST):
            query = {
                "ids": [{"appid": app} for app in apps[start:start + _NAMES_PER_REQUEST]],
                "context": {"language": "english", "country_code": "US"},
            }
            text = await self._page("https://api.steampowered.com/IStoreBrowseService/GetItems/v1/", input_json=json.dumps(query))
            for item in (json.loads(text).get("response") or {}).get("store_items") or []:
                if item.get("name") and item.get("appid"):
                    names[int(item["appid"])] = clean_name(str(item["name"]))
        return names

    async def played(self, path: str, name: str, apps: dict[str, int]) -> SteamGame | None:
        """Oyunda kazanılmış başarım varsa oyunu döndürür. `apps`, oyun adı -> Steam kimliği önbelleğidir ve doldurulur."""
        if name not in apps:
            text = await self._page("https://store.steampowered.com/api/storesearch/", term=name, l="english", cc="US")
            same = CategoryMatcher([name])
            items = json.loads(text).get("items") or []
            apps[name] = next((int(item["id"]) for item in items if same.category_for(str(item.get("name") or "")) == name), 0)
        app = apps[name]
        if app and _EARNED in await self._page(f"{_COMMUNITY}/{path}/stats/{app}/", xml="1"):
            return SteamGame(appid=app, name=name)
        return None

"""Netscape cookies.txt ayrıştırma ve isteğe bağlı browser_cookie3 içe aktarma yardımcıları."""

from __future__ import annotations

import contextlib
import json
from typing import Any

from .providers.base import AuthRequiredError, ProviderError

PLATFORM_DOMAINS: dict[str, tuple[str, ...]] = {
    "twitch": ("twitch.tv",),
    "kick": ("kick.com",),
    "chzzk": ("naver.com", "chzzk.naver.com"),
    "soop": ("sooplive.com", "sooplive.co.kr"),
    "vkvideo": ("live.vkvideo.ru", "vkvideo.ru"),
    "bilibili": ("bilibili.com", "live.bilibili.com"),
    "douyu": ("douyu.com",),
    "steam": ("steamcommunity.com", "login.steampowered.com"),  # ikincisinde yalnızca oturumu yenileyen çerez var
    "youtube": ("youtube.com",),
    "facebook": ("facebook.com", "fb.gg"),
}


def _domain_matches(cookie_domain: str, allowed_domains: tuple[str, ...]) -> bool:
    cd = cookie_domain.strip().lower().lstrip(".")
    if not cd:
        return False
    return any(cd == ad or cd.endswith("." + ad) for ad in allowed_domains)


def parse_netscape_cookies(raw_text: str, platform: str | None = None) -> list[dict[str, Any]]:
    """
    'Get cookies.txt LOCALLY' (Netscape HTTP Cookie File) veya JSON çerez dışa
    aktarımlarını standart `[{name, value, domain, path}]` listesine dönüştürür.
    """
    text = (raw_text or "").strip()
    if not text:
        return []

    allowed = PLATFORM_DOMAINS.get((platform or "").lower(), ())
    cookies: list[dict[str, Any]] = []

    # JSON dizi desteği (ör. tarayıcı eklentisi / Cookie-Editor dışa aktarımı)
    if text.startswith("[") or text.startswith("{"):
        with contextlib.suppress(json.JSONDecodeError):
            parsed = json.loads(text)
            rows = parsed if isinstance(parsed, list) else parsed.get("cookies", [])
            if isinstance(rows, list):
                for item in rows:
                    if not isinstance(item, dict) or not item.get("name"):
                        continue
                    dom = str(item.get("domain") or "")
                    if allowed and dom and not _domain_matches(dom, allowed):
                        continue
                    cookies.append(
                        {
                            "name": str(item["name"]),
                            "value": str(item.get("value") or ""),
                            "domain": dom,
                            "path": str(item.get("path") or "/"),
                        }
                    )
                if cookies:
                    return cookies

    # Netscape tab-ayrılmış satırlar (HttpOnly_ önekini koruyarak temizle)
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#HttpOnly_"):
            s = s[len("#HttpOnly_") :]
        elif s.startswith("#"):
            continue
        parts = s.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, path, _secure, _expiry, name = parts[:6]
        value = "\t".join(parts[6:])
        if not name:
            continue
        if allowed and not _domain_matches(domain, allowed):
            continue
        cookies.append(
            {
                "name": name.strip(),
                "value": value.strip(),
                "domain": domain.strip(),
                "path": path.strip() or "/",
            }
        )
    return cookies


def cookies_to_login_payload(platform: str, cookies: list[dict[str, Any]]) -> dict[str, Any]:
    """Çerez listesini ilgili sağlayıcının `login_with_credentials` sözlüğüne çevirir."""
    plat = platform.lower()
    if not cookies:
        raise AuthRequiredError(f"{plat} için uygun çerez bulunamadı.")

    by_name: dict[str, str] = {}
    for c in cookies:
        name = str(c.get("name") or "")
        val = str(c.get("value") or "")
        if not name or (name != "steamRefresh_steam" and "steampowered.com" in str(c.get("domain") or "")):
            continue
        if val or name not in by_name:
            by_name[name] = val
    cookie_header = "; ".join(f"{k}={v}" for k, v in by_name.items())

    if plat == "twitch":
        tok = by_name.get("auth-token", "")
        if not tok:
            raise AuthRequiredError("Twitch 'auth-token' çerezi bulunamadı. Önce twitch.tv oturumunuzu açın.")
        return {"token": tok, "device_id": by_name.get("unique_id") or None}
    if plat == "kick":
        tok = by_name.get("session_token", "")
        if not tok and not cookie_header:
            raise AuthRequiredError("Kick 'session_token' çerezi bulunamadı.")
        return {"token": tok, "cookies": cookies, "cookie_header": cookie_header}
    if plat == "chzzk":
        aut = by_name.get("NID_AUT", "")
        ses = by_name.get("NID_SES", "")
        if not (aut and ses):
            raise AuthRequiredError("CHZZK için 'NID_AUT' ve 'NID_SES' çerezleri bulunamadı.")
        return {"nid_aut": aut, "nid_ses": ses, "cookies": cookies, "cookie_header": cookie_header}
    if plat == "steam":
        sec = by_name.get("steamLoginSecure", "")
        if not sec:
            raise AuthRequiredError("Steam 'steamLoginSecure' çerezi bulunamadı.")
        return {
            "steam_login_secure": sec,
            "sessionid": by_name.get("sessionid", ""),
            "steamRefresh_steam": by_name.get("steamRefresh_steam", ""),
        }
    if plat == "bilibili":
        sess = by_name.get("SESSDATA", "")
        if not sess:
            raise AuthRequiredError("Bilibili 'SESSDATA' çerezi bulunamadı.")
        return {"sessdata": sess, "bili_jct": by_name.get("bili_jct", ""), "cookies": cookies, "cookie_header": cookie_header}
    if plat == "facebook":
        if not (by_name.get("c_user") and by_name.get("xs")):
            raise AuthRequiredError("Facebook için 'c_user' ve 'xs' çerezleri bulunamadı.")
        return {"c_user": by_name["c_user"], "xs": by_name["xs"], "cookies": cookies, "cookie_header": cookie_header}
    return {"cookie_header": cookie_header, "cookies": cookies}


def import_cookies_from_browser(platform: str, browser: str = "auto") -> list[dict[str, Any]]:
    """
    İsteğe bağlı `browser_cookie3` paketi yüklüyse yerel tarayıcıdan (Chrome/Edge/Firefox/Brave)
    ilgili platform çerezlerini okur.
    """
    plat = platform.lower()
    domains = PLATFORM_DOMAINS.get(plat)
    if not domains:
        raise ProviderError(f"Desteklenmeyen platform: {platform}")
    try:
        import browser_cookie3  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ProviderError(
            "Yerel tarayıcıdan çerez almak için isteğe bağlı `browser_cookie3` paketi gerekir "
            "(`pip install browser-cookie3`). Alternatif olarak Chrome/Firefox eklentimizi veya "
            "cookies.txt içe aktarmayı kullanabilirsiniz."
        ) from exc

    loaders = {
        "chrome": getattr(browser_cookie3, "chrome", None),
        "edge": getattr(browser_cookie3, "edge", None),
        "firefox": getattr(browser_cookie3, "firefox", None),
        "brave": getattr(browser_cookie3, "brave", None),
        "opera": getattr(browser_cookie3, "opera", None),
        "chromium": getattr(browser_cookie3, "chromium", None),
    }
    b_key = (browser or "auto").strip().lower()
    if b_key == "auto":
        order = [fn for fn in loaders.values() if fn is not None]
    else:
        fn = loaders.get(b_key)
        if fn is None:
            raise ProviderError(f"Desteklenmeyen tarayıcı: {browser}")
        order = [fn]

    last_err: str | None = None
    for loader in order:
        collected: dict[tuple[str, str], dict[str, Any]] = {}
        for dom in domains:
            try:
                jar = loader(domain_name=dom)
                for c in jar:
                    if c.name and _domain_matches(c.domain or dom, domains):
                        collected[(c.domain or dom, c.name)] = {
                            "name": c.name,
                            "value": c.value or "",
                            "domain": c.domain or dom,
                            "path": c.path or "/",
                        }
            except Exception as exc:
                last_err = str(exc)
                continue
        if collected:
            return list(collected.values())

    detail = f" ({last_err})" if last_err else ""
    raise AuthRequiredError(
        f"Seçilen tarayıcıda ({b_key}) {plat} çerezi bulunamadı{detail}. "
        "Chromium tabanlı tarayıcılar açıksa veritabanı kilitli olabilir; Chrome/Firefox eklentimizi "
        "veya cookies.txt içe aktarmayı deneyin."
    )

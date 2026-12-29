from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_args: Any, **_kwargs: Any) -> bool:
        return False

if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on", "evet")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_str(name: str, default: str = "") -> str:
    raw = os.getenv(name)
    return raw.strip() if raw is not None else default


def _env_list(name: str) -> list[str] | None:
    raw = os.getenv(name)
    if raw is None:
        return None
    return [part.strip() for part in raw.split(",") if part.strip()]


@dataclass
class RuntimeEnv:
    env_file: Path | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    data_dir: Path | None = None
    web_password: str = ""
    session_secret: str = ""
    public_url: str = ""
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_allowed: list[str] = field(default_factory=list)  # girebilecek e-posta adresleri ya da kullanıcı kimlikleri
    headless: bool = False
    desktop: bool = False
    no_browser: bool = False
    no_tray: bool = False
    start_tray: bool = False
    allow_multiple: bool = False
    log_to_file: bool = False
    auto_start: bool | None = None
    override_sessions: bool = False
    config_overrides: dict[str, Any] = field(default_factory=dict)
    session_seeds: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def is_remote_exposed(self) -> bool:
        return self.host not in ("127.0.0.1", "localhost", "::1")

    @property
    def oidc_enabled(self) -> bool:
        """İzinli kullanıcı listesi boşsa kapalıdır; yoksa sağlayıcıda hesabı olan herkes girebilirdi."""
        return bool(self.oidc_issuer and self.oidc_client_id and self.oidc_allowed)


def load_runtime_env(env_file: str | Path | None = None, *, load_file: bool = True) -> RuntimeEnv:
    chosen: Path | None = None
    if load_file:
        if env_file:
            chosen = Path(env_file)
        else:
            from_var = os.getenv("SDM_ENV_FILE")
            if from_var:
                chosen = Path(from_var)
            else:
                default_path = PROJECT_ROOT / ".env"
                if default_path.exists():
                    chosen = default_path
        if chosen is not None and chosen.exists():
            load_dotenv(dotenv_path=chosen, override=False)

    data_dir_raw = _env_str("SDM_DATA_DIR")
    data_dir = Path(data_dir_raw).expanduser().resolve() if data_dir_raw else None

    auto_start: bool | None = None
    if os.getenv("SDM_AUTO_START") is not None and os.getenv("SDM_AUTO_START", "").strip():
        auto_start = _env_bool("SDM_AUTO_START", False)

    cfg_over: dict[str, Any] = {}
    if auto_start is not None:
        cfg_over["auto_start_mining"] = auto_start
    if _env_str("SDM_WATCHING"):
        cfg_over["watching_enabled"] = _env_bool("SDM_WATCHING", True)
    if (pm := _env_str("SDM_PRIORITY_MODE")):
        cfg_over["priority_mode"] = pm
    for name, key in (("SDM_ONLY_LISTED_GAMES", "only_listed_games"), ("SDM_ONLY_LINKED_REWARDS", "skip_unlinked_campaigns")):
        if os.getenv(name, "").strip():
            cfg_over[key] = _env_bool(name, True)
    if (pg := _env_list("SDM_PRIORITY_GAMES")) is not None:
        cfg_over["priority_games"] = pg
    if (eg := _env_list("SDM_EXCLUDED_GAMES")) is not None:
        cfg_over["excluded_games"] = eg
    if (wh := _env_str("SDM_DISCORD_WEBHOOK")):
        cfg_over["discord_webhook_url"] = wh
    if (tg_tok := _env_str("SDM_TELEGRAM_BOT_TOKEN")):
        cfg_over["telegram_bot_token"] = tg_tok
    if (tg_chat := _env_str("SDM_TELEGRAM_CHAT_ID")):
        cfg_over["telegram_chat_id"] = tg_chat
    if _env_str("SDM_TELEGRAM_COMMANDS"):
        cfg_over["telegram_commands"] = _env_bool("SDM_TELEGRAM_COMMANDS", False)
    if (tg_users := _env_list("SDM_TELEGRAM_ALLOWED_USERS")) is not None:
        cfg_over["telegram_allowed_users"] = {k.strip(): v.strip() for k, _, v in (part.partition("=") for part in tg_users)}
    if _env_str("SDM_REMOTE_ACCESS"):
        cfg_over["remote_access"] = _env_bool("SDM_REMOTE_ACCESS", False)
    if (tunnel := _env_str("SDM_TUNNEL_TOKEN")):
        cfg_over["tunnel_token"] = tunnel
    if _env_str("SDM_TUNNEL_PORT"):
        cfg_over["tunnel_port"] = _env_int("SDM_TUNNEL_PORT", 8766)
    if (nt := _env_str("SDM_NTFY_URL")):
        cfg_over["ntfy_url"] = nt
    if (nt_tok := _env_str("SDM_NTFY_TOKEN")):
        cfg_over["ntfy_token"] = nt_tok
    if (jh := _env_str("SDM_JSON_WEBHOOK")):
        cfg_over["json_webhook_url"] = jh
    if (tz := _env_str("SDM_TIMEZONE")):
        cfg_over["timezone"] = tz
    if (dm := _env_str("SDM_DATA_MODE").lower()) in ("zero", "lowest"):
        cfg_over["data_mode"] = dm
    if (pdm := _env_list("SDM_PLATFORM_DATA_MODES")) is not None:
        pairs = [part.lower().partition("=") for part in pdm]
        cfg_over["platform_data_modes"] = {k.strip(): v.strip() for k, _, v in pairs if v.strip() in ("zero", "lowest")}
    if (px := _env_str("SDM_PROXY_URL")):
        cfg_over["proxy_url"] = px
    if (lang := _env_str("SDM_LANGUAGE")):
        cfg_over["language"] = lang.lower()
    if (theme := _env_str("SDM_THEME").lower()) in ("dark", "light"):
        cfg_over["theme"] = theme
    if (lvl := _env_str("SDM_LOG_LEVEL").upper()) in ("DEBUG", "INFO", "WARNING", "ERROR"):
        cfg_over["log_level"] = lvl
    if os.getenv("SDM_LOG_TO_FILE", "").strip():
        cfg_over["log_to_file"] = _env_bool("SDM_LOG_TO_FILE", False)
    if os.getenv("SDM_REMIND_SUB_REWARDS", "").strip():
        cfg_over["remind_sub_rewards"] = _env_bool("SDM_REMIND_SUB_REWARDS", True)
    if os.getenv("SDM_AUTO_CLAIM_POINTS", "").strip():
        cfg_over["auto_claim_channel_points"] = _env_bool("SDM_AUTO_CLAIM_POINTS", True)
    if os.getenv("SDM_PREEMPT_HIGHER_PRIORITY", "").strip():
        cfg_over["preempt_higher_priority"] = _env_bool("SDM_PREEMPT_HIGHER_PRIORITY", True)
    if os.getenv("SDM_REALTIME_UPDATES", "").strip():
        cfg_over["realtime_updates"] = _env_bool("SDM_REALTIME_UPDATES", True)
    if os.getenv("SDM_AVAILABLE_DROPS_CHECK", "").strip():
        cfg_over["available_drops_check"] = _env_bool("SDM_AVAILABLE_DROPS_CHECK", False)
    if (kscope := _env_str("SDM_KICK_DROP_SCOPE").lower()):
        cfg_over["kick_drop_scope"] = kscope
    if (tscope := _env_str("SDM_TWITCH_DROP_SCOPE").lower()):
        cfg_over["twitch_drop_scope"] = tscope
    if (blangs := _env_list("SDM_BROADCASTER_LANGUAGES")) is not None:
        cfg_over["broadcaster_languages"] = [b.upper() for b in blangs]
    if os.getenv("SDM_SIMULTANEOUS_MINING", "").strip():
        cfg_over["simultaneous_mining"] = _env_bool("SDM_SIMULTANEOUS_MINING", True)
    if os.getenv("SDM_AUTO_CLAIM", "").strip():
        cfg_over["auto_claim"] = _env_bool("SDM_AUTO_CLAIM", True)
    if (s_ids := _env_list("SDM_STEAM_WATCH_IDS")) is not None:
        cfg_over["steam_watch_ids"] = s_ids
    if (s_prof := _env_str("SDM_STEAM_PROFILE")):
        cfg_over["steam_profile"] = s_prof
    if (s_key := _env_str("SDM_STEAM_API_KEY")):
        cfg_over["steam_api_key"] = s_key
    if (soop_ch := _env_list("SDM_SOOP_WATCH_CHANNELS")) is not None:
        cfg_over["soop_watch_channels"] = soop_ch
    if (yt_ch := _env_list("SDM_YOUTUBE_WATCH_CHANNELS")) is not None:
        cfg_over["youtube_watch_channels"] = yt_ch
    if (vk_ch := _env_list("SDM_VKVIDEO_WATCH_CHANNELS")) is not None:
        cfg_over["vkvideo_watch_channels"] = vk_ch
    if (bili_r := _env_list("SDM_BILIBILI_WATCH_ROOMS")) is not None:
        cfg_over["bilibili_watch_rooms"] = bili_r
    if (dy_r := _env_list("SDM_DOUYU_WATCH_ROOMS")) is not None:
        cfg_over["douyu_watch_rooms"] = dy_r
    if (fb_ch := _env_list("SDM_FACEBOOK_WATCH_CHANNELS")) is not None:
        cfg_over["facebook_watch_channels"] = fb_ch

    seeds: dict[str, dict[str, Any]] = {}
    if (tw := _env_str("SDM_TWITCH_TOKEN")):
        seeds["twitch"] = {"access_token": tw}

    kick_tok = _env_str("SDM_KICK_TOKEN")
    kick_ck = _env_str("SDM_KICK_COOKIES")
    if kick_tok or kick_ck:
        seeds["kick"] = {}
        if kick_tok:
            seeds["kick"]["session_token"] = kick_tok
        if kick_ck:
            seeds["kick"]["cookie_header"] = kick_ck

    nid_aut = _env_str("SDM_CHZZK_NID_AUT")
    nid_ses = _env_str("SDM_CHZZK_NID_SES")
    if nid_aut and nid_ses:
        seeds["chzzk"] = {
            "nid_aut": nid_aut,
            "nid_ses": nid_ses,
            "cookie_header": f"NID_AUT={nid_aut}; NID_SES={nid_ses}",
        }

    st_sec = _env_str("SDM_STEAM_LOGIN_SECURE")
    st_sid = _env_str("SDM_STEAM_SESSIONID")
    st_ck = _env_str("SDM_STEAM_COOKIES")
    if st_sec or st_ck:
        seeds["steam"] = {}
        if st_sec:
            seeds["steam"]["steam_login_secure"] = st_sec
        if st_sid:
            seeds["steam"]["sessionid"] = st_sid
        if st_ck:
            seeds["steam"]["cookie_header"] = st_ck
        elif st_sec:
            parts = [f"steamLoginSecure={st_sec}"]
            if st_sid:
                parts.append(f"sessionid={st_sid}")
            seeds["steam"]["cookie_header"] = "; ".join(parts)

    if (soop_ck := _env_str("SDM_SOOP_COOKIES")):
        seeds["soop"] = {"cookie_header": soop_ck}

    if (yt_ck := _env_str("SDM_YOUTUBE_COOKIES")):
        seeds["youtube"] = {"cookie_header": yt_ck}
    if (vk_ck := _env_str("SDM_VKVIDEO_COOKIES")):
        seeds["vkvideo"] = {"cookie_header": vk_ck}
    if (vk_tok := _env_str("SDM_VKVIDEO_TOKEN")):
        seeds.setdefault("vkvideo", {})["token"] = vk_tok
    if (bili_sd := _env_str("SDM_BILIBILI_SESSDATA")):
        seeds["bilibili"] = {"sessdata": bili_sd}
        if (bili_jct := _env_str("SDM_BILIBILI_BILI_JCT")):
            seeds["bilibili"]["bili_jct"] = bili_jct
    if (dy_ck := _env_str("SDM_DOUYU_COOKIES")):
        seeds["douyu"] = {"cookie_header": dy_ck}
    fb_cu = _env_str("SDM_FACEBOOK_C_USER")
    fb_xs = _env_str("SDM_FACEBOOK_XS")
    if fb_cu and fb_xs:
        seeds["facebook"] = {"c_user": fb_cu, "xs": fb_xs}

    return RuntimeEnv(
        public_url=_env_str("SDM_PUBLIC_URL"),
        oidc_issuer=_env_str("SDM_OIDC_ISSUER"),
        oidc_client_id=_env_str("SDM_OIDC_CLIENT_ID"),
        oidc_client_secret=_env_str("SDM_OIDC_CLIENT_SECRET"),
        oidc_allowed=_env_list("SDM_OIDC_ALLOWED") or [],
        env_file=chosen,
        host=_env_str("SDM_HOST", "127.0.0.1"),
        port=_env_int("SDM_PORT", 8765),
        data_dir=data_dir,
        web_password=_env_str("SDM_WEB_PASSWORD"),
        session_secret=_env_str("SDM_SESSION_SECRET"),
        headless=_env_bool("SDM_HEADLESS", False),
        desktop=_env_bool("SDM_DESKTOP", False),
        no_browser=_env_bool("SDM_NO_BROWSER", False),
        no_tray=_env_bool("SDM_NO_TRAY", False),
        start_tray=_env_bool("SDM_START_TRAY", False),
        allow_multiple=_env_bool("SDM_ALLOW_MULTIPLE", False),
        log_to_file=_env_bool("SDM_LOG_TO_FILE", False),
        auto_start=auto_start,
        override_sessions=_env_bool("SDM_ENV_OVERRIDE_SESSIONS", False),
        config_overrides=cfg_over,
        session_seeds=seeds,
    )

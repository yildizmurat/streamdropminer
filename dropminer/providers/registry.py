from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..bandwidth import BandwidthTracker
from ..models import AppConfig, platform_of
from .base import LogFn, PlatformProvider, SaveSessionFn
from .bilibili import BilibiliProvider
from .chzzk import ChzzkProvider
from .douyu import DouyuProvider
from .facebook import FacebookGamingProvider
from .kick import KickProvider
from .soop import SoopProvider
from .steam import SteamProvider
from .twitch import TwitchProvider
from .vkvideo import VkVideoProvider
from .youtube import YouTubeProvider

# Yeni bir platform eklemek için sınıfınızı buraya eklemeniz yeterlidir.
PROVIDER_CLASSES: list[type[PlatformProvider]] = [
    TwitchProvider,
    KickProvider,
    ChzzkProvider,
    SoopProvider,
    VkVideoProvider,
    BilibiliProvider,
    DouyuProvider,
    SteamProvider,
    YouTubeProvider,
    FacebookGamingProvider,
]


PLATFORMS: dict[str, type[PlatformProvider]] = {cls.name: cls for cls in PROVIDER_CLASSES}


def create_provider(
    key: str,
    *,
    config_getter: Callable[[], AppConfig],
    bandwidth: BandwidthTracker,
    log_fn: LogFn,
    save_session_fn: SaveSessionFn,
    initial_session: dict[str, Any],
) -> PlatformProvider:
    """`twitch` ya da ek hesaplar için `twitch:2` biçimindeki anahtardan sağlayıcı kurar."""
    return PLATFORMS[platform_of(key)](
        config_getter=config_getter,
        bandwidth=bandwidth,
        log_fn=log_fn,
        save_session_fn=save_session_fn,
        initial_session=initial_session,
        account_key=key,
    )

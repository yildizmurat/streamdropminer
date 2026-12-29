from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from dropminer.autostart import InstanceLock
from dropminer.bandwidth import BandwidthTracker
from dropminer.cookies_io import cookies_to_login_payload, parse_netscape_cookies
from dropminer.desktop import build_helper_cmd
from dropminer.engine import MinerEngine, parse_queue_target, select_candidate_campaigns
from dropminer.env_config import load_runtime_env
from dropminer.models import (
    AppConfig,
    CampaignStatus,
    ChannelPreview,
    DropCampaign,
    DropReward,
    KickDropScope,
    LiveChannel,
    PriorityMode,
    SubRewardReminder,
)
from dropminer.providers.base import AuthRequiredError, looks_like_challenge
from dropminer.providers.bilibili import BilibiliProvider
from dropminer.providers.chzzk import ChzzkProvider
from dropminer.providers.douyu import DouyuProvider
from dropminer.providers.facebook import FacebookGamingProvider
from dropminer.providers.kick import KickProvider
from dropminer.providers.soop import SoopProvider
from dropminer.providers.steam import SteamProvider
from dropminer.providers.twitch import TwitchProvider
from dropminer.providers.vkvideo import VkVideoProvider
from dropminer.providers.youtube import YouTubeProvider, _normalize_handle
from dropminer.storage import LocalStore
from dropminer.web.auth import PanelAuth
from dropminer.web.server import create_app


def _make_campaign(
    cid: str,
    game: str,
    *,
    hours_left: float = 24.0,
    req_min: int = 120,
    cur_min: int = 0,
    claimed: bool = False,
    linked: bool = True,
    badge_only: bool = False,
    status: CampaignStatus = CampaignStatus.ACTIVE,
) -> DropCampaign:
    now = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)
    return DropCampaign(
        id=cid,
        platform="twitch",
        name=f"{game} Drop",
        game_name=game,
        status=status,
        starts_at=(now - timedelta(hours=2)).isoformat(),
        ends_at=(now + timedelta(hours=hours_left)).isoformat(),
        is_account_linked=linked,
        rewards=[
            DropReward(
                id=f"r-{cid}",
                campaign_id=cid,
                platform="twitch",
                name="Ödül 1",
                required_minutes=req_min,
                current_minutes=cur_min,
                is_claimed=claimed,
                is_badge_or_emote=badge_only,
            )
        ],
    )


class CoreTests(unittest.TestCase):
    def test_storage_roundtrip_and_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalStore(Path(tmp))
            cfg = store.load_config()
            self.assertTrue(cfg.auto_claim)
            cfg.priority_games = ["Rust", "Valorant"]
            store.save_config(cfg)

            reloaded_cfg = store.load_config()
            self.assertEqual(reloaded_cfg.priority_games, ["Rust", "Valorant"])

            sessions = {"twitch": {"access_token": "tok_secret_123"}, "kick": {"session_token": "k_abc|xyz"}}
            store.save_sessions(sessions)
            self.assertEqual(store.load_sessions(), sessions)

            # Windows'ta DPAPI ile şifrelenmişse düz metin token dosyada olmamalı
            if store.sessions_encrypted:
                raw_file = store.sessions_path.read_text(encoding="utf-8")
                self.assertNotIn("tok_secret_123", raw_file)
                self.assertNotIn("k_abc|xyz", raw_file)

    def test_bandwidth_tracker_savings(self) -> None:
        bt = BandwidthTracker()
        bt.record_http("twitch", method="GET", bytes_sent=200, bytes_received=1800)
        bt.record_http("twitch", method="HEAD", bytes_sent=150, bytes_received=350)
        bt.record_ws("kick", bytes_sent=100, bytes_received=50)
        bt.record_watch_seconds("twitch", 600)  # 10 dk @ 6 Mbps = 450 MB

        snap = bt.snapshot(reference_bitrate_mbps=6.0)
        self.assertEqual(snap["total"]["total_bytes"], 2650)
        self.assertEqual(snap["total"]["head_requests_count"], 1)
        self.assertEqual(snap["total"]["ws_messages_count"], 1)
        self.assertGreater(snap["total"]["saved_bytes"], 440_000_000)
        self.assertGreaterEqual(snap["total"]["saved_percent"], 99.9)

    def test_campaign_selection_modes(self) -> None:
        now = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)
        camps = [
            _make_campaign("c1", "Rust", hours_left=48, req_min=120),
            _make_campaign("c2", "Valorant", hours_left=6, req_min=60),
            _make_campaign("c3", "Fortnite", hours_left=10, req_min=300),  # en sıkışık oran (600/300=2)
            _make_campaign("c4", "UnlinkedGame", hours_left=2, linked=False),
            _make_campaign("c5", "FinishedGame", hours_left=1, claimed=True),
            _make_campaign("c6", "BadgeGame", hours_left=3, badge_only=True),
            _make_campaign("c7", "ExcludedGame", hours_left=1),
        ]

        # 1) Ending soonest + Rust öncelikli + BadgeGame dahil
        cfg = AppConfig(
            priority_mode=PriorityMode.ENDING_SOONEST,
            priority_games=["rust"],
            excluded_games=["ExcludedGame"],
            skip_unlinked_campaigns=True,
            include_badges_emotes=True,
        )
        ordered = [c.id for c in select_candidate_campaigns(camps, cfg, now=now)]
        self.assertEqual(ordered, ["c1", "c6", "c2", "c3"])

        # 2) Lowest availability (c3 oranı 2.0 < c2 oranı 6.0)
        cfg.priority_mode = PriorityMode.LOWEST_AVAILABILITY
        cfg.priority_games = []
        cfg.include_badges_emotes = False
        ordered_la = [c.id for c in select_candidate_campaigns(camps, cfg, now=now)]
        self.assertEqual(ordered_la, ["c3", "c2", "c1"])

        # 3) Yalnızca listedeki oyunlar
        cfg.only_listed_games = True
        cfg.priority_games = ["Fortnite"]
        ordered_po = [c.id for c in select_candidate_campaigns(camps, cfg, now=now)]
        self.assertEqual(ordered_po, ["c3"])

    def test_challenge_detection(self) -> None:
        self.assertTrue(looks_like_challenge(403, "text/html", "<html><title>Just a moment...</title></html>"))
        self.assertTrue(looks_like_challenge(403, "application/json", '{"error":"blocked by security policy"}'))
        self.assertFalse(looks_like_challenge(200, "application/json", '{"data":[]}'))
        self.assertFalse(looks_like_challenge(403, "application/json", '{"message":"Forbidden"}'))

    def test_kick_parser_and_progress(self) -> None:
        prov = KickProvider(
            config_getter=AppConfig,
            bandwidth=BandwidthTracker(),
            log_fn=lambda *_: None,
            save_session_fn=lambda *_: None,
        )
        now = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)
        raw = {
            "id": "camp-1",
            "name": "Kick Off",
            "status": "active",
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(hours=10)).isoformat(),
            "category": {"id": 13, "name": "Rust", "slug": "rust", "image_url": "https://img/rust.jpg"},
            "channels": [{"id": 1, "slug": "sinks", "user": {"username": "sinks"}}],
            "rewards": [{"id": "rew-1", "name": "AK Skin", "required_units": 120, "image_url": "drops/ak.png"}],
            "connect_url": "https://rust.facepunch.com/drops",
        }
        camp = prov._parse_campaign(raw, now)
        self.assertIsNotNone(camp)
        assert camp is not None
        self.assertFalse(camp.is_general)
        self.assertEqual(camp.allowed_channel_logins, ["sinks"])
        self.assertEqual(camp.rewards[0].image_url, "https://ext.cdn.kick.com/drops/ak.png")

        updates = prov._apply_progress(
            [camp],
            [
                {
                    "id": "camp-1",
                    "progress_units": 90,
                    "connect_url": "https://rust.facepunch.com/drops",
                    "user_app_connected": False,
                    "rewards": [{"id": "rew-1", "claimed": False}],
                }
            ],
        )
        self.assertEqual(updates, {"rew-1": 90})
        self.assertFalse(camp.is_account_linked)
        self.assertEqual(camp.rewards[0].current_minutes, 90)
        self.assertEqual(camp.rewards[0].progress_percent, 75.0)

    def test_twitch_parser_and_preconditions(self) -> None:
        prov = TwitchProvider(
            config_getter=AppConfig,
            bandwidth=BandwidthTracker(),
            log_fn=lambda *_: None,
            save_session_fn=lambda *_: None,
        )
        now = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)
        raw = {
            "id": "tw-1",
            "name": "Valorant Masters",
            "status": "ACTIVE",
            "startAt": (now - timedelta(hours=1)).isoformat(),
            "endAt": (now + timedelta(hours=12)).isoformat(),
            "accountLinkURL": "https://riotgames.com",
            "self": {"isAccountConnected": True},
            "game": {"id": "516575", "displayName": "VALORANT", "boxArtURL": "https://img/val-{width}x{height}.jpg"},
            "allow": {"isEnabled": True, "channels": []},
            "timeBasedDrops": [
                {
                    "id": "d1",
                    "name": "Drop 1",
                    "requiredMinutesWatched": 60,
                    "startAt": (now - timedelta(hours=1)).isoformat(),
                    "endAt": (now + timedelta(hours=12)).isoformat(),
                    "preconditionDrops": [],
                    "benefitEdges": [{"benefit": {"id": "b1", "name": "Spray", "distributionType": "DIRECT_ENTITLEMENT"}}],
                    "self": {"currentMinutesWatched": 60, "isClaimed": False, "dropInstanceID": "u#tw-1#d1"},
                },
                {
                    "id": "d2",
                    "name": "Drop 2",
                    "requiredMinutesWatched": 120,
                    "preconditionDrops": [{"id": "d1"}],
                    "benefitEdges": [{"benefit": {"id": "b2", "name": "Title", "distributionType": "DIRECT_ENTITLEMENT"}}],
                    "self": {"currentMinutesWatched": 0, "isClaimed": False, "dropInstanceID": None},
                },
            ],
        }
        camp = prov._parse_campaign(raw, {}, now)
        self.assertIsNotNone(camp)
        assert camp is not None
        self.assertTrue(camp.is_general)
        self.assertTrue(camp.rewards[0].is_ready_to_claim)
        self.assertEqual(camp.image_url, "https://img/val-285x380.jpg")
        # d1 henüz alınmadığı için sıradaki kazanılabilir ödül d1 olmalı
        nxt = camp.next_earnable_reward()
        self.assertIsNotNone(nxt)
        assert nxt is not None
        self.assertEqual(nxt.id, "d1")
        camp.rewards[0].is_claimed = True
        nxt2 = camp.next_earnable_reward()
        assert nxt2 is not None
        self.assertEqual(nxt2.id, "d2")

    def test_api_endpoints_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalStore(Path(tmp))
            engine = MinerEngine(store=store)
            # Çevrimdışı test için tüm public kampanya yenilemeleri devre dışı bırak
            for rt in engine._runtimes.values():
                rt.provider.supports_public_campaigns = False
            app = create_app(engine)

            with TestClient(app) as client:
                r_health = client.get("/api/health")
                self.assertEqual(r_health.status_code, 200)
                self.assertTrue(r_health.json()["ok"])
                self.assertFalse(r_health.json()["auth_required"])

                r_index = client.get("/")
                self.assertEqual(r_index.status_code, 200)
                self.assertIn("streamdropminer", r_index.text)

                r_manifest = client.get("/manifest.webmanifest")
                self.assertEqual(r_manifest.status_code, 200)
                self.assertEqual(client.get("/sw.js").status_code, 200)

                r_state = client.get("/api/state")
                self.assertEqual(r_state.status_code, 200)
                plats = r_state.json()["platforms"]
                for expected in ("twitch", "kick", "chzzk", "soop", "steam", "youtube"):
                    self.assertIn(expected, plats)

                r_cfg = client.put("/api/config", json={"priority_games": ["Rust"], "auto_claim": False})
                self.assertEqual(r_cfg.status_code, 200)
                self.assertEqual(r_cfg.json()["config"]["priority_games"], ["Rust"])

                r_start = client.post("/api/miner/twitch/start")
                self.assertEqual(r_start.status_code, 401)

                # CORS: chrome-extension kökenine izin verilmeli
                r_cors = client.options(
                    "/api/state",
                    headers={
                        "Origin": "chrome-extension://abcdefghijklmnop",
                        "Access-Control-Request-Method": "GET",
                    },
                )
                self.assertEqual(r_cors.status_code, 200)
                self.assertEqual(r_cors.headers.get("access-control-allow-origin"), "chrome-extension://abcdefghijklmnop")

                with client.websocket_connect("/ws/events") as ws:
                    msg = ws.receive_json()
                    self.assertEqual(msg["type"], "state")
                    self.assertEqual(msg["state"]["config"]["priority_games"], ["Rust"])

    def test_panel_auth_and_env_seeding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_file = tmp_path / "test.env"
            env_file.write_text(
                "SDM_HOST=0.0.0.0\n"
                "SDM_PORT=9999\n"
                "SDM_WEB_PASSWORD=supersecret\n"
                "SDM_PRIORITY_GAMES=Rust,VALORANT\n"
                "SDM_YOUTUBE_WATCH_CHANNELS=@valorantesports,@lolesports\n"
                "SDM_TWITCH_TOKEN=env_tw_tok\n",
                encoding="utf-8",
            )
            old_env = dict(os.environ)
            try:
                for k in list(os.environ.keys()):
                    if k.startswith("SDM_"):
                        del os.environ[k]
                rt_env = load_runtime_env(env_file)
            finally:
                os.environ.clear()
                os.environ.update(old_env)

            self.assertEqual(rt_env.host, "0.0.0.0")
            self.assertEqual(rt_env.port, 9999)
            self.assertTrue(rt_env.is_remote_exposed)
            self.assertEqual(rt_env.config_overrides["priority_games"], ["Rust", "VALORANT"])
            self.assertEqual(rt_env.session_seeds["twitch"]["access_token"], "env_tw_tok")

            # PanelAuth şifre değişiminde eski token geçersiz olmalı
            auth1 = PanelAuth("pass1", "secret-key-123456789012345678901234567890")
            tok1 = auth1.issue_token()
            self.assertTrue(auth1.verify_token(tok1))
            auth2 = PanelAuth("pass2", "secret-key-123456789012345678901234567890")
            self.assertFalse(auth2.verify_token(tok1))
            self.assertTrue(auth2.verify_password("pass2"))
            self.assertFalse(auth2.verify_password(""))

            # API şifre koruması
            store = LocalStore(tmp_path / "data")
            engine = MinerEngine(store=store, runtime_env=rt_env)
            for rt in engine._runtimes.values():
                rt.provider.supports_public_campaigns = False
                rt.provider.session_data.clear()
            app = create_app(engine, runtime_env=rt_env)
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/health").status_code, 200)
                self.assertTrue(client.get("/api/health").json()["auth_required"])
                self.assertEqual(client.get("/api/state").status_code, 401)
                self.assertEqual(client.post("/api/panel-auth/login", json={"password": "wrong"}).status_code, 401)
                r_ok = client.post("/api/panel-auth/login", json={"password": "supersecret"})
                self.assertEqual(r_ok.status_code, 200)
                self.assertEqual(client.get("/api/state").status_code, 200)
                # Çıkış sonrası tekrar 401, X-API-Key ile 200 olmalı
                client.post("/api/panel-auth/logout")
                self.assertEqual(client.get("/api/state").status_code, 401)
                self.assertEqual(client.get("/api/state", headers={"X-API-Key": "supersecret"}).status_code, 200)

    def test_new_provider_parsers(self) -> None:
        now = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)
        bt = BandwidthTracker()

        # CHZZK
        cz = ChzzkProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        c_raw = {
            "campaignNo": 2214,
            "title": "TFT Drops",
            "categoryType": "GAME",
            "categoryId": "Teamfight_Tactics",
            "categoryValue": "TFT",
            "startDate": "2026-12-15 00:00:00",
            "endDate": "2026-12-20 23:59:59",
            "rewardList": [{"rewardNo": 5642, "title": "Emote", "conditionForMinutes": 30}],
        }
        c_camp = cz._parse_campaign(c_raw, {}, now)
        self.assertIsNotNone(c_camp)
        assert c_camp is not None
        self.assertEqual(c_camp.status, CampaignStatus.ACTIVE)
        self.assertEqual(c_camp.rewards[0].required_minutes, 30)

        # Steam
        st = SteamProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        acc = asyncio.run(st.login_with_credentials({"steam_login_secure": "76561198012345678%7C%7Ctoken", "sessionid": "abc"}))
        self.assertTrue(acc.authenticated)
        self.assertEqual(acc.user_id, "76561198012345678")

        # SOOP
        soop = SoopProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        self.assertFalse(soop.has_saved_credentials())
        soop_acc = asyncio.run(soop.login_with_credentials({"cookie_header": "AuthTicket=xyz123; foo=bar"}))
        self.assertTrue(soop_acc.authenticated)

        # YouTube player response parse (string içinde "}; var " olsa bile kırılmamalı)
        yt = YouTubeProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        html = '<script>var ytInitialPlayerResponse = {"videoDetails":{"videoId":"abc123","isLive":true,"title":"VCT }; var x=1;"}}; var next = 2;</script>'
        pr = yt._parse_player_response(html)
        self.assertEqual(pr["videoDetails"]["videoId"], "abc123")
        self.assertTrue(pr["videoDetails"]["isLive"])
        self.assertIn("}; var", pr["videoDetails"]["title"])

    def test_regressions(self) -> None:
        # 1. YouTube watch?v=, youtu.be, live/ URL normalizasyonu
        self.assertEqual(_normalize_handle("https://www.youtube.com/watch?v=jfKfPfyJRdk&t=10"), "watch?v=jfKfPfyJRdk")
        self.assertEqual(_normalize_handle("https://youtu.be/AbCdEf12345?si=xyz"), "watch?v=AbCdEf12345")
        self.assertEqual(_normalize_handle("https://www.youtube.com/live/ZzYyXx98765"), "watch?v=ZzYyXx98765")
        self.assertEqual(_normalize_handle("https://www.youtube.com/@LofiGirl/live"), "@LofiGirl")

        # 2. Kick _xsrf_token cookie_header'dan okunmalı & başarısız giriş eski oturumu silmemeli
        bt = BandwidthTracker()
        kp = KickProvider(
            config_getter=AppConfig,
            bandwidth=bt,
            log_fn=lambda *_: None,
            save_session_fn=lambda *_: None,
            initial_session={"session_token": "orig_tok", "cookie_header": "session_token=orig_tok; XSRF-TOKEN=abc%3D123"},
        )
        self.assertEqual(kp._xsrf_token(), "abc=123")

        # 3. Legacy 2-platform config.json yüklenince yeni platformlar varsayılan true olmalı
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalStore(Path(tmp))
            store.config_path.write_text(json.dumps({"enabled_platforms": {"twitch": True, "kick": False}}), encoding="utf-8")
            cfg = store.load_config()
            self.assertFalse(cfg.enabled_platforms["kick"])
            self.assertTrue(cfg.enabled_platforms["chzzk"])
            self.assertTrue(cfg.enabled_platforms["steam"])

            engine = MinerEngine(store=store)
            # Kısmi enabled_platforms güncellemesi diğerlerini silmemeli
            updated = engine.update_config({"enabled_platforms": {"steam": False}})
            self.assertFalse(updated.enabled_platforms["steam"])
            self.assertFalse(updated.enabled_platforms["kick"])
            self.assertTrue(updated.enabled_platforms["twitch"])

            # 4. Girişsiz refresh_campaigns sonrası status_message "Kampanyalar taranıyor..." kalmamalı
            async def _fake_fetch():
                return []

            engine._runtimes["kick"].provider.fetch_campaigns = _fake_fetch  # type: ignore[method-assign]
            asyncio.run(engine.refresh_campaigns("kick", quiet=True))
            self.assertEqual(engine._runtimes["kick"].status.status_message, "Hesap bağlı değil")

            # 5. pin_watch büyük/küçük harfi korumalı (YouTube channel/UC... için)
            yt_rt = engine._runtimes["youtube"]
            yt_rt.status.account.authenticated = True
            yt_rt.status.running = True
            asyncio.run(engine.pin_watch("youtube", channel_login="channel/UCSJ4gkVC6NrvII8umztf0Ow"))
            self.assertEqual(yt_rt.status.manual_channel_login, "channel/UCSJ4gkVC6NrvII8umztf0Ow")
            yt_rt.status.running = False

            # 6. simultaneous_mining=False iken start_all yalnızca ilk bağlı platformu başlatmalı
            engine.config.simultaneous_mining = False
            engine.config.enabled_platforms["kick"] = True
            engine._runtimes["kick"].status.enabled = True
            engine._runtimes["kick"].status.account.authenticated = True
            engine._runtimes["twitch"].status.account.authenticated = True
            started_list: list[str] = []

            async def _fake_start(name: str) -> None:
                started_list.append(name)

            with patch.object(engine, "start_platform", side_effect=_fake_start):
                res = asyncio.run(engine.start_all())
            self.assertEqual(started_list, ["twitch"])
            self.assertEqual(res["twitch"], "baslatildi")
            self.assertEqual(res["kick"], "tekli_mod")

            # 7. SOOP başarısız giriş eski oturumu korumalı
            sp = SoopProvider(
                config_getter=AppConfig,
                bandwidth=bt,
                log_fn=lambda *_: None,
                save_session_fn=lambda *_: None,
                initial_session={"cookie_header": "AuthTicket=good"},
            )
            with self.assertRaises(AuthRequiredError):
                asyncio.run(sp.login_with_credentials({"cookie_header": "invalid_only=1"}))
            self.assertEqual(sp.session_data.get("cookie_header"), "AuthTicket=good")

        # 8. Frozen PyInstaller yardımcı komut üretimi
        with patch.object(sys, "frozen", True, create=True):
            cmd = build_helper_cmd("login", ["--platform", "twitch"])
            self.assertEqual(cmd[1:], ["--_internal-login", "--platform", "twitch"])
            cmd2 = build_helper_cmd("kick_worker", ["--config-file", "x.json"])
            self.assertEqual(cmd2[1:], ["--_internal-kick-worker", "--config-file", "x.json"])

    def test_sub_rewards_parsing_matching_and_dedup(self) -> None:
        now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        bt = BandwidthTracker()
        tw = TwitchProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        rw = tw._parse_reward_campaign(
            {
                "id": "sas-1",
                "name": "Support Rust Streamers",
                "brand": "Facepunch",
                "summary": "Gift 2 subs to unlock the skin.",
                "status": "ACTIVE",
                "startsAt": (now - timedelta(hours=1)).isoformat(),
                "endsAt": (now + timedelta(days=2)).isoformat(),
                "game": {"id": "1", "displayName": "Rust"},
                "unlockRequirements": {"subsGoal": 2},
                "rewards": [{"name": "Golden AK"}],
                "externalURL": "https://twitch.tv/drops/campaigns",
            },
            now,
        )
        self.assertIsNotNone(rw)
        assert rw is not None
        self.assertEqual(rw.id, "twitch:sas-1")
        self.assertEqual(rw.required_subs, 2)
        self.assertEqual(rw.rule_type, "gift_sub")
        self.assertEqual(rw.reward_names, ["Golden AK"])

        # Süresi dolmuş kampanya dönmemeli
        self.assertIsNone(
            tw._parse_reward_campaign(
                {"id": "old", "name": "Old", "endsAt": (now - timedelta(hours=1)).isoformat()},
                now,
            )
        )

        # Kick abonelik kuralı (rule.id=2) normal izleme kampanyası olmamalı
        kp = KickProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        raw_sub = {
            "id": "ksub-1",
            "name": "Valorant Sub Drop",
            "status": "active",
            "rule": {"id": 2, "name": "Gift 2 subscriptions"},
            "ends_at": (now + timedelta(days=3)).isoformat(),
            "category": {"id": 5, "name": "VALORANT"},
            "rewards": [{"id": "kr1", "name": "Buddy", "required_units": 2}],
        }
        self.assertIsNone(kp._parse_campaign(raw_sub, now))
        k_sub = kp._parse_sub_reward(raw_sub, now)
        self.assertIsNotNone(k_sub)
        assert k_sub is not None
        self.assertEqual(k_sub.rule_type, "gift_sub")
        self.assertEqual(k_sub.required_subs, 2)

        # CHZZK TIME_BASED olmayan ödül
        cz = ChzzkProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        cz.last_sub_rewards = []
        cz_camp = cz._parse_campaign(
            {
                "campaignNo": 99,
                "title": "Sub Event",
                "state": "OPEN",
                "categoryValue": "Rust",
                "endDate": (now + timedelta(days=1)).isoformat(),
                "rewardList": [{"rewardNo": 1, "title": "Sub Box", "conditionType": "SUBSCRIPTION", "conditionForMinutes": 0}],
            },
            {},
            now,
        )
        self.assertIsNone(cz_camp)
        self.assertEqual(len(cz.last_sub_rewards), 1)
        self.assertEqual(cz.last_sub_rewards[0].rule_type, "subscribe")

        # Motor eşleştirme, tekilleştirme ve gizleme
        with tempfile.TemporaryDirectory() as tmp:
            engine = MinerEngine(store=LocalStore(Path(tmp)))
            engine.config.priority_games = ["Rust"]
            engine._runtimes["twitch"].sub_rewards = [
                rw,
                SubRewardReminder(id="twitch:other", platform="twitch", name="Other", game_name="UnrelatedGame"),
            ]
            sent_titles: list[str] = []

            async def _fake_notify(**kwargs):
                sent_titles.append(str(kwargs.get("title", "")))
                return True, None

            with patch.object(engine.notifier, "notify", side_effect=_fake_notify):
                n1 = asyncio.run(engine._notify_new_sub_rewards())
                n2 = asyncio.run(engine._notify_new_sub_rewards())
            self.assertEqual(n1, 1)
            self.assertEqual(n2, 0)
            self.assertEqual(len(sent_titles), 1)
            self.assertIn("Rust", sent_titles[0])

            engine.dismiss_sub_reward("twitch:sas-1")
            visible_ids = [s["id"] for s in engine.get_sub_rewards()]
            self.assertNotIn("twitch:sas-1", visible_ids)
            all_ids = [s["id"] for s in engine.get_sub_rewards(include_dismissed=True)]
            self.assertIn("twitch:sas-1", all_ids)
            engine.reset_sub_rewards()
            self.assertIn("twitch:sas-1", [s["id"] for s in engine.get_sub_rewards()])

    def test_queue_and_parse_targets(self) -> None:
        self.assertEqual(parse_queue_target("https://kick.com/Sinks")[:2], ("kick", "sinks"))
        self.assertEqual(parse_queue_target("https://www.twitch.tv/Shroud")[:2], ("twitch", "shroud"))
        self.assertEqual(parse_queue_target("https://youtu.be/abc123XYZ")[:2], ("youtube", "watch?v=abc123XYZ"))
        self.assertEqual(parse_queue_target("mychan", "twitch")[:2], ("twitch", "mychan"))

        with tempfile.TemporaryDirectory() as tmp:
            store = LocalStore(Path(tmp))
            engine = MinerEngine(store=store)
            q1 = engine.add_queue_item("https://kick.com/alice", target_minutes=60)
            q2 = engine.add_queue_item("https://kick.com/bob", target_minutes=0)
            self.assertEqual(len(engine.queue), 2)
            self.assertTrue(engine.move_queue_item(q2.id, -1))
            self.assertEqual(engine.queue[0].id, q2.id)
            asyncio.run(engine.queue_item_action(q1.id, "pause"))
            self.assertEqual(q1.status, "paused")
            asyncio.run(engine.queue_item_action(q1.id, "reset"))
            self.assertEqual(q1.status, "queued")
            self.assertEqual(q1.elapsed_seconds, 0)
            # Canlı kalan öğe yeniden yüklemede queued'a dönmeli
            q2.status = "live"
            store.save_queue(engine.queue)
            reloaded = store.load_queue()
            self.assertEqual(reloaded[0].status, "queued")

            # Kampanyadan kanalları kuyruğa ekleme
            camp = _make_campaign("kc1", "Rust")
            camp.platform = "kick"
            camp.is_general = False
            camp.allowed_channel_logins = ["c_one", "c_two"]
            camp.allowed_channels = [
                ChannelPreview(login="c_one", display_name="COne", avatar_url="https://img/1.png"),
                ChannelPreview(login="c_two", display_name="CTwo"),
            ]
            engine._runtimes["kick"].campaigns = [camp]
            added = engine.add_campaign_to_queue("kick", "kc1", target_minutes=90)
            self.assertEqual(len(added), 2)
            self.assertTrue(engine.remove_queue_item(q1.id))

    def test_cookies_io_parsers(self) -> None:
        netscape = "\n".join(
            [
                "# Netscape HTTP Cookie File",
                "#HttpOnly_.twitch.tv\tTRUE\t/\tTRUE\t0\tauth-token\ttw_tok_abc",
                ".kick.com\tTRUE\t/\tTRUE\t0\tsession_token\tkick_tok_123",
                ".example.com\tTRUE\t/\tFALSE\t0\tignored\t1",
            ]
        )
        tw_c = parse_netscape_cookies(netscape, "twitch")
        self.assertEqual(len(tw_c), 1)
        self.assertEqual(cookies_to_login_payload("twitch", tw_c)["token"], "tw_tok_abc")
        kk_c = parse_netscape_cookies(netscape, "kick")
        self.assertEqual(cookies_to_login_payload("kick", kk_c)["token"], "kick_tok_123")
        with self.assertRaises(AuthRequiredError):
            cookies_to_login_payload("twitch", [])

        json_raw = json.dumps([{"name": "NID_AUT", "value": "a1", "domain": ".naver.com"}, {"name": "NID_SES", "value": "s1", "domain": ".naver.com"}])
        cz_c = parse_netscape_cookies(json_raw, "chzzk")
        self.assertEqual(cookies_to_login_payload("chzzk", cz_c)["nid_aut"], "a1")

    def test_kick_scope_and_twitch_helpers(self) -> None:
        now = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)
        g_camp = _make_campaign("g1", "Rust", hours_left=5)
        g_camp.platform = "kick"
        g_camp.is_general = True
        s_camp = _make_campaign("s1", "Rust", hours_left=20)
        s_camp.platform = "kick"
        s_camp.is_general = False

        cfg = AppConfig(kick_drop_scope=KickDropScope.STREAMERS_FIRST)
        self.assertEqual([c.id for c in select_candidate_campaigns([g_camp, s_camp], cfg, now=now)], ["s1", "g1"])
        cfg.kick_drop_scope = KickDropScope.STREAMERS_ONLY
        self.assertEqual([c.id for c in select_candidate_campaigns([g_camp, s_camp], cfg, now=now)], ["s1"])
        cfg.kick_drop_scope = KickDropScope.GENERAL_ONLY
        self.assertEqual([c.id for c in select_candidate_campaigns([g_camp, s_camp], cfg, now=now)], ["g1"])

        # Twitch AvailableDrops & ChannelPointsContext
        tw = TwitchProvider(config_getter=lambda: AppConfig(auto_claim_channel_points=True, available_drops_check=True), bandwidth=BandwidthTracker(), log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        tw.account.authenticated = True
        ch1 = LiveChannel(platform="twitch", id="10", login="alice", display_name="Alice")
        ch2 = LiveChannel(platform="twitch", id="20", login="bob", display_name="Bob")

        async def _fake_gql(ops):
            if isinstance(ops, list):
                return [
                    {"data": {"channel": {"viewerDropCampaigns": [{"id": "c-target"}]}}},
                    {"data": {"channel": {"viewerDropCampaigns": []}}},
                ]
            if ops["operationName"] == "ChannelPointsContext":
                return {"data": {"community": {"id": "10", "channel": {"self": {"communityPoints": {"availableClaim": {"id": "cl-1"}}}}}}}
            return {"data": {"claimCommunityPoints": {"error": None}}}

        with patch.object(tw, "_gql_request", side_effect=_fake_gql):
            kept = asyncio.run(tw._filter_by_available_drops([ch1, ch2], _make_campaign("c-target", "Rust")))
            self.assertEqual([c.login for c in kept], ["alice"])
            claimed = asyncio.run(tw.check_and_claim_channel_points(ch1))
            self.assertEqual(claimed, 1)

    def test_instance_lock_debug_dump_and_v11_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "lock.file"
            l1 = InstanceLock(lock_path)
            l2 = InstanceLock(lock_path)
            self.assertTrue(l1.acquire())
            self.assertFalse(l2.acquire())
            l1.release()
            self.assertTrue(l2.acquire())
            l2.release()

            store = LocalStore(Path(tmp))
            engine = MinerEngine(store=store)
            for rt in engine._runtimes.values():
                rt.provider.supports_public_campaigns = False
            engine.config.discord_webhook_url = "https://discord.com/api/webhooks/123/secret"
            engine.config.telegram_bot_token = "999:tg_secret"
            engine.config.proxy_url = "http://user:pass@127.0.0.1:8080"
            dump = engine.get_debug_dump()
            self.assertEqual(dump["state"]["config"]["discord_webhook_url"], "***REDACTED***")
            self.assertEqual(dump["state"]["config"]["telegram_bot_token"], "***REDACTED***")
            self.assertEqual(dump["state"]["config"]["proxy_url"], "***REDACTED***")

            engine._runtimes["twitch"].sub_rewards = [
                SubRewardReminder(id="twitch:r1", platform="twitch", name="Sub Pack", game_name="Rust")
            ]
            app = create_app(engine)
            with TestClient(app) as client:
                self.assertEqual(client.get("/static/i18n.js").status_code, 200)
                sr = client.get("/api/sub-rewards").json()["sub_rewards"]
                self.assertEqual(len(sr), 1)
                self.assertEqual(client.post("/api/sub-rewards/twitch:r1/dismiss").status_code, 200)
                self.assertEqual(len(client.get("/api/sub-rewards").json()["sub_rewards"]), 0)
                self.assertEqual(client.post("/api/sub-rewards/reset").status_code, 200)
                self.assertEqual(len(client.get("/api/sub-rewards").json()["sub_rewards"]), 1)

                add_r = client.post("/api/queue", json={"target": "https://kick.com/sinks", "target_minutes": 30})
                self.assertEqual(add_r.status_code, 200)
                qid = add_r.json()["item"]["id"]
                self.assertEqual(len(client.get("/api/queue").json()["queue"]), 1)
                self.assertEqual(client.post(f"/api/queue/{qid}/action", json={"action": "pause"}).status_code, 200)
                self.assertEqual(client.post("/api/queue/stop").status_code, 200)
                self.assertEqual(client.delete(f"/api/queue/{qid}").status_code, 200)
                self.assertEqual(client.get("/api/channels").status_code, 200)
                self.assertEqual(client.get("/api/debug/dump").status_code, 200)

                cfg_r = client.put("/api/config", json={"theme": "light", "language": "en"})
                self.assertEqual(cfg_r.status_code, 200)
                self.assertEqual(cfg_r.json()["config"]["theme"], "light")
                self.assertEqual(cfg_r.json()["config"]["language"], "en")

    def test_v11_env_vars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_p = Path(tmp) / ".env"
            env_p.write_text(
                "SDM_PROXY_URL=http://127.0.0.1:9000\n"
                "SDM_TELEGRAM_BOT_TOKEN=1:abc\n"
                "SDM_TELEGRAM_CHAT_ID=42\n"
                "SDM_KICK_DROP_SCOPE=streamers_first\n"
                "SDM_REMIND_SUB_REWARDS=false\n"
                "SDM_LANGUAGE=fr\n"
                "SDM_THEME=light\n",
                encoding="utf-8",
            )
            keys = ("SDM_PROXY_URL", "SDM_TELEGRAM_BOT_TOKEN", "SDM_TELEGRAM_CHAT_ID", "SDM_KICK_DROP_SCOPE", "SDM_REMIND_SUB_REWARDS", "SDM_LANGUAGE", "SDM_THEME")
            with patch.dict(os.environ, {k: "" for k in keys}, clear=False):
                for k in keys:
                    os.environ.pop(k, None)
                re_env = load_runtime_env(env_p)
            self.assertEqual(re_env.config_overrides["proxy_url"], "http://127.0.0.1:9000")
            self.assertEqual(re_env.config_overrides["telegram_chat_id"], "42")
            self.assertEqual(re_env.config_overrides["kick_drop_scope"], "streamers_first")
            self.assertFalse(re_env.config_overrides["remind_sub_rewards"])
            self.assertEqual(re_env.config_overrides["language"], "fr")
            self.assertEqual(re_env.config_overrides["theme"], "light")

    def test_ten_platforms_and_inactive_campaigns(self) -> None:
        bt = BandwidthTracker()
        # Yeni 4 platform kayıtlı ve URL kuyruk ayrıştırması çalışmalı
        self.assertEqual(parse_queue_target("https://live.vkvideo.ru/c1ymba")[:2], ("vkvideo", "c1ymba"))
        self.assertEqual(parse_queue_target("https://live.bilibili.com/7734200")[:2], ("bilibili", "7734200"))
        self.assertEqual(parse_queue_target("https://www.douyu.com/138243")[:2], ("douyu", "138243"))
        self.assertEqual(parse_queue_target("https://fb.gg/FacebookGaming")[:2], ("facebook", "FacebookGaming"))

        # VK Video Live stream ayrıştırma
        vk = VkVideoProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        ch = vk._parse_stream(
            "c1ymba",
            {
                "id": "st-1",
                "isOnline": True,
                "title": "Rust [DROPS]",
                "count": {"viewers": 120},
                "category": {"id": "cat-1", "title": "Rust"},
                "user": {"id": 9, "displayName": "C1yMba", "avatarUrl": "https://img/a.png"},
                "data": [{"playerUrls": [{"type": "live_playback_hls", "url": "https://cdn/live.m3u8"}]}],
            },
        )
        self.assertIsNotNone(ch)
        assert ch is not None
        self.assertTrue(ch.drops_enabled)
        self.assertEqual(ch.playback_url, "https://cdn/live.m3u8")

        # Facebook Gaming cookie doğrulama
        fb = FacebookGamingProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        acc = asyncio.run(fb.login_with_credentials({"c_user": "10001", "xs": "tok"}))
        self.assertTrue(acc.authenticated)
        self.assertEqual(acc.user_id, "10001")

        # Douyu & Bilibili nesne kontrolü
        dy = DouyuProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        self.assertFalse(dy.has_saved_credentials())
        bl = BilibiliProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        self.assertFalse(bl.has_saved_credentials())

        # Ödülsüz UPCOMING Twitch kampanyası korunmalı ve is_finished False olmalı
        now = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)
        tw = TwitchProvider(config_getter=AppConfig, bandwidth=bt, log_fn=lambda *_: None, save_session_fn=lambda *_: None)
        up = tw._parse_campaign(
            {
                "id": "up-1",
                "name": "Upcoming Event",
                "status": "UPCOMING",
                "startAt": (now + timedelta(days=2)).isoformat(),
                "endAt": (now + timedelta(days=5)).isoformat(),
                "self": {"isAccountConnected": False},
                "accountLinkURL": "https://example.com/link",
                "game": {"id": "99", "displayName": "FutureGame"},
                "timeBasedDrops": [],
            },
            {},
            now,
        )
        self.assertIsNotNone(up)
        assert up is not None
        self.assertEqual(up.status, CampaignStatus.UPCOMING)
        self.assertFalse(up.is_finished)
        self.assertFalse(up.is_account_linked)

        # Sıralama: active+linked -> active+unlinked -> upcoming -> expired
        with tempfile.TemporaryDirectory() as tmp:
            engine = MinerEngine(store=LocalStore(Path(tmp)))
            self.assertEqual(len(engine._runtimes), 10)
            engine._runtimes["twitch"].campaigns = [
                _make_campaign("exp", "G", status=CampaignStatus.EXPIRED),
                up,
                _make_campaign("unlnk", "G", linked=False),
                _make_campaign("act", "G", linked=True),
            ]
            ordered_ids = [c["id"] for c in engine.get_campaigns_list("twitch")]
            self.assertEqual(ordered_ids, ["act", "unlnk", "up-1", "exp"])


if __name__ == "__main__":
    unittest.main()

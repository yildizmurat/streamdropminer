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

from dropminer.bandwidth import BandwidthTracker
from dropminer.desktop import build_helper_cmd
from dropminer.engine import MinerEngine, select_candidate_campaigns
from dropminer.env_config import load_runtime_env
from dropminer.models import (
    AppConfig,
    CampaignStatus,
    DropCampaign,
    DropReward,
    PriorityMode,
)
from dropminer.providers.base import AuthRequiredError, looks_like_challenge
from dropminer.providers.chzzk import ChzzkProvider
from dropminer.providers.kick import KickProvider
from dropminer.providers.soop import SoopProvider
from dropminer.providers.steam import SteamProvider
from dropminer.providers.twitch import TwitchProvider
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

        # 3) Priority only
        cfg.priority_mode = PriorityMode.PRIORITY_ONLY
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


if __name__ == "__main__":
    unittest.main()

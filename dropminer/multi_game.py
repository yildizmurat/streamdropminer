"""Birden çok oyunun ödülünü aynı dönemde ilerletme (`multi_game` ayarı).

- `turns`: oyunlar sırayla, her biri `multi_game_minutes` dakika izlenir. Platform biriken dakikaları sakladığı için
  hiçbir ilerleme kaybolmaz.
- `two`: ana kanalın yanında başka bir oyunun kanalı da izlenir. Twitch ve Kick hesap başına tek yayını saydığını
  söylediğinden sonuç varsayılmaz, ölçülür: iki oyunun aldığı dakikaların toplamı geçen süreyi belirgin biçimde
  aşmıyorsa ikinci kanal kapatılır ve o hesapta oyunlar sırayla izlenir.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from .models import DropCampaign, DropReward, LiveChannel, WatchSession, game_key, utc_now
from .providers.base import BLOCKING_ERRORS

if TYPE_CHECKING:
    from .engine import _PlatformRuntime

_CHECK_SECONDS = 1200.0  # iki oyunun dakikaları bu kadar süre sonra karşılaştırılır
_WORKING_CHECK_SECONDS = 3600.0
_RETRY_SECONDS = 300.0
_SIDE_RETRY_SECONDS = 120.0
_TWO_STREAMS_RATIO = 1.4  # tek yayın sayılıyorsa toplam, geçen süreye (1.0) yakın kalır
_FAILED_CHECKS = 2
_ONE_STREAM_SECONDS = 7 * 86_400.0  # ölçüm sonucu bu kadar süre geçerlidir
_NOT_LIVE_SECONDS = 900.0
_MAX_LOOKUPS = 10  # bir seferde en çok bu kadar kampanyanın canlı kanalı aranır
_ALMOST_DONE_MINUTES = 10


class MultiGame:
    def _init_multi_game(self) -> None:
        self.one_stream: dict[str, float] = self.store.load_json("one_stream.json", {})  # hesap -> yeniden denenecek an

    # --- Hangi biçim geçerli? ---

    def _two_games(self, rt: _PlatformRuntime) -> bool:
        return (
            self.config.multi_game == "two"
            and rt.provider.can_watch_two()
            and self.one_stream.get(rt.provider.name, 0.0) <= time.time()
        )

    def _takes_turns(self, rt: _PlatformRuntime) -> bool:
        return self.config.multi_game != "off" and rt.provider.tier == "full" and not self._two_games(rt)

    def _multi_game_state(self, rt: _PlatformRuntime) -> str:
        """Panel için: "" | turns | one_stream | trying | two | pinned."""
        if self._two_games(rt):
            return "" if rt.status.side_campaign_id is None else "two" if rt.side_works else "trying"
        if not self._takes_turns(rt):
            return ""
        if rt.status.watch_session is not None and rt.status.watch_session.manual_override:
            return "pinned"  # elle seçilen kampanya bitene kadar sıra beklemede kalır
        return "one_stream" if self.config.multi_game == "two" and rt.provider.can_watch_two() else "turns"

    def _multi_game_changed(self) -> None:
        """Ayar değişince ölçüm sonucu ve sıra baştan başlar."""
        if self.one_stream:
            self.one_stream = {}
            self.store.save_json("one_stream.json", {})
        for rt in self._runtimes.values():
            rt.turns.clear()
            rt.turn_game = None
            rt.side_due = 0.0

    async def _find_other_game(
        self, rt: _PlatformRuntime, session: WatchSession
    ) -> tuple[DropCampaign, list[LiveChannel]] | None:
        """Şu an izlenenden başka, yayıncısı canlı olan ilk oyun."""
        now_m = time.monotonic()
        current = game_key(session.game_name)
        lookups = 0
        for camp in self._candidates(rt):
            if camp.any_game or game_key(camp.game_name) == current or rt.not_live.get(camp.id, 0.0) > now_m:
                continue
            if lookups >= _MAX_LOOKUPS:
                return None
            lookups += 1
            try:
                channels = await self._live_channels_for(rt, camp)
            except BLOCKING_ERRORS:
                raise
            except Exception as exc:
                self.log("DEBUG", rt.provider.name, f"{camp.game_name} için canlı kanal aranamadı: {exc}")
                channels = []
            channels = [
                c
                for c in channels
                if c.login.lower() != session.channel.login.lower() and rt.skipped_channels.get(c.login, 0.0) <= now_m
            ]
            if channels:
                return camp, channels
            rt.not_live[camp.id] = now_m + _NOT_LIVE_SECONDS
        return None

    # --- Sırayla izleme ---

    def _order_by_turns(self, rt: _PlatformRuntime, rows: list[DropCampaign]) -> None:
        if rt.turns and self._takes_turns(rt):
            rows.sort(key=lambda c: rt.turns.get(game_key(c.game_name), 0.0))  # sırasını en eski savan önce

    async def _next_turn(
        self, rt: _PlatformRuntime, session: WatchSession, camp: DropCampaign, reward: DropReward
    ) -> float | None:
        """Oyunun süresi dolduysa ve başka oyunun yayıncısı canlıysa ona geçer."""
        if not self._takes_turns(rt) or session.manual_override or session.queue_item_id:
            return None
        now_m, minutes, game = time.monotonic(), self.config.multi_game_minutes, game_key(camp.game_name)
        if rt.turn_game != game:
            rt.turn_game, rt.turn_due = game, now_m + minutes * 60
        if now_m < rt.turn_due:
            return None
        rt.turn_due = now_m + _RETRY_SECONDS
        # Bitmek üzere olan ödül bırakılmaz; ara verilirse yetişmeyecek olan da öyle
        if reward.remaining_minutes <= _ALMOST_DONE_MINUTES or not camp.can_finish(reward, utc_now() + timedelta(minutes=minutes)):
            return None
        found = await self._find_other_game(rt, session)
        if found is None:
            return None
        other, channels = found
        rt.turns[game] = now_m
        rt.turn_game = None
        rt.next_target = (other.id, channels[0].login)
        self.log("INFO", rt.provider.name, f"{camp.game_name} sırasını tamamladı, {other.game_name} izlenecek.")
        await self._end_session(rt)
        self._schedule_state_broadcast()
        return 0.0

    # --- İki kanal birden ---

    def _is_side_only(self, rt: _PlatformRuntime, camp: DropCampaign) -> bool:
        """Kampanya ana kanalda değil, ikinci kanalda mı ilerliyor?"""
        side, session = rt.status.side_channel, rt.status.watch_session
        if rt.status.side_campaign_id is None or side is None or session is None:
            return False
        return camp.id != session.campaign_id and camp.progresses_on(side) and not camp.progresses_on(session.channel)

    async def _sync_second_game(self, rt: _PlatformRuntime) -> bool:
        """İkinci oyunun kanalını açar, sürdürür ve ölçer. O kanal açıksa `True` döner."""
        status, session, now_m = rt.status, rt.status.watch_session, time.monotonic()
        wanted = session is not None and session.campaign_id is not None and self._two_games(rt)
        if status.side_campaign_id is not None:
            if not wanted or not self._second_game_useful(rt, session):
                await self._stop_side_watch(rt)
            elif not (await rt.provider.tick_side_watch())[0]:
                rt.side_failures += 1
                if rt.side_failures >= 3:
                    rt.skipped_channels[status.side_channel.login] = now_m + _RETRY_SECONDS
                    await self._stop_side_watch(rt)
            else:
                rt.side_failures = 0
                if now_m >= rt.side_check_due:
                    await self._check_two_games(rt)
        if not wanted or status.side_campaign_id is not None or now_m < rt.side_due or not self._two_games(rt):
            return status.side_campaign_id is not None
        rt.side_due = now_m + _SIDE_RETRY_SECONDS
        found = await self._find_other_game(rt, session)
        if found is None:
            return False
        camp, channels = found
        await self._stop_side_watch(rt)  # yalnızca puan için açılmış kanal yerini ödüle bırakır
        for channel in channels[:3]:
            if await rt.provider.start_side_watch(channel, camp):
                status.side_channel, status.side_campaign_id = channel, camp.id
                rt.side_failures = rt.side_failed_checks = 0
                rt.side_works = False
                self._start_measuring(rt)
                self.log("INFO", rt.provider.name, f"İkinci kanal açıldı: {channel.display_name} — {camp.game_name} / {camp.name}")
                self._schedule_state_broadcast()
                return True
            rt.skipped_channels[channel.login] = now_m + _RETRY_SECONDS
        return False

    def _second_game_useful(self, rt: _PlatformRuntime, session: WatchSession) -> bool:
        side = rt.status.side_channel
        camp = next((c for c in rt.campaigns if c.id == rt.status.side_campaign_id), None)
        if side is None or camp is None or side.login.lower() == session.channel.login.lower():
            return False
        if game_key(camp.game_name) == game_key(session.game_name) or self._next_reward(camp, slack=5) is None:
            return False
        seen = rt.tracked_channels.get(side.login.lower())  # canlı bildirimle güncellenir
        return seen is None or (seen.is_live and camp.can_watch_on(seen))

    def _side_progress(self, rt: _PlatformRuntime) -> dict[str, Any] | None:
        """Panel için: ikinci kanaldaki oyun ve sıradaki ödülü."""
        camp = next((c for c in list(rt.campaigns) if c.id == rt.status.side_campaign_id), None)
        reward = camp.next_watchable_reward(utc_now()) if camp is not None else None
        if camp is None or reward is None:
            return None
        return {"game_name": camp.game_name, "campaign_name": camp.name, "reward": reward.to_public_dict()}

    def _start_measuring(self, rt: _PlatformRuntime, seconds: float = _CHECK_SECONDS) -> None:
        rt.side_base = {r.id: r.current_minutes for c in rt.campaigns for r in c.rewards}
        rt.side_base_mono = time.monotonic()
        rt.side_check_due = rt.side_base_mono + seconds

    async def _read_gains(self, rt: _PlatformRuntime) -> tuple[dict[str, int], float]:
        """Ölçüm başından beri oyunların aldığı dakikalar (platformun kendi kaydından) ve geçen süre."""
        await self.refresh_campaigns(rt.provider.name, quiet=True)
        gains: dict[str, int] = {}
        for camp in rt.campaigns:
            gained = max((r.current_minutes - rt.side_base.get(r.id, r.current_minutes) for r in camp.rewards), default=0)
            if gained > 0:
                gains[camp.game_name] = max(gains.get(camp.game_name, 0), gained)
        return gains, (time.monotonic() - rt.side_base_mono) / 60

    async def _check_two_games(self, rt: _PlatformRuntime) -> None:
        try:
            gains, elapsed = await self._read_gains(rt)
        except BLOCKING_ERRORS:
            raise
        except Exception as exc:
            rt.side_check_due = time.monotonic() + _RETRY_SECONDS
            self.log("DEBUG", rt.provider.name, f"İki oyunun ilerlemesi ölçülemedi: {exc}")
            return
        if sum(gains.values()) >= elapsed * _TWO_STREAMS_RATIO:
            if not rt.side_works:
                self.log("INFO", rt.provider.name, f"İki oyun birden ilerliyor ({self._gains_text(gains, elapsed)}).")
            rt.side_works, rt.side_failed_checks = True, 0
            self._start_measuring(rt, _WORKING_CHECK_SECONDS)
            return
        rt.side_failed_checks += 1
        if rt.side_failed_checks < _FAILED_CHECKS:  # ödül biterken ölçülmüş olabilir; bir kez daha bakılır
            self._start_measuring(rt)
        else:
            await self._use_one_stream(rt, gains, elapsed)

    async def _second_game_took_over(self, rt: _PlatformRuntime) -> bool:
        """Ana kanalın ilerlemesi durdu; süre ikinci kanala mı yazılıyor? Öyleyse ikinci kanal kapatılır."""
        camp = next((c for c in rt.campaigns if c.id == rt.status.side_campaign_id), None)
        if camp is None:
            return False
        gains, elapsed = await self._read_gains(rt)
        if not gains.get(camp.game_name):
            return False
        await self._use_one_stream(rt, gains, elapsed)
        return True

    async def _use_one_stream(self, rt: _PlatformRuntime, gains: dict[str, int], elapsed: float) -> None:
        name = rt.provider.name
        self.one_stream = {**self.one_stream, name: time.time() + _ONE_STREAM_SECONDS}
        self.store.save_json("one_stream.json", self.one_stream)
        await self._stop_side_watch(rt)
        self.log(
            "WARNING",
            name,
            f"{rt.provider.display_name} iki yayını birden saymadı ({self._gains_text(gains, elapsed)}). "
            f"İkinci kanal kapatıldı; {'elle seçilen kampanya bitince ' if self._multi_game_state(rt) == 'pinned' else ''}"
            f"oyunlar sırayla, {self.config.multi_game_minutes} dakikada bir değişerek izlenecek.",
        )
        self._schedule_state_broadcast()

    @staticmethod
    def _gains_text(gains: dict[str, int], elapsed: float) -> str:
        parts: list[Any] = [f"{game}: {minutes} dk" for game, minutes in sorted(gains.items(), key=lambda row: -row[1])]
        return f"{round(elapsed)} dakikada " + (", ".join(parts) or "hiç ilerleme olmadı")

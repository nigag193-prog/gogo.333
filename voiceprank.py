"""Adam's voice in voice channels (adam 2026-12-15).

Adam records three short audios himself and drops them in sounds/:
  tarhib.*    welcome, played the first time a member joins voice
  fi9.*       "fi9 m3ana a lmlawi", after the mute prank works
  majmo3in.*  "hay hay 3la wlad l9 majmo3in", for a gathered group

1. First voice join ever: GOGO joins and plays the welcome audio.
2. Muted long (adam 2026-12-30): a member muted in voice for 15 minutes
   is moved to AFK only. No repeated moves, no sound, nothing else.
3. Group: now and then, when 4+ members are gathered in one voice
   channel, GOGO drops in and plays majmo3in.

Owner/Founder, bots, AFK and owner channels are never touched. If an
audio file is missing the feature quietly does nothing for it.
"""
import asyncio
import glob
import os
import random
import time

import discord

HERE = os.path.dirname(os.path.abspath(__file__))
MUTE_AFTER = 15 * 60
_busy = set()                 # guild ids where GOGO is doing a voice bit
_muted_since = {}             # (guild, user) -> ts
_prank_cooldown = {}          # (guild, user) -> ts
_group_last = {}              # guild -> ts
_welcome_pending = set()      # (guild, user) welcome audio in flight


def _sound(name):
    for base in (os.environ.get("DATA_DIR"), HERE):
        if base:
            hits = sorted(glob.glob(os.path.join(base, "sounds", name + ".*")))
            if hits:
                return hits[0]
    return None


def _exempt(guild, member):
    if member is None or member.bot or member.id == guild.owner_id:
        return True
    # Exact role names only: "Founder Fan" is not Founder (same bug class
    # adam had fixed in the ban guard on 2026-12-30). But the real roles
    # are "👑 Owner" / "💫 [HR] Founder": stripping decorations must keep
    # the HR tag removable, else Founder himself gets moved to AFK.
    import re
    for r in getattr(member, "roles", []):
        plain = re.sub(r"[^\w ]", " ", re.sub(r"\[.*?\]", "", r.name))
        plain = re.sub(r"\s+", " ", plain).strip().lower()
        if plain in ("owner", "founder", "fonder", "co owner", "hr owner",
                     "hr founder"):
            return True
    return False


def _ok_channel(guild, channel):
    if channel is None or not isinstance(channel, discord.VoiceChannel):
        return False
    if guild.afk_channel and channel.id == guild.afk_channel.id:
        return False
    return "owner" not in channel.name.casefold()


async def _play(bot, channel, name):
    path = _sound(name)
    if not path or channel.guild.id in _busy:
        if not path:
            bot.log(f"[voiceprank] sounds/{name}.* missing, skipping")
        return False
    guild = channel.guild
    vc = guild.voice_client
    if vc is not None and vc.is_playing():
        return False                      # never interrupt audio in progress
    # If GOGO was already sitting in voice (/stay), go back there after;
    # only disconnect when this bit is what connected him.
    home = vc.channel if vc is not None else None
    _busy.add(guild.id)
    try:
        if vc is None:
            vc = await channel.connect(timeout=15)
        elif vc.channel.id != channel.id:
            await vc.move_to(channel)
        try:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            exe = "ffmpeg"
        done = asyncio.Event()
        loop = asyncio.get_running_loop()
        vc.play(discord.FFmpegPCMAudio(path, executable=exe),
                after=lambda e: loop.call_soon_threadsafe(done.set))
        await asyncio.wait_for(done.wait(), timeout=60)
        await asyncio.sleep(1)
        return True
    except Exception as e:
        bot.log(f"[voiceprank] play {name} failed: {e}")
        return False
    finally:
        _busy.discard(guild.id)
        vc = guild.voice_client
        if vc is not None:
            try:
                if home is None:
                    await vc.disconnect(force=True)
                elif home.id != channel.id:
                    await vc.move_to(home)
                # home == channel: /stay put him here, leave him here
            except Exception:
                pass


_afk_fail_last = {}           # guild -> ts, throttle failure log


def _afk_channel(guild):
    afk = getattr(guild, "afk_channel", None)
    if afk is not None:
        return afk
    # AFK channel exists by name but was never set in Server Settings:
    # guild.afk_channel is None then, and the move silently never happens.
    for c in guild.voice_channels:
        if "afk" in c.name.casefold():
            return c
    return None


async def _mute_prank(bot, guild, member, origin):
    # adam 2026-12-30: muted long -> move to AFK only, nothing else
    key = (guild.id, member.id)
    afk = _afk_channel(guild)
    # Recheck at move time: he may have unmuted / left / moved already.
    if (member.voice is None or member.voice.channel is None
            or not member.voice.self_mute
            or member.voice.channel.id != origin.id):
        _muted_since.pop(key, None)
        return
    if afk is None:
        # No AFK anywhere: keep the timer so it retries, log once an hour
        # instead of failing silently forever.
        _muted_since[key] = time.time() - MUTE_AFTER
        if time.time() - _afk_fail_last.get(guild.id, 0) > 3600:
            _afk_fail_last[guild.id] = time.time()
            bot.log(f"[voiceprank] no AFK channel in {guild.name}, "
                    f"cannot move muted {member}")
        return
    if member.voice.channel.id == afk.id:
        _muted_since.pop(key, None)
        return
    try:
        await member.move_to(afk, reason="GOGO: muted long, AFK")
        _muted_since.pop(key, None)
        bot.log(f"[voiceprank] muted 15min: {member} -> AFK ({afk.name})")
    except discord.HTTPException as e:
        # e.g. AFK full or Move Members missing: retry next minute,
        # log throttled, never silent. No 6h cooldown: if he comes back
        # and mutes another full 15 minutes, he goes to AFK again.
        _muted_since[key] = time.time() - MUTE_AFTER
        if time.time() - _afk_fail_last.get(guild.id, 0) > 3600:
            _afk_fail_last[guild.id] = time.time()
            bot.log(f"[voiceprank] AFK move failed for {member}: {e}")


async def prank_now(bot, guild, member, times=5, sounds=2):
    """Owner ordered it now (adam 2026-12-16): move him `times` times,
    put him back, join his voice, play `sounds` of adam's audios, leave."""
    if member.voice is None or member.voice.channel is None:
        return f"❌ {member.display_name} ma kaynch f voice daba."
    origin = member.voice.channel
    others = [c for c in guild.voice_channels if c.id != origin.id and _ok_channel(guild, c)]
    if not others:
        return "❌ Ma l9itch voice channels akhrin bach n-moveh."
    bot.log(f"[voiceprank] owner prank on {member} in {guild.name}")
    for i in range(max(1, min(int(times or 5), 10))):
        if member.voice is None or member.voice.channel is None:
            return f"❌ {member.display_name} khraj men voice, wa9aft."
        try:
            await member.move_to(others[i % len(others)], reason="GOGO: owner prank")
        except discord.HTTPException as e:
            return f"❌ Ma 9dartch n-moveh: {e}"
        await asyncio.sleep(2)
    if member.voice is not None and member.voice.channel is not None:
        try:
            await member.move_to(origin, reason="GOGO: owner prank, put back")
        except discord.HTTPException:
            pass
    played = 0
    for name in ("fi9", "majmo3in", "tarhib")[:max(0, min(int(sounds or 0), 3))]:
        if member.voice is None or member.voice.channel is None:
            break
        if await _play(bot, member.voice.channel, name):
            played += 1
    return (f"🎤 Moveit {member.display_name} {times} marrat, raj3tou l {origin.name}, "
            f"dkhalt 3ando w tla9t {played} sawt w khrajt.")


async def play_named(bot, guild, names, member=None):
    # adam's own voice first: he ordered it to hear it, not the busiest room
    channel = None
    if member is not None:
        m = guild.get_member(member.id) or member
        if getattr(m, "voice", None) is not None:
            channel = m.voice.channel
    if channel is None:
        channel = max(guild.voice_channels, key=lambda c: len([m for m in c.members if not m.bot]), default=None)
    if channel is None or not [m for m in channel.members if not m.bot]:
        return "❌ Ma kayn ta wahd f voice daba."
    played = []
    for name in names:
        if await _play(bot, channel, name):
            played.append(name)
    return f"🔊 Dkhalt l {channel.name} w tla9t {', '.join(played) or 'walou'}."


async def play_all_soundboard(bot, guild, member):
    """adam 2026-12-19: join MY voice and play ALL server soundboard sounds.
    No moving anyone. Returns to /stay home after, or leaves."""
    if member.voice is None or member.voice.channel is None:
        return "❌ Nta ma kaynch f voice daba, dkhal l voice w 3awd goulha."
    channel = member.voice.channel
    sounds = list(getattr(guild, "soundboard_sounds", []) or [])
    if not sounds:
        try:
            sounds = list(await guild.fetch_soundboard_sounds())
        except Exception as e:
            return f"❌ Ma 9dartch njib soundboard d server: {e}"
    if not sounds:
        return "❌ Server ma fih ta soundboard sound."
    vc = guild.voice_client
    home = vc.channel if vc is not None else None
    played = 0
    _busy.add(guild.id)  # /stay watchdog must not drag GOGO home mid-sounds
    try:
        if vc is None:
            vc = await channel.connect(timeout=15)
        elif vc.channel.id != channel.id:
            await vc.move_to(channel)
        try:
            await guild.change_voice_state(channel=channel, self_mute=False, self_deaf=False)
        except Exception:
            pass
        await asyncio.sleep(1)
        bot.log(f"[voiceprank] soundboard: {len(sounds)} sounds in {channel.name}")
        first_error = None
        for s in sounds:
            if member.voice is None or member.voice.channel is None:
                break
            if getattr(s, "available", True) is False:
                continue
            try:
                # discord.py: VoiceChannel.send_sound (2.5+), NOT
                # send_soundboard_sound (that name is disnake's) --
                # the wrong name failed every sound silently.
                await channel.send_sound(s)
                played += 1
                bot.log(f"[voiceprank] soundboard played {getattr(s,'name',s)}")
            except Exception as e:
                bot.log(f"[voiceprank] soundboard {getattr(s,'name',s)} failed: {e}")
                if played == 0:
                    first_error = e
                    break        # same failure would hit every sound
            await asyncio.sleep(4)
        if played == 0 and first_error is not None:
            return (f"❌ Dkhalt l {channel.name} walakin ta sound ma tla9: "
                    f"{first_error}. Chouf permission Use Soundboard + Speak "
                    f"dyal GOGO f had channel.")
    except Exception as e:
        return f"❌ Ma 9dartch ndkhol l voice: {e}"
    finally:
        _busy.discard(guild.id)
        vc = guild.voice_client
        if vc is not None:
            try:
                if home is None:
                    await vc.disconnect(force=True)
                elif home.id != channel.id:
                    await vc.move_to(home)
            except Exception:
                pass
    return f"🔊 Dkhalt 3andek l {channel.name} w tla9t {played}/{len(sounds)} soundboard d server kamlin."


async def _watch_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            now = time.time()
            for guild in bot.guilds:
                for channel in guild.voice_channels:
                    humans = [m for m in channel.members if not m.bot]
                    for member in humans:
                        key = (guild.id, member.id)
                        if _exempt(guild, member) or not _ok_channel(guild, channel):
                            _muted_since.pop(key, None)
                            continue
                        if member.voice and member.voice.self_mute:
                            since = _muted_since.setdefault(key, now)
                            if now - since >= MUTE_AFTER:
                                # _mute_prank owns the timer now: it
                                # clears on success/unmute, keeps it on
                                # failure so the move retries.
                                asyncio.create_task(
                                    _mute_prank(bot, guild, member, channel))
                        else:
                            _muted_since.pop(key, None)
                    # group bit: 4+ gathered, now and then
                    if (len(humans) >= 4 and _ok_channel(guild, channel)
                            and now - _group_last.get(guild.id, 0) > 3 * 3600
                            and guild.id not in _busy
                            and _sound("majmo3in")     # no file yet: keep the slot
                            and random.random() < 0.05):
                        _group_last[guild.id] = now
                        asyncio.create_task(_play(bot, channel, "majmo3in"))
        except Exception as e:
            bot.log(f"[voiceprank] loop error: {e}")
        await asyncio.sleep(60)


def _seed_guild(conn, guild):
    """First run in a guild: everyone already in the server counts as
    seen, so the welcome audio is only for members who join the server
    after this feature exists (adam: a NEW member's first voice join),
    not for every old member's next voice join. -> True if seeded now."""
    conn.execute("CREATE TABLE IF NOT EXISTS voice_seeded("
                 "guild INTEGER PRIMARY KEY)")
    if conn.execute("SELECT 1 FROM voice_seeded WHERE guild=?",
                    (guild.id,)).fetchone():
        return False
    for m in guild.members:
        if not m.bot:
            conn.execute("INSERT OR IGNORE INTO voice_seen VALUES(?,?)",
                         (guild.id, m.id))
    conn.execute("INSERT OR IGNORE INTO voice_seeded VALUES(?)", (guild.id,))
    conn.commit()
    return True


async def _welcome(bot, conn, member, channel):
    """Play tarhib; mark the member seen ONLY if it actually played, so
    a missing sounds/tarhib.* (adam uploads it after recording) or a
    busy GOGO does not eat a new member's one welcome."""
    key = (member.guild.id, member.id)
    try:
        if member not in channel.members:
            return                        # already left: try again next join
        if await _play(bot, channel, "tarhib"):
            conn.execute("INSERT OR IGNORE INTO voice_seen VALUES(?,?)", key)
            conn.commit()
    finally:
        _welcome_pending.discard(key)


def register(bot):
    conn = bot.db.conn
    conn.execute("CREATE TABLE IF NOT EXISTS voice_seen("
                 "guild INTEGER, user INTEGER, PRIMARY KEY(guild, user))")
    conn.commit()
    original = bot.on_voice_state_update

    async def on_voice_state_update(member, before, after):
        await original(member, before, after)
        try:
            guild = member.guild
            if before.channel is not None or after.channel is None:
                return
            if _exempt(guild, member) or not _ok_channel(guild, after.channel):
                return
            if _seed_guild(conn, guild):
                return                    # existing members: no welcome
            seen = conn.execute(
                "SELECT 1 FROM voice_seen WHERE guild=? AND user=?",
                (guild.id, member.id)).fetchone()
            key = (guild.id, member.id)
            if not seen and key not in _welcome_pending:
                _welcome_pending.add(key)
                bot.log(f"[voiceprank] first voice join: {member} in {guild.name}")
                asyncio.create_task(_welcome(bot, conn, member, after.channel))
        except Exception as e:
            bot.log(f"[voiceprank] welcome error: {e}")

    bot.on_voice_state_update = on_voice_state_update
    started = {"v": False}
    original_on_ready = bot.on_ready

    async def on_ready():
        await original_on_ready()
        for guild in bot.guilds:
            _seed_guild(conn, guild)
        if not started["v"]:
            started["v"] = True
            asyncio.create_task(_watch_loop(bot))

    bot.on_ready = on_ready

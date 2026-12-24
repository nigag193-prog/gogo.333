"""Bab lWirata + Bab Ghadab GOGO (adam 2026-12-24, dirhom kamlin).

Wirata: li jabtih l server mas2oul 3lih. Invitee wsal Warn3 strip
wala ban, inviter dyalo kaytsama f channel, kaykhsar chwiya XP w
smiyto katb9a mktoba f record.
Ghadab: mizan ghadab dyal server kamel, kola warn kayzido, kayn9as
kola nhar, simana bla saban kayrja3 zero. Ghadab 3ali: smahli
katwalli juj marrat w Warn2 reminder kayji bkri (max mara f nhar).
"""
import time

import discord
from discord import app_commands

HIGH = 10            # anger at/above this = rules tighten
MAX_ANGER = 30
DECAY_PER_DAY = 2
CALM_RESET = 7 * 86400
XP_STRIP = 100
XP_BAN = 250


def _cfg(bot, guild):
    return bot.config.setdefault(str(guild.id), {}).setdefault("ghadab", {})


def anger(bot, guild, now=None):
    """Current anger, applying daily decay + calm week reset."""
    now = now or time.time()
    cfg = _cfg(bot, guild)
    value = float(cfg.get("value", 0))
    last = float(cfg.get("last_decay", now))
    days = int((now - last) // 86400)
    changed = False
    if days > 0:
        value = max(0.0, value - days * DECAY_PER_DAY)
        cfg["last_decay"] = last + days * 86400
        changed = True
    last_insult = float(cfg.get("last_insult", 0))
    if value and last_insult and now - last_insult >= CALM_RESET:
        value = 0.0
        changed = True
    if changed or "value" not in cfg:
        cfg["value"] = value
        cfg.setdefault("last_decay", now)
        try:
            bot.persist()
        except Exception:
            pass
    return value


def bump_anger(bot, guild, amount=1, now=None):
    now = now or time.time()
    value = min(MAX_ANGER, anger(bot, guild, now) + amount)
    cfg = _cfg(bot, guild)
    cfg["value"] = value
    cfg["last_insult"] = now
    cfg.setdefault("last_decay", now)
    try:
        bot.persist()
    except Exception:
        pass
    return value


def cool_anger(bot, guild, amount=1):
    """False warn removed on appeal: GOGO cools by the anger it added."""
    cfg = _cfg(bot, guild)
    value = max(0.0, anger(bot, guild) - amount)
    cfg["value"] = value
    try:
        bot.persist()
    except Exception:
        pass
    return value


def is_high(bot, guild):
    return anger(bot, guild) >= HIGH


def apology_multiplier(bot, guild):
    """High anger: smahli ababa gogo must be said twice as often."""
    return 2 if is_high(bot, guild) else 1


def warn2_delay(bot, guild):
    """Seconds before first Warn2 reminder. High anger sooner, but the
    tag itself stays max once a day per member (adam anti spam)."""
    return 12 * 3600 if is_high(bot, guild) else 86400


def _inviter_id(bot, guild, user_id):
    try:
        row = bot.db.conn.execute(
            "SELECT inviter FROM invite_joins WHERE guild=? AND user=? "
            "ORDER BY ts DESC LIMIT 1", (guild.id, user_id)).fetchone()
    except Exception:
        return None
    return row[0] if row else None


async def wirata(bot, guild, member, channel, kind):
    """Invitee stripped/banned: inviter pays small XP and is named.
    kind is 'strip' or 'ban'. Returns inviter id or None."""
    inviter_id = _inviter_id(bot, guild, member.id)
    if not inviter_id or inviter_id == member.id:
        return None
    inviter = guild.get_member(inviter_id)
    if inviter is not None and (inviter.bot or inviter.id == guild.owner_id):
        return None
    want = XP_BAN if kind == "ban" else XP_STRIP
    lost = 0
    try:
        _, xp = bot.db.rank(guild.id, inviter_id)
        lost = min(want, max(0, int(xp)))
        if lost:
            bot.db.add_xp(guild.id, inviter_id, -lost, cooldown=0)
    except Exception:
        lost = 0
    try:
        cfg = bot.config.setdefault(str(guild.id), {}).setdefault("wirata", {})
        rec = cfg.setdefault("record", [])
        rec.append({"inviter": inviter_id, "invitee": member.id,
                    "kind": kind, "xp": lost, "ts": time.time()})
        del rec[:-50]
        bot.persist()
    except Exception:
        pass
    who = inviter.mention if inviter else f"<@{inviter_id}>"
    fate = "tbana" if kind == "ban" else "thaydo lih rolat b Warn 3"
    text = (f"🚪 {who} nta li jbti {member.mention} l server a sahbi, "
            f"w daba howa {fate}. Bab lWirata: khsarti {lost} XP, "
            "rabbih nta ila bghitih yb9a n9i.")
    try:
        if channel is not None:
            await channel.send(text)
    except discord.HTTPException:
        pass
    try:
        if inviter is not None:
            await inviter.send(text)
    except Exception:
        pass
    return inviter_id


def register(bot):
    @bot.tree.command(name="ghadab",
                      description="Mizan ghadab GOGO dyal server")
    @app_commands.guild_only()
    async def ghadab(interaction: discord.Interaction):
        value = anger(bot, interaction.guild)
        filled = int(round(value / MAX_ANGER * 10))
        bar = "🔥" * filled + "⬜" * (10 - filled)
        state = ("GOGO ghdban, smahli juj marrat w Warn 2 reminder bkri"
                 if value >= HIGH else
                 "GOGO hani, 9awanin normal" if value == 0 else
                 "GOGO kaytsakhan, hdiw chwiya")
        await interaction.response.send_message(
            f"🌡️ **Ghadab GOGO: {int(value)}/{MAX_ANGER}**\n{bar}\n{state}. "
            "Kola saban kayzid l ghadab, kola nhar kayn9as, simana "
            "bla saban kayrja3 zero.")


"""Role self-service, warning/moderation and command guard for GOGO."""
import asyncio
import json
import random
import re
import time
import datetime

import discord
from discord import app_commands

import doors

WARN_ROLE_NAMES = ["⚠️ Warn 1", "⚠️ Warn 2", "⚠️ Warn 3"]
MAX_GIVE_ROLE = "🌟 [HR] Legend"
LEGEND_OK = {"mention_everyone", "move_members"}

SELF_CLAIM_ROLE_ORDER = [
    "🌟 [HR] Legend",
    "🎮 [HR] Gamer",
    "🤍 [HR] Friends",
    "🎥 [HR] Streamer",
]

# Hermanos animated emojis for the public role panel.
# The bot finds them by name in the server; IDs are not required.
ROLE_PANEL_EMOJIS = {
    "🌟 [HR] Legend": "hermanos_lion_king",
    "🎮 [HR] Gamer": "508330dance",
    "🤍 [HR] Friends": "hermanos_brothers_handshake",
    "🎥 [HR] Streamer": "hermanos_shadow",
}

PANEL_DECORATION_EMOJI = "746660koleksi"


INSULT_WORDS = {
    "fuck", "fucking", "shit", "bitch", "asshole", "idiot", "stupid", "retard",
    "pute", "putain", "merde", "connard", "connasse", "salope",
    "zamel", "zaml", "9a7ba", "m9wd", "mkhwr", "7mar", "hmar", "kelb",
    "kalb", "sb", "sbb", "sabb", "t9awd", "9awd", "khra", "zbi",
    "tabon", "9lawi", "bghal", "mkalkh", "mklakh", "khanz", "jahil",
    "weldl9a7ba", "l9a7ba", "7ayawan", "hayawan",
    "t7wa", "t7wi", "n7wi", "7wi", "t7aw", "n3l", "la3na",
    # famous Darija saban (adam 2026-12-16): any of these aimed at GOGO
    # in his channel = roast + warn, no AI vote.
    "waldl9", "weldl9", "waldl9a7ba", "weldl9a7ba", "l9a7ba", "9a7ba",
    "nhwi", "yhwi", "thwi", "7way", "zamlbok", "zamelbok", "thawa", "t7awa", "hwi", "hwih", "thwa",
    "9awad", "9awd", "l9awad", "9lawi", "zab", "zbi", "tabon", "tboun",
    "khr", "khra", "waskh", "wskh", "mwsakh", "7mar", "bghal", "kelb",
    "mklakh", "mkalkh", "jahil", "khanz", "7ayawan", "zamel", "zaml",
    "m9wd", "m9awd", "t9awd", "t9wad", "t9wd", "9wad", "l97ba", "l9a7ba", "l9hba", "9a7ba", "sabb", "sab", "n3l", "la3nat", "yank",
    "wldl9", "krk", "kark", "karkk", "zabi", "tramtk", "trmtk", "nkhachi",
    "كلب", "حمار", "قحبة", "قحب", "خرا", "وسخ", "متخلف", "غبي", "سير تقود",
    "زامل", "تقود", "بغل", "مكالخ", "جاهل", "خانز", "حيوان",
}
WEAK_INSULT_WORDS = {
    "kelb", "kalb", "hmar", "7mar", "hayawan", "7ayawan", "bghal",
    "jahil", "khra", "khr", "shit", "merde", "stupid", "idiot",
    "sab", "sbb", "sabb", "n3l", "la3na", "la3nat", "khanz",
    "waskh", "wskh", "mwsakh",
    "كلب", "حمار", "حيوان", "بغل", "جاهل", "خرا", "غبي", "وسخ", "خانز",
}
SERVER_WORDS = {"server", "serveur", "سيرفر", "السيرفر", "servera", "srv"}
OWNER_WORDS = {"owner", "المالك", "مول السيرفر", "مولسيرفر", "مول", "admin", "ادمين"}

# Detect a custom Discord emoji or a Unicode emoji at the start of a role name.
_EMOJI_PREFIX = re.compile(
    r"^(<a?:[A-Za-z0-9_]{2,32}:\d+>|"
    r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]"
    r"(?:\ufe0f|\u200d[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]"
    r"|[\U0001F3FB-\U0001F3FF]|\u20e3)*)\s*"
)


def _role_emoji_and_label(role):
    name = role.name.strip()
    match = _EMOJI_PREFIX.match(name)

    if not match:
        return None, name[:80] or "Role"

    token = match.group(1)
    label = name[match.end():].strip() or name

    try:
        emoji = (
            discord.PartialEmoji.from_str(token)
            if token.startswith("<")
            else token
        )
    except (TypeError, ValueError):
        emoji = None

    return emoji, label[:80]


def _panel_emoji(role):
    """Get the configured animated Hermanos emoji for this role."""
    emoji_name = ROLE_PANEL_EMOJIS.get(role.name)

    if emoji_name:
        emoji = discord.utils.get(role.guild.emojis, name=emoji_name)
        if emoji is not None:
            return emoji

    # Keep the original role emoji as fallback.
    fallback, _ = _role_emoji_and_label(role)
    return fallback


def _panel_decoration(guild):
    """Get the extra animated emoji used in the panel title."""
    return discord.utils.get(
        guild.emojis,
        name=PANEL_DECORATION_EMOJI,
    )


def init_tables(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS warns("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, guild INTEGER, "
        "user INTEGER, reason TEXT, ts REAL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS role_requests("
        "guild INTEGER, user INTEGER, role INTEGER, ts REAL)"
    )
    # Warn-cycle stage, persisted: stripped=1 once the first 3 warns have
    # stripped the member to Member-only, so the NEXT 3 ban. Without this
    # a brand-new member who never had roles was banned on his first 3
    # warns, skipping the strip stage. reset_ts persists the same-burst
    # guard across restarts too.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS warn_cycle("
        "guild INTEGER, user INTEGER, stripped INTEGER DEFAULT 0, "
        "reset_ts REAL DEFAULT 0, PRIMARY KEY(guild, user))"
    )
    conn.commit()


def _cfg(bot, guild):
    return bot.gcfg(guild)


def _roles(guild):
    return {r.name: r for r in guild.roles}


def _max_role(guild, cfg):
    role = discord.utils.get(guild.roles, name=MAX_GIVE_ROLE)
    if role:
        return role

    acfg = cfg.get("assistant") or {}
    rid = acfg.get("max_role_id")
    return guild.get_role(int(rid or 0))


def giveable_roles(guild, cfg):
    """Only the approved self-claim roles, in the requested order."""
    limit = _max_role(guild, cfg)
    me = guild.me

    if limit is None or me is None:
        return []

    excluded = set((cfg.get("assistant") or {}).get("exclude_ids") or [])
    roles_by_name = {r.name: r for r in guild.roles}
    out = []

    dangerous = (
        "administrator", "manage_guild", "manage_roles", "manage_channels",
        "manage_messages", "manage_webhooks", "manage_nicknames",
        "manage_emojis_and_stickers", "manage_threads", "manage_events",
        "kick_members", "ban_members", "moderate_members", "mention_everyone",
        "view_audit_log", "move_members", "mute_members", "deafen_members",
        "view_guild_insights",
    )

    for name in SELF_CLAIM_ROLE_ORDER:
        role = roles_by_name.get(name)

        if (
            role is None
            or role.is_default()
            or role.managed
            or role.id in excluded
        ):
            continue

        tolerated = LEGEND_OK if role.name == MAX_GIVE_ROLE else ()

        if any(
            getattr(role.permissions, perm, False)
            for perm in dangerous
            if perm not in tolerated
        ):
            continue

        out.append(role)

    return out


def _warn_count(bot, guild, user_id):
    row = bot.db.conn.execute(
        "SELECT COUNT(*) FROM warns WHERE guild=? AND user=?",
        (guild.id, user_id),
    ).fetchone()
    return int(row[0] if row else 0)


def _set_warn_role(guild, member, level):
    roles = [discord.utils.get(guild.roles, name=n) for n in WARN_ROLE_NAMES]
    target = roles[min(level, 3) - 1] if level else None

    async def apply():
        # Returns False when the warn role could not be put in place
        # (role missing/renamed, above GOGO, no Manage Roles): callers
        # that report to adam must not claim a clean Warn n/3 then.
        # The DB count stays the truth either way.
        ok = target is not None or not level
        member_roles = getattr(member, "roles", None)
        if member_roles is None:
            return False
        for role in roles:
            if role and role in member_roles and role != target:
                _mark_own_warn(guild.id, member.id, [role.id])
                try:
                    await member.remove_roles(role, reason="warning escalation")
                except discord.HTTPException:
                    ok = False

        if target and target not in member_roles:
            try:
                await member.add_roles(target, reason=f"warning {level}/3")
            except discord.HTTPException:
                ok = False
        return ok

    return apply


def _looks_like_insult(content):
    s = content.lower().strip()
    # Elongated spellings ("keeeelb", "9a7baaa") and letter-by-letter
    # spellings ("k.e.l.b") must still reach the AI classifier: collapse
    # repeated letters and drop separators for the pre-filter check.
    # This list only decides when to ASK the AI; the AI still decides
    # whether it is a real insult and who it targets (adam's rule).
    collapsed = re.sub(r"(.)\1+", r"\1", s)
    squashed = re.sub(r"[^\w\u0600-\u06ff]", "", collapsed)
    words = set(re.findall(r"[\w\u0600-\u06ff']+", collapsed))
    return bool(words & INSULT_WORDS) or any(
        insult in collapsed or insult in squashed
        for insult in INSULT_WORDS if len(insult) >= 5
    )

def _looks_like_strong_insult(content):
    s = (content or "").lower().strip()
    collapsed = re.sub(r"(.)\1+", r"\1", s)
    squashed = re.sub(r"[^\w\u0600-\u06ff]", "", collapsed)
    words = set(re.findall(r"[\w\u0600-\u06ff']+", collapsed))
    strong = INSULT_WORDS - WEAK_INSULT_WORDS
    if re.search(r"(naes|n3as|n3s|na3s)\s+(mae|m3a|ma)\s+(khatk|khtak|mok|omok)", s):
        return True
    if re.search(r"(yadk|yadek|ydk)\s+fog\s+(zabi|zaby|tramtk)", s):
        return True
    return bool(words & strong) or any(
        insult in collapsed or insult in squashed
        for insult in strong if len(insult) >= 5
    )


_own_warn_changes = {}   # (guild, user, role_id) -> expiry: warn removals the bot itself made
_warn_locks = {}         # (guild, user) -> asyncio.Lock: one insult at a time per member
_warn_cycle_reset = {}   # (guild, user) -> epoch of the last strip/ban cycle reset
_warn_audit_warned = False


def _mark_own_warn(guild_id, user_id, role_ids):
    for rid in role_ids:
        _own_warn_changes[(guild_id, user_id, rid)] = time.time() + 60


def _is_auto_role(role):
    """Roles GOGO re-grants by itself (XP ladder / HR XP on restart sweep
    and level-up, Voice Ghost): they must not count as 'roles the owner
    gave back', or the ban stage of the warn cycle can never happen."""
    return (role.name.startswith("⭐ Level ") or role.name == "⭐ HR XP"
            or role.name == "👻 Ghost")


def _is_owner_founder(guild, member):
    if member is None:
        return False
    if member.id == guild.owner_id:
        return True
    # Exact names only (2026-12-31 audit): "Founder Fan" is NOT Founder --
    # substring here let a Fan holder skip warns and reset others' warns.
    import re as _re
    for r in getattr(member, "roles", []):
        plain = _re.sub(r"[^\w ]", " ", _re.sub(r"\[.*?\]", " ", r.name))
        plain = _re.sub(r"\s+", " ", plain).strip().lower()
        if plain in ("owner", "founder", "fonder", "co owner", "hr owner",
                     "hr founder", "مؤسس", "اونر", "أونر"):
            return True
    return False


def _member_role(guild):
    fallback = None
    for r in guild.roles:
        if r.managed:
            continue
        label = re.sub(r"^[^\w]+", "", r.name).strip().casefold()
        if label == "member":
            return r
        if fallback is None and "member" in r.name.casefold():
            fallback = r
    return fallback


def _reset_warns(bot, guild, user_id):
    bot.db.conn.execute("DELETE FROM warns WHERE guild=? AND user=?",
                        (guild.id, user_id))
    bot.db.conn.commit()


def _cycle_state(bot, guild, user_id):
    """(stripped, reset_ts) for the warn cycle; (0, 0) if never stripped."""
    try:
        row = bot.db.conn.execute(
            "SELECT stripped, reset_ts FROM warn_cycle WHERE guild=? AND user=?",
            (guild.id, user_id)).fetchone()
    except Exception:
        return 0, 0
    return (int(row[0] or 0), float(row[1] or 0)) if row else (0, 0)


def _set_cycle(bot, guild, user_id, stripped, reset_ts=None):
    bot.db.conn.execute(
        "INSERT INTO warn_cycle(guild, user, stripped, reset_ts) VALUES(?,?,?,?) "
        "ON CONFLICT(guild, user) DO UPDATE SET stripped=excluded.stripped, "
        "reset_ts=excluded.reset_ts",
        (guild.id, user_id, int(stripped),
         time.time() if reset_ts is None else reset_ts))
    bot.db.conn.commit()


async def _classify_insult(bot, message):
    """AI decides (adam: machi lista, AI y-3raf wach saban w chkon
    l-mustahdaf). Returns target: owner|server|bot|staff|member|none.
    Member-vs-member insults are allowed; only server/owner/bot/staff
    targets earn a warn."""
    guild = message.guild
    owner = guild.get_member(guild.owner_id)
    system = (
        "You classify one Discord message from a Moroccan Darija server. "
        "Decide if it contains a real insult (saban) in Darija, Arabic, "
        "French or English, any spelling/typos, and who it targets. "
        "Darija saban can be a whole phrase, not one word. Understand "
        "meaning like a Moroccan. Joking between friends "
        "with mild words is not a real insult. "
        f"The server is called {guild.name}. The server owner is "
        f"{owner.display_name if owner else 'the owner'}. The bot is GOGO. "
        "Targets: 'owner' (insults the server owner), 'server' (insults "
        "the server itself or anything in it: channels, roles, rules), "
        "'bot' (insults GOGO the bot), 'staff' (insults admins/mods), "
        "'member' (insults a normal member only), 'none' (no insult). "
        "REPORTING or QUOTING an insult is NOT insulting: 'rah taysabk' "
        "(he is insulting you), 'galk ...', or repeating what someone "
        "else said targets 'none' for the speaker. An insult aimed at a "
        "named/mentioned normal member targets 'member' even in the "
        "ask-GOGO channel. Vulgar JOKE about a third person, named or "
        "not ('had bziga chno khaso', 'had sahbi zamel chno khaso', "
        "'khaso li yhwih') is banter between friends: target "
        "'member' or 'none', never 'bot', unless the insult is "
        "clearly aimed at GOGO/owner/server/staff ('nta zamel', "
        "'zamel agogo'). "
        'Reply ONLY JSON: {"insult": true/false, "target": "..."}')
    def _who(m):
        if m is None:
            return "unknown"
        if m.id == guild.owner_id:
            kind = "server owner"
        elif m.id == guild.me.id:
            kind = "GOGO the bot"
        elif _is_owner_founder(guild, m):
            kind = "owner/founder"
        elif getattr(getattr(m, "guild_permissions", None),
                     "manage_messages", False):
            kind = "staff"
        else:
            kind = "normal member"
        return f"{m.display_name} ({kind})"

    lines = [f"Author: {_who(message.author)}",
             f"Message: {message.content[:500]}"]
    if "ask-gogo" in getattr(message.channel, "name", ""):
        lines.append("Context: this is the ask-GOGO channel; the author is "
                     "talking TO GOGO the bot, so an insult with no other "
                     "target here targets 'bot' - unless he is reporting/"
                     "quoting someone or insulting a named member.")
    if message.mentions:
        lines.append("Mentions: " + ", ".join(_who(m) for m in message.mentions))
    ref = getattr(getattr(message, "reference", None), "resolved", None)
    if ref is not None and getattr(ref, "author", None) is not None:
        lines.append(f"Replying to {_who(ref.author)} who said: "
                     f"{(ref.content or '')[:200]}")
    try:
        import assistant
        # Fast path: never let classification stall the reply. On
        # timeout the message passes (no warn) and the answer goes out.
        raw = await asyncio.wait_for(asyncio.to_thread(
            assistant._gemini, getattr(bot, "ai_key", None), system,
            "\n".join(lines), True), timeout=8)
        data = json.loads(re.sub(r"^```(?:json)?|```$", "", (raw or "").strip(),
                                 flags=re.I).strip())
        if data.get("insult") and data.get("target") in (
                "owner", "server", "bot", "staff", "member"):
            return data["target"]
    except Exception as e:
        bot.log(f"[warn] insult classify failed: {e}")
        return "unknown"
    return "none"


def _might_be_server_insult(message):
    """Cheap pre-filter so the AI is not called on every message: only
    when the message mentions the owner/bot, names the server/owner/bot,
    or contains a known insult word (AI then decides the real target)."""
    guild = message.guild
    text = message.content or ""
    low = text.casefold()
    def _protected(m):
        # Owner/Founder/staff/GOGO: a message aimed at them must reach
        # the AI even when the insult word is not in the pre-filter
        # list, otherwise "AI decides" never happens for staff targets.
        return (m is not None and (
            m.id in (guild.owner_id, guild.me.id)
            or _is_owner_founder(guild, m)
            or getattr(getattr(m, "guild_permissions", None),
                       "manage_messages", False)))

    if any(_protected(m) for m in message.mentions):
        return True
    ref = getattr(getattr(message, "reference", None), "resolved", None)
    if ref is not None and _protected(getattr(ref, "author", None)):
        return True
    words = set(re.findall(r"[\w\u0600-\u06ff']+", low))
    if words & SERVER_WORDS or words & OWNER_WORDS:
        return True
    if guild.name.casefold() in low or "gogo" in low or "hermanos" in low:
        return True
    return _looks_like_insult(text)


def clear_apology_record(bot, guild, user_id):
    """Ban = fresh start if he ever rejoins (adam): drop the recorded
    pre-strip roles, apology progress and insult history, so saying
    'smahli ababa gogo' after an unban cannot hand back old roles."""
    try:
        cfg = bot.config.setdefault(str(guild.id), {}).setdefault(
            "ownertools", {})
        changed = False
        for key in ("apology", "apology_progress", "insults",
                    "warn2_since", "last_apology"):
            if cfg.get(key, {}).pop(str(user_id), None) is not None:
                changed = True
        if changed:
            bot.persist()
    except Exception as e:
        bot.log(f"[warn] apology record clear failed for {user_id}: {e}")


async def apology_check(bot, message):
    """Exact phrase only; serialised with warns/appeals for the same
    member, so a direct warn and an apology in the same second cannot
    strip and restore over each other."""
    if not message.guild or message.author.bot:
        return False
    text = re.sub(r"\s+", " ", (message.content or "").strip().casefold()).strip("!.،؟?")
    if text != "smahli ababa gogo":
        return False
    lock = _warn_locks.setdefault((message.guild.id, message.author.id),
                                  asyncio.Lock())
    async with lock:
        return await _apology_check_locked(bot, message)


async def _apology_check_locked(bot, message):
    """adam 2026-12-16: stripped member who says exactly 'smahli ababa
    gogo' gets his roles back and warns cleared. Insulting instead earns
    the next warn through the normal cycle."""
    if not message.guild or message.author.bot:
        return False
    text = re.sub(r"\s+", " ", (message.content or "").strip().casefold()).strip("!.،؟?")
    if text != "smahli ababa gogo":
        return False
    guild = message.guild
    member = guild.get_member(message.author.id) or message.author
    try:
        cfg = bot.config.setdefault(str(guild.id), {}).setdefault("ownertools", {})
        pending = (cfg.get("apology") or {}).pop(str(member.id), None)
        if pending is not None:
            bot.persist()
    except Exception:
        pending = None
    warn2_apology = False
    if pending is None:
        # Stripped with no real roles to record (new member with only
        # Member/XP roles), or stripped before the apology record
        # existed: roles_request_check already tells him to say the
        # phrase, so the phrase must still clear his warns/cycle -
        # otherwise he apologises exactly as told and still gets
        # banned on the next 3 warns.
        try:
            stripped, _ = _cycle_state(bot, guild, member.id)
        except Exception:
            stripped = 0
        if not stripped:
            # Idea 7: the Warn 2 reminder tells him to say the phrase,
            # so saying it at Warn 2 must clear the warns and stop the
            # hourly tags - otherwise he obeys and nothing happens.
            if _warn_count(bot, guild, member.id) != 2:
                return False
            warn2_apology = True
        pending = []
    try:
        cfg2 = bot.config.setdefault(str(guild.id), {}).setdefault("ownertools", {})
        insults = cfg2.get("insults", {}).get(str(member.id), [])
        need = max(1, len(insults)) * doors.apology_multiplier(bot, guild)
        prog = cfg2.setdefault("apology_progress", {})
        done = int(prog.get(str(member.id), 0)) + 1
        if done < need:
            prog[str(member.id)] = done
            if not warn2_apology:
                # put pending back until all apologies said
                cfg2.setdefault("apology", {})[str(member.id)] = pending
            bot.persist()
            await message.channel.send(
                f"🤖 {member.mention} mazal {need - done} a zamel. Sabti "
                f"{need} marrat, goul smahli ababa gogo 3la kol wahda.")
            return True
        prog.pop(str(member.id), None)
        cfg2.get("insults", {}).pop(str(member.id), None)
        cfg2.get("warn2_since", {}).pop(str(member.id), None)
        cfg2.setdefault("last_apology", {})[str(member.id)] = time.time()
        bot.persist()
    except Exception:
        pass
    roles = [guild.get_role(int(r)) for r in pending if str(r).isdigit()]
    roles = [r for r in roles if r is not None and not r.managed and r < guild.me.top_role]
    try:
        if roles:
            await member.add_roles(*roles, reason="apology: smahli ababa gogo")
    except discord.HTTPException:
        pass
    _reset_warns(bot, guild, member.id)
    _set_cycle(bot, guild, member.id, 0)
    if warn2_apology:
        try:
            await _set_warn_role(guild, member, 0)()
        except Exception:
            pass
        await message.channel.send(
            f"✅ {member.mention} hanya, warnat rj3o zero w ma ghadi "
            "n-b9a n-tagik. Ms ila sabti tani f nafs sa3a, warn double "
            "a zamel.")
        return True
    await message.channel.send(
        f"✅ {member.mention} hanya, raj3t lik rolat dyalek w warnat rj3o "
        "zero. Ms hani ghadi n-hsab lik warnat 3awd, w kol mara tji "
        "t-rghabni n-raj3hom lik a zamel.")
    return True


async def roles_request_check(bot, message):
    """adam 2026-12-16: stripped member asks in chat for his roles back;
    GOGO recognises him and tells him to say 'smahli ababa gogo'."""
    if not message.guild or message.author.bot:
        return False
    text = (message.content or "").casefold()
    if "rol" not in text or not any(w in text for w in
            ("bghit", "raj3", "rj3", "rad", "3ti", "bghithom")):
        return False
    guild = message.guild
    member = guild.get_member(message.author.id) or message.author
    try:
        cfg = (bot.config.get(str(guild.id)) or {}).get("ownertools") or {}
        pending = (cfg.get("apology") or {}).get(str(member.id))
    except Exception:
        pending = None
    if not pending:
        # stripped before the apology record existed: recognise him anyway
        try:
            stripped, _ = _cycle_state(bot, guild, member.id)
        except Exception:
            stripped = 0
        if not stripped:
            return False
    await message.channel.send(
        f"🤖 {member.mention} ah, nta li kanti kat-sab, jma3 kark dik "
        "l-mara. Yallah tlab smaha w goul b sah kima maktouba: "
        "**smahli ababa gogo** w ghadi n-raj3 lik rolat dyalek.")
    return True


_TRIVIAL_WORDS = {
    "salam", "salamu", "alaykum", "labas", "kidayer", "kidayr", "bikhir",
    "hamdullah", "hamdulillah", "sba7", "lkhir", "msa", "bslama", "ah",
    "wakha", "safi", "ok", "okay", "merci", "choukran", "shoukran",
    "allah", "y3awnek", "y3awnk", "nadi", "mzyan", "zwin", "bravo",
    "hh", "hhh", "hhhh", "lol", "mdr", "ptdr", "haha", "hahaha",
}


def _is_trivial_ask(content):
    """adam 2026-12-17 fast path: greetings/emoji/links/commands in
    ask-gogo must NOT pay an AI classifier call before the reply.
    Only messages made ENTIRELY of trivial words skip it, so a real
    phrase (insult or question) still reaches the classifier."""
    s = (content or "").strip().casefold()
    s = re.sub(r"<@!?\d+>", " ", s)                 # mentions
    s = re.sub(r"https?://\S+", " ", s)             # links
    if s.startswith(("/", "!")):
        return True
    words = re.findall(r"[\w\u0600-\u06ff']+", s)
    if not words:
        return True                                  # emoji / punctuation only
    return all(w in _TRIVIAL_WORDS or re.fullmatch(r"h{2,}", w)
               for w in words)


def _is_reporting_insult(content):
    """'rah taysabk' is NEWS, not an insult by the speaker (adam
    2026-12-17): the reporter must never earn the warn. Only when the
    message carries no strong insult of its own."""
    s = (content or "").casefold()
    if not re.search(r"(taysab\w*|kaysab\w*|kay-sab\w*|sabk|sabek|"
                     r"gal\s+lik|galk)\b", s):
        return False
    return not _looks_like_strong_insult(content)


def _is_third_person_banter(content):
    """adam 2026-12-22 banter: vulgar joke ABOUT someone else ('had
    bziga chno khaso', 'had sahbi zamel chno khaso', 'khaso li
    yhwih') is tfah GOGO answers in kind, not an insult aimed at
    GOGO - the speaker must not earn a forced warn for it. Direct
    address still warns: 'nta zamel', 'zamel agogo', 'w dak zaml
    gogo', anything naming server/owner."""
    s = (content or "").casefold()
    words = re.findall(r"[\w\u0600-\u06ff']+", s)
    if not words:
        return False
    # Darija kamla, ay ktaba: Latin, Arabic script, stretched letters
    # ('haaad sahbiii', 'هاد صاحبي') all read the same.
    flat = [re.sub(r"(.)\1+", r"\1", w) for w in words]
    if any(w in ("nta", "nti", "server", "serveur", "owner", "admin",
                 "mod", "mods", "lmod", "staf", "hermanos",
                 "نتا", "نتي", "سيرفر", "السيرفر", "ادمين", "ستاف")
           for w in flat):
        return False
    # insult stuck to gogo/agogo = aimed at GOGO, however framed,
    # incl. predicate form 'gogo rah zamel' / 'غوغو راه زامل'
    strong = {re.sub(r"(.)\1+", r"\1", w)
              for w in INSULT_WORDS - WEAK_INSULT_WORDS}
    for i, w in enumerate(flat):
        if w in ("gogo", "agogo", "غوغو", "اغوغو"):
            before = flat[max(0, i - 1):i]
            after = flat[i + 1:i + 2]
            if (i + 2 < len(flat)
                    and flat[i + 1] in ("rah", "ra", "howa", "huwa",
                                        "hiya", "راه", "هو", "هي")):
                after = after + flat[i + 2:i + 3]
            if any(n in strong for n in before + after):
                return False
    if re.search(r"\bkhaso\w*\s+li\b", s) or "خاصو لي" in s:
        return True
    return any(w in ("had", "hadak", "hadik", "dak", "dik", "sahbi",
                     "sahbek", "howa", "hiya", "khaso", "khasou",
                     "khasha", "هاد", "هاداك", "هاديك", "داك", "ديك",
                     "صاحبي", "صاحبك", "هو", "هي", "خاصو", "خاصها")
               for w in flat)


# --- Bab GOGO kaytlab smah (adam 2026-12-24) ---
_APPEAL_RE = re.compile(
    r"(gogo\s+ghlat\w*|ghlatti\s+(a\s+)?gogo|warn\s+(ghalat|ghlat|ma\s+tastahal\w*)|"
    r"ma\s+sabit\w*|ma\s+sabt\w*|ana\s+ma\s+galt\s+wal\w*|ma\s+galt\s+wal\w*|"
    r"ma\s+9olt\s+wal\w*|warn\s+dyali\s+ghalat|"
    r"غوغو\s+غلطتي|غلطتي\s+يا\s+غوغو|ما\s+سبيتش|ما\s+قلت\s+والو|الوارن\s+غلط)")
_APPEAL_COOLDOWN = 3600


def _is_warn_appeal(content):
    s = re.sub(r"(.)\1{2,}", r"\1\1", (content or "").casefold())
    return bool(_APPEAL_RE.search(s))


class _RecheckMessage:
    """Recorded insult dressed as a message for _classify_insult."""
    def __init__(self, message, content):
        self.guild = message.guild
        self.author = message.author
        self.channel = message.channel
        self.content = content
        self.mentions = []
        self.reference = None


async def _recheck_last_insult(bot, message, last):
    """Target of the recorded insult, rejudged. Deterministic guards
    first so a real direct insult is never cleared by an AI outage,
    and third person banter or reporting is never kept as a warn."""
    if _is_third_person_banter(last) or _is_reporting_insult(last):
        return "member"
    s = (last or "").casefold()
    words = re.findall(r"[\w\u0600-\u06ff']+", s)
    flat = [re.sub(r"(.)\1+", r"\1", w) for w in words]
    strong = {re.sub(r"(.)\1+", r"\1", w)
              for w in INSULT_WORDS - WEAK_INSULT_WORDS}
    if _looks_like_strong_insult(last):
        if any(w in ("owner", "المالك") for w in flat):
            return "owner"
        if any(w in SERVER_WORDS or w == "hermanos" for w in flat):
            return "server"
        if any(w in ("nta", "nti", "نتا", "نتي") for w in flat):
            return "bot"
        for i, w in enumerate(flat):
            if w in ("gogo", "agogo", "غوغو", "اغوغو"):
                near = flat[max(0, i - 2):i] + flat[i + 1:i + 3]
                if any(n in strong or n in ("rah", "راه") for n in near):
                    return "bot"
    return await _classify_insult(bot, _RecheckMessage(message, last))


async def warn_appeal_check(bot, message, guild, member):
    """Member says GOGO ghlatti: recheck his last recorded insult.
    Not a real insult to bot owner server staff: GOGO apologises in
    public, removes one warn and pays 200 coins. Real: roast, warn
    stays. Once per warn plus a cooldown, so it cannot be farmed."""
    import random as _rnd
    cfg = bot.config.setdefault(str(guild.id), {}).setdefault("ownertools", {})
    now = time.time()
    row = bot.db.conn.execute(
        "SELECT id, reason FROM warns WHERE guild=? AND user=? "
        "ORDER BY id DESC LIMIT 1",
        (guild.id, member.id)).fetchone()
    insults = cfg.get("insults", {}).get(str(member.id), [])
    if not row:
        # No warn to recheck: normal chat ("ana ma galt walou") must
        # not trigger an appeal reply or burn the cooldown.
        return False
    warn_id = int(row[0])
    # The recorded insult must belong to THIS warn. Owner direct warns,
    # SmartMod and text warns record no insult, so rechecking the last
    # recorded one would judge a stale insult from an older cycle.
    entry = next((e for e in reversed(insults)
                  if isinstance(e, dict) and e.get("w") == warn_id), None)
    legacy = insults[-1] if insults and isinstance(insults[-1], str) else None
    if entry is None and not (legacy is not None
                              and str(row[1] or "").startswith("insulting")):
        if str(row[1] or "").startswith("insulting"):
            return False      # insult record lost: nothing honest to say
        # A deliberate warn (Owner direct order, SmartMod, text warn)
        # is not Bab smah material, but silence reads as GOGO ignoring
        # him. Say so once an hour, never remove it, never pay coins.
        last_try = float(cfg.get("appeal_last", {}).get(str(member.id), 0) or 0)
        if now - last_try < _APPEAL_COOLDOWN:
            return True
        cfg.setdefault("appeal_last", {})[str(member.id)] = now
        try:
            bot.persist()
        except Exception:
            pass
        await message.channel.send(
            f"🤖 {member.mention} had lwarn machi men saban, t3ta lik "
            "b amr w ma kaynch fih appeal 3andi. Ila bghiti ythayad, "
            "hder m3a Owner a sahbi.")
        return True
    last_try = float(cfg.get("appeal_last", {}).get(str(member.id), 0) or 0)
    if now - last_try < _APPEAL_COOLDOWN:
        await message.channel.send(
            f"🤖 {member.mention} sbar chwiya a sahbi, yallah chft "
            "lwarn dyalek daba. 3awd golha liya men ba3d sa3a.")
        return True
    done = cfg.setdefault("appeal_done", {}).setdefault(str(member.id), [])
    if warn_id in done:
        await message.channel.send(_rnd.choice([
            f"🤖 {member.mention} had lwarn raja3to lik deja w l9ito sahih. "
            "Ma ghadi ytbadal ghir hit 3awdti goltiha a zamel.",
            f"🤖 {member.mention} sf a sahbi, had lwarn tfassal fih. "
            "B9a ghir tjam3 kark w tskt.",
        ]))
        return True
    cfg.setdefault("appeal_last", {})[str(member.id)] = now
    bot.persist()
    last = str(entry.get("t") or "") if entry is not None else legacy
    target = await _recheck_last_insult(bot, message, last)
    if target == "unknown":
        # AI down: neither clear nor consume the appeal, try later.
        cfg.get("appeal_last", {}).pop(str(member.id), None)
        bot.persist()
        await message.channel.send(
            f"🤖 {member.mention} rasi 3ya daba w ma 9dartch nraja3 "
            "lwarn dyalek mzyan. 3awd golha liya men ba3d chwiya.")
        return True
    done.append(warn_id)
    del done[:-10]
    if target in ("bot", "owner", "server", "staff"):
        bot.persist()
        await message.channel.send(_rnd.choice([
            f"🤖 {member.mention} la a zamel, raja3t message dyalek w "
            "sabiti b sah. Lwarn ghadi yb9a, w ma tlabch smah 3la haja "
            "dartiha b yaddek.",
            f"🤖 {member.mention} ghlatti nta machi ana. Sabiti w lwarn "
            "sahih, jma3 kark w ma t3awdhach.",
            f"🤖 {member.mention} chft ach golti w ba9i saban sahih. "
            "Lwarn ma ghadi ythayadch a l9awad.",
        ]))
        return True
    # GOGO was wrong: remove exactly this warn, pay compensation.
    bot.db.conn.execute("DELETE FROM warns WHERE id=?", (warn_id,))
    bot.db.conn.commit()
    if entry is not None:
        insults.remove(entry)
    else:
        insults.pop()
    doors.cool_anger(bot, guild)
    count = _warn_count(bot, guild, member.id)
    if count == 2:
        cfg.setdefault("warn2_since", {})[str(member.id)] = now
    elif count < 2:
        cfg.get("warn2_since", {}).pop(str(member.id), None)
    bot.persist()
    try:
        await _set_warn_role(guild, member, count)()
    except Exception:
        pass
    coins = 0
    try:
        import extras
        balance, _, _ = extras._row(bot.db.conn, guild.id, member.id)
        extras._save(bot.db.conn, guild.id, member.id, balance=balance + 200)
        coins = 200
    except Exception as e:
        bot.log(f"[warn] appeal coins failed for {member}: {e}")
    pay = f" w khod **{coins}** 🪙 ta3wid men 3andi" if coins else ""
    await message.channel.send(_rnd.choice([
        f"🤖 {member.mention} smahli a sahbi, ana li ghlatt. Raja3t "
        f"message dyalek w ma sabiti hta wahd, hayadt lik lwarn{pay}.",
        f"🤖 {member.mention} ha9ek 3liya, lwarn kan ghalat w ana "
        f"kan3taref bih 9oddam server kamel. Thayaad lwarn{pay}.",
        f"🤖 {member.mention} ghlatt f ha9ek w ma ghadi nkhabbiha. "
        f"Smahli, lwarn thayaad{pay}.",
    ]))
    try:
        await bot.event_log(guild, "mod", "🤖 GOGO tlab smah",
                            f"{member.mention} warn ghalat thayaad, "
                            f"ba9i {count}/3", 0x2ECC71)
    except Exception:
        pass
    return True


async def anti_insult(bot, message):
    """GOGO guards the server (adam 2026-12-14): AI-classified insults
    against the server/owner/bot/staff earn a warn; member-vs-member is
    allowed. 3 warns: all roles stripped, only Member stays, warns reset
    to zero. 3 warns again while holding only Member: ban. If the owner
    gave roles back meanwhile, the cycle strips them instead of banning."""
    if not message.guild or message.author.bot:
        return False
    guild = message.guild
    member = guild.get_member(message.author.id) or message.author
    if _is_owner_founder(guild, member):
        return False
    acfg = {}
    try:
        acfg = bot.gcfg(guild).get("assistant") or {}
    except Exception:
        pass
    in_ask = (message.channel.id == acfg.get("channel_id")
              or "ask-gogo" in getattr(message.channel, "name", ""))
    if in_ask and _is_warn_appeal(message.content or ""):
        lock = _warn_locks.setdefault((guild.id, member.id), asyncio.Lock())
        async with lock:
            return await warn_appeal_check(bot, message, guild, member)
    if in_ask:
        # adam 2026-12-17: general way, not word by word - in ask-gogo
        # every REAL message goes to the AI classifier, which understands
        # Darija kamla b saban dyaha, ay phrase, ay ktaba. Trivial
        # greetings/emoji/links/commands skip it (fast path, approved
        # 2026-12-17) so the reply is not delayed by two AI calls.
        if _is_trivial_ask(message.content or ""):
            return False
        if _is_reporting_insult(message.content or ""):
            return False
    elif not _might_be_server_insult(message):
        return False
    # Banter about a third person never warns and never waits on the
    # classifier (adam 2026-12-22) - unless it mentions GOGO/owner/
    # staff, who stay protected.
    if _is_third_person_banter(message.content or "") and not any(
            m is not None and (m.id in (guild.owner_id, guild.me.id)
                               or _is_owner_founder(
                                   guild, guild.get_member(m.id) or m))
            for m in (message.mentions or [])):
        return False
    # Deterministic: famous saban aimed at GOGO in his channel = bot
    # target, no AI vote (adam 2026-12-16: "w dak zaml gogo" got no
    # warn). Weak/ambiguous words (kelb, hmar, khra...) go to the AI
    # classifier instead, so ordinary talk never earns a forced warn.
    forced = None
    if in_ask and _looks_like_strong_insult(message.content or ""):
        # Member-vs-member / reporting / quoting: classifier decides,
        # never force-warn the speaker (adam: member banter allowed).
        _ref = getattr(getattr(message, "reference", None), "resolved", None)
        _targets = list(message.mentions or [])
        if _ref is not None and getattr(_ref, "author", None) is not None:
            _targets.append(_ref.author)
        _member_target = any(
            m is not None and not getattr(m, "bot", False)
            and m.id not in (guild.owner_id, guild.me.id)
            and not _is_owner_founder(guild, guild.get_member(m.id) or m)
            for m in _targets)
        _reporting = bool(re.search(
            r"(taysab\w*|kaysab\w*|gal\s+lik|galk|rah\s+gal)",
            (message.content or "").casefold()))
        if (not _member_target and not _reporting
                and not _is_third_person_banter(message.content or "")):
            forced = "bot"
    lock = _warn_locks.setdefault((guild.id, member.id), asyncio.Lock())
    async with lock:
        return await _anti_insult_locked(bot, message, guild, member, forced)


async def give_warn(bot, guild, member, channel, reason="by the server owner via GOGO"):
    """One warn through the FULL cycle (adam 2026-12-24: owner says
    'warn @x' = warn nichan, no plan). Same punishment as insult warns:
    Warn 1/2 role, Warn 3 strips to Member + 'smahli ababa gogo',
    3 more while Member-only = ban. Returns (count, outcome) where
    outcome is 'warn' | 'warn_norole' | 'strip' | 'strip_nomember' |
    'ban' | 'failed' | 'protected' | 'not_member'. Protected and
    not-in-server targets are refused BEFORE anything is recorded,
    whoever the caller is (direct warn, AI plan, future callers)."""
    lock = _warn_locks.setdefault((guild.id, member.id), asyncio.Lock())
    async with lock:
        if getattr(member, "roles", None) is None or guild.me is None:
            # A User who left the server (stale mention/reply) has no
            # roles to strip and cannot be banned: recording the warn
            # anyway used to crash at Warn 3 and silently grow past it.
            return _warn_count(bot, guild, member.id), "not_member"
        gogo_owners = set()
        try:
            extra = ((bot.config.get(str(guild.id)) or {})
                     .get("ownertools") or {}).get("gogo_owners") or []
            gogo_owners = {int(x) for x in extra if str(x).isdigit()}
        except Exception:
            pass
        if (getattr(member, "bot", False) or member.id == guild.owner_id
                or member.id in gogo_owners
                or _is_owner_founder(guild, member)):
            return _warn_count(bot, guild, member.id), "protected"
        stripped_before, _reset_at = _cycle_state(bot, guild, member.id)
        bot.db.add_warn(guild.id, member.id, reason)
        try:
            doors.bump_anger(bot, guild)
        except Exception:
            pass
        count = _warn_count(bot, guild, member.id)
        try:
            cfg = bot.config.setdefault(str(guild.id), {}).setdefault("ownertools", {})
            if count == 2:
                cfg.setdefault("warn2_since", {})[str(member.id)] = time.time()
            elif count >= 3:
                cfg.get("warn2_since", {}).pop(str(member.id), None)
            bot.persist()
        except Exception as e:
            bot.log(f"[warn] warn2 clock persist failed for {member}: {e}")
        if count < 3:
            role_ok = False
            try:
                role_ok = await _set_warn_role(guild, member, count)()
            except Exception:
                role_ok = False
            try:
                await bot.event_log(guild, "mod", f"⚠️ Warning {count}/3",
                                    f"{member.mention} — {reason}", 0xE67E22)
            except Exception:
                pass
            return count, "warn" if role_ok else "warn_norole"
        member_role = _member_role(guild)
        top = guild.me.top_role
        removable = [r for r in member.roles
                     if not r.is_default() and not r.managed
                     and r.name not in WARN_ROLE_NAMES
                     and r != member_role and r < top]
        counting = [r for r in removable if not _is_auto_role(r)]
        # Real roles at/above GOGO cannot be stripped, and a member
        # holding one cannot be banned either. Stripping only the low
        # roles and claiming 'b9at ghir Member' (then banning next
        # cycle) was a lie: fail honestly, warns stay at 3 so the next
        # warn retries once adam moves the GOGO role up.
        unremovable = [r for r in member.roles
                       if not r.is_default() and not r.managed
                       and r.name not in WARN_ROLE_NAMES
                       and r != member_role and r >= top
                       and not _is_auto_role(r)]
        member_blocked = (member_role is not None
                          and member_role not in member.roles
                          and member_role >= top)
        # A held warn role above GOGO would fail its removal halfway
        # through the strip, after the real roles already went.
        unremovable += [r for r in member.roles
                        if r.name in WARN_ROLE_NAMES and r >= top]
        if unremovable or member_blocked:
            try:
                await _set_warn_role(guild, member, 3)()
            except Exception:
                pass
            names = ", ".join(r.name for r in unremovable) or "Member"
            bot.log(f"[warn] strip/ban blocked for {member}: role(s) "
                    f"at/above GOGO: {names}")
            try:
                await bot.event_log(
                    guild, "mod", "⚠️ Warning 3/3 (strip blocked)",
                    f"{member.mention} — roles above GOGO: {names}",
                    0xE67E22)
            except Exception:
                pass
            return count, "failed"
        try:
            if not counting and stripped_before:
                await member.ban(reason="3 warns again with only Member role",
                                 delete_message_seconds=0)
                clear_apology_record(bot, guild, member.id)
                _reset_cycle_after(bot, guild, member, 0)
                await _announce_warn(bot, guild, member, channel, "ban",
                                     reason)
                return 3, "ban"
            try:
                cfg = bot.config.setdefault(str(guild.id), {}).setdefault("ownertools", {})
                # Always overwrite: a stale record from an older strip
                # must not hand back roles this strip never took.
                cfg.setdefault("apology", {})[str(member.id)] = \
                    [r.id for r in removable]
                bot.persist()
            except Exception as e:
                bot.log(f"[warn] apology record persist failed for "
                        f"{member}: {e} (roles may not come back)")
            if removable:
                await member.remove_roles(*removable,
                                          reason="Warn 3/3: roles stripped")
            if member_role and member_role not in member.roles:
                await member.add_roles(member_role, reason="Warn 3/3")
            warn_roles = [r for r in member.roles
                          if r.name in WARN_ROLE_NAMES]
            if warn_roles:
                _mark_own_warn(guild.id, member.id,
                               [r.id for r in warn_roles])
                await member.remove_roles(*warn_roles,
                                          reason="warn cycle reset")
            _reset_cycle_after(bot, guild, member, 1)
            await _announce_warn(bot, guild, member, channel, "strip",
                                 reason)
            return 3, "strip" if member_role else "strip_nomember"
        except discord.HTTPException as e:
            bot.log(f"[warn] strip/ban failed for {member}: {e} "
                    "(is the GOGO role above his roles?)")
            return count, "failed"


def _reset_cycle_after(bot, guild, member, stripped):
    """DB half of a strip/ban. The Discord half already happened, so a
    DB failure here must not flip the reported outcome; it is logged
    and the next warn retries the punishment instead."""
    try:
        _reset_warns(bot, guild, member.id)
    except Exception as e:
        bot.log(f"[warn] warn reset failed for {member}: {e}")
    _warn_cycle_reset[(guild.id, member.id)] = time.time()
    try:
        _set_cycle(bot, guild, member.id, stripped)
    except Exception as e:
        bot.log(f"[warn] cycle state save failed for {member}: {e}")


async def _announce_warn(bot, guild, member, channel, kind, reason):
    """Strip/ban announcement + Wirata + log. A channel the bot cannot
    write in must not turn a done strip/ban into a reported failure."""
    if channel is not None:
        text = (f"🔨 {member.mention} tbana. Khda 3 warnat, thhaydo lih "
                "roles, w 3awd khda 3 warnat akhrin."
                if kind == "ban" else
                f"⚠️ {member.mention} wsalti **3 warnat**, hayadt lik ga3 "
                "roles w b9at lik ghir **Member**. Warnat rj3o zero, walakin "
                "ila khditi 3 warnat akhrin ghadi **t-tbana** 🔨\n"
                "Ila bghiti n-raj3 lik rolat, goul b sah kima maktouba: "
                "**smahli ababa gogo**")
        try:
            await channel.send(text)
        except Exception as e:
            bot.log(f"[warn] {kind} announcement failed for {member}: {e}")
        try:
            await doors.wirata(bot, guild, member, channel, kind)
        except Exception as e:
            bot.log(f"[warn] wirata failed for {member}: {e}")
    try:
        title = "🔨 Ban (warn cycle)" if kind == "ban" \
            else "⚠️ Warning 3/3 (strip)"
        color = 0xE74C3C if kind == "ban" else 0xE67E22
        await bot.event_log(guild, "mod", title,
                            f"{member.mention} — {reason}", color)
    except Exception:
        pass

async def _anti_insult_locked(bot, message, guild, member, forced=None):
    target = forced or await _classify_insult(bot, message)
    if target in ("none", "member", "unknown"):
        return False                    # banter allowed; AI down = no warn
    # adam 2026-12-16: do NOT delete the insult message, even when it
    # insults Owner or server - warn/roast only, message stays.
    # Messages sent before the last strip (same burst) must not count
    # toward the next cycle: 6 rapid insults would otherwise ban the
    # member before he ever saw the first punishment.
    stripped_before, reset_at = _cycle_state(bot, guild, member.id)
    reset_at = max(reset_at,
                   _warn_cycle_reset.get((guild.id, member.id), 0))
    created = getattr(message, "created_at", None)
    if created is not None and created.timestamp() <= reset_at:
        return True
    bot.db.add_warn(guild.id, member.id, f"insulting the {target}")
    doors.bump_anger(bot, guild)
    try:
        cfg = bot.config.setdefault(str(guild.id), {}).setdefault("ownertools", {})
        rec = cfg.setdefault("insults", {}).setdefault(str(member.id), [])
        # 8: fake apology - insult within 1h after apologising = double
        fake = cfg.get("last_apology", {}).get(str(member.id), 0)
        if fake and time.time() - fake < 3600:
            bot.db.add_warn(guild.id, member.id, "fake apology double warn")
            await message.channel.send(
                f"🤖 {member.mention} kdabti 3liya a zamel, smaha dyalek "
                "ma b9atch kat-swa. Warn double!")
        # Tag the insult with its warn id (the double warn when fake)
        # so Bab smah rechecks the insult of that exact warn only.
        _row = bot.db.conn.execute(
            "SELECT id FROM warns WHERE guild=? AND user=? "
            "ORDER BY id DESC LIMIT 1", (guild.id, member.id)).fetchone()
        rec.append({"t": (message.content or "")[:80],
                    "w": int(_row[0]) if _row else None})
        del rec[:-3]
        bot.persist()
    except Exception:
        pass
    count = _warn_count(bot, guild, member.id)
    try:
        cfg = bot.config.setdefault(str(guild.id), {}).setdefault("ownertools", {})
        if count == 2:
            # Idea 7 clock starts when he reaches Warn 2, not at restart.
            cfg.setdefault("warn2_since", {})[str(member.id)] = time.time()
        elif count >= 3:
            cfg.get("warn2_since", {}).pop(str(member.id), None)
        bot.persist()
    except Exception:
        pass
    member_role = _member_role(guild)
    if count >= 3:
        others = [r for r in member.roles
                  if not r.is_default() and not r.managed
                  and r.name not in WARN_ROLE_NAMES
                  and r != member_role and r < guild.me.top_role]
        # Only real roles count for strip-vs-ban; XP/Ghost roles come back
        # by themselves (restart sweep, level-up), so counting them would
        # make the ban stage unreachable.
        counting = [r for r in others if not _is_auto_role(r)]
        # Same rule as give_warn: a real role at/above GOGO cannot be
        # stripped and its holder cannot be banned. Stripping only the
        # low roles and claiming 'b9at ghir Member' was a lie, and the
        # ban stage then failed on every insult forever. Fail honestly:
        # warns stay at 3, next insult retries once adam moves GOGO up.
        top = guild.me.top_role
        unremovable = [r for r in member.roles
                       if not r.is_default() and not r.managed
                       and r.name not in WARN_ROLE_NAMES
                       and r != member_role and r >= top
                       and not _is_auto_role(r)]
        unremovable += [r for r in member.roles
                        if r.name in WARN_ROLE_NAMES and r >= top]
        member_blocked = (member_role is not None
                          and member_role not in member.roles
                          and member_role >= top)
        if unremovable or member_blocked:
            try:
                await _set_warn_role(guild, member, 3)()
            except Exception:
                pass
            names = ", ".join(r.name for r in unremovable) or "Member"
            bot.log(f"[warn] insult strip/ban blocked for {member}: "
                    f"role(s) at/above GOGO: {names}")
            try:
                await message.channel.send(
                    f"⚠️ {member.mention} wsalti **3 warnat**, walakin "
                    f"roles dyalek **{names}** fou9 role dyal GOGO, ma "
                    "9dartch nhayadhom wla nbanik. Adam khaso yhat role "
                    "dyal GOGO fou9hom.")
            except discord.HTTPException as e:
                bot.log(f"[warn] blocked-strip message failed: {e}")
            try:
                await bot.event_log(
                    guild, "mod", "⚠️ Warning 3/3 (strip blocked)",
                    f"{member.mention} — roles above GOGO: {names}",
                    0xE67E22)
            except Exception:
                pass
            return True
        try:
            warn_roles = [r for r in member.roles if r.name in WARN_ROLE_NAMES]
            _mark_own_warn(guild.id, member.id, [r.id for r in warn_roles])
            if warn_roles:
                await member.remove_roles(*warn_roles, reason="warn cycle reset")
            if not counting and stripped_before:
                # already stripped once and still only Member: ban.
                # (stripped_before is required: a new member with no roles
                # yet must get the strip stage first, not an instant ban
                # on his first 3 warns.)
                await member.ban(reason="3 warns again with only Member role: "
                                        "insulting server/owner/bot",
                                 delete_message_seconds=0)
                text = (f"🔨 {member.mention} tbana. Khda 3 warnat, thhaydo lih "
                        "roles, w 3awd sab w khda 3 warnat akhrin.")
                clear_apology_record(bot, guild, member.id)
                _reset_warns(bot, guild, member.id)
                _warn_cycle_reset[(guild.id, member.id)] = time.time()
                _set_cycle(bot, guild, member.id, 0)
                await message.channel.send(text)
                await doors.wirata(bot, guild, member, message.channel, "ban")
                await bot.event_log(guild, "mod", "🔨 Ban (warn cycle)",
                                    f"{member.mention} — insulting the {target}",
                                    0xE74C3C)
                return True
            try:
                cfg = bot.config.setdefault(str(guild.id), {}).setdefault("ownertools", {})
                # Always overwrite (even empty): a stale record from an
                # older strip must not hand back roles this strip
                # never took.
                cfg.setdefault("apology", {})[str(member.id)] = [r.id for r in others]
                bot.persist()
            except Exception as e:
                bot.log(f"[warn] apology record persist failed for "
                        f"{member}: {e} (roles may not come back)")
            if others:
                await member.remove_roles(*others, reason="Warn 3/3: roles stripped")
            if member_role and member_role not in member.roles:
                await member.add_roles(member_role, reason="Warn 3/3")
            _reset_warns(bot, guild, member.id)
            _warn_cycle_reset[(guild.id, member.id)] = time.time()
            _set_cycle(bot, guild, member.id, 1)
            await doors.wirata(bot, guild, member, message.channel, "strip")
        except discord.HTTPException as e:
            # Warns stay at 3 so the next insult retries the punishment
            # instead of the cycle silently resetting for free.
            bot.log(f"[warn] strip/ban failed for {member}: {e} "
                    "(is the GOGO role above his roles?)")
            return True
        text = (f"⚠️ {member.mention} smhli walakin wsalti **3 warnat**, "
                "hayadt lik ga3 roles w b9at lik ghir **Member** bach "
                "t-t3allem ma tsabch. Warnat rj3o zero, walakin ila 3awdti "
                "sabiti w khditi 3 warnat akhrin ghadi **t-tbana** 🔨\n"
                "Ila bghiti n-raj3 lik rolat w n-hsab lik ma b9awch lik "
                "warnat, goul b sah kima maktouba: **smahli ababa gogo**")
    else:
        try:
            await _set_warn_role(guild, member, count)()
        except Exception:
            pass
        if target == "owner":
            import random as _rnd
            # adam 2026-12-17: li sab Owner dyali, GOGO yrad 3lih b roast
            roast = _rnd.choice([
                "hada li sab Owner dyali? nhwi zaml boh, jma3 kark a zamel",
                "ma tsabch Owner dyali wala nkiwh daba a weld l9",
                "nsrfa9 mok a zamel, Owner dyali ma kay-tsabch",
                "zaml boh li sab Owner dyali, skt a l9awad",
                "jma3 kark, ma tsabch Owner wala ghadi t-tbana",
            ])
            text = (f"👑 {member.mention} {roast}. "
                    f"Hadi **Warn {count}/3**.")
        elif target == "bot":
            import random as _rnd
            # adam 2026-12-16: GOGO insults back in his style, then warn;
            # stronger at warn 2, warn 3 strips roles (warn cycle).
            if count >= 2:
                roast = _rnd.choice([
                    "t3awd tsab nhwi zaml bok, hadi warn joj a weld l9",
                    "skt a l9awad, warn joj w ba9i wahda w ghadi ythaydo lik rolat",
                    "nhwi mol awld l9 a zamel, kammel w ghadi tb9a ghir b Member",
                    "a lmlawi, warn joj, mara akhra w rolat ghadi ymchiw",
                ])
            else:
                roast = _rnd.choice([
                    "nhwi mol awld l9 a zamel, skt a l9awad",
                    "sir t7wa a weld l9, ana GOGO machi sahbek",
                    "nhwi mok a zamel, jma3 kark w skt",
                    "a l9awad, tsabni w takhod warn, hakda l9a3ida",
                    "skt a mkalkh, nhwi zaml bok ila 3awdtiha",
                ])
            text = (f"🤖 {member.mention} {roast}. "
                    f"Hadi **Warn {count}/3**.")
        else:
            text = (f"⚠️ {member.mention} ma tsabch server. "
                    f"Hadi **Warn {count}/3**"
                    + (" — ba9i warn wahda w ghadi y-thaydo lik roles."
                       if count == 2 else "."))
    try:
        await message.channel.send(text)
    except discord.HTTPException:
        pass
    try:
        await bot.event_log(guild, "mod", f"⚠️ Warning {min(count, 3)}/3",
                            f"{member.mention} — insulting the {target}",
                            0xE67E22)
    except Exception:
        pass
    return True


async def warn_guard(bot, before, after):
    """Warn roles are protected (adam): only Owner/Founder may remove
    them. Anyone else removing one gets it restored. Owner/Founder
    removing one resets the member's warns to zero."""
    guild = after.guild
    removed = [r for r in before.roles
               if r not in after.roles and r.name in WARN_ROLE_NAMES]
    if not removed:
        return
    now = time.time()
    mine = [r for r in removed
            if _own_warn_changes.pop((guild.id, after.id, r.id), 0) > now]
    if len(mine) == len(removed):
        return                          # the bot itself (escalation/reset)
    me = getattr(guild, "me", None)
    if me is not None and not me.guild_permissions.view_audit_log:
        # Without View Audit Log we cannot tell the owner from a griefer;
        # restoring blindly would block adam himself. Pause + warn once,
        # same as the XP role guards in bot.py.
        global _warn_audit_warned
        if not _warn_audit_warned:
            _warn_audit_warned = True
            bot.log("[warn] CANNOT read the audit log in "
                    f"{guild.name}: give GOGO the View Audit Log permission. "
                    "Warn role guard is paused until then.")
        return
    # Only a FRESH audit entry counts: the newest entry for this member
    # can be an older role change (e.g. the bot granting Warn 2), and
    # trusting it would let a staff removal slip through or block the
    # owner. Retry a few times while the audit log catches up.
    executor = None
    for _attempt in range(3):
        await asyncio.sleep(2)
        try:
            async for entry in guild.audit_logs(
                    limit=20, action=discord.AuditLogAction.member_role_update):
                if (entry.target and entry.target.id == after.id
                        and (discord.utils.utcnow() - entry.created_at)
                        .total_seconds() < 20):
                    executor = entry.user
                    break
        except discord.HTTPException:
            pass
        if executor is not None:
            break
    if executor is not None and executor.id == guild.me.id:
        return                          # the bot itself (cycle reset)
    exec_member = guild.get_member(executor.id) if executor else None
    if _is_owner_founder(guild, exec_member):
        _reset_warns(bot, guild, after.id)
        _set_cycle(bot, guild, after.id, 0, reset_ts=0)
        bot.log(f"[warn] {executor} removed warn from {after}: reset to zero")
        return
    # not allowed: restore the warn role
    try:
        await after.add_roles(*removed, reason="warn role protected: "
                                               "only Owner/Founder may remove")
        bot.log(f"[warn] warn removal by {executor} blocked, restored on {after}")
        await bot.event_log(
            guild, "mod", "🛡️ Warn removal blocked",
            f"{after.mention} — warn role restored "
            f"(removed by {executor.mention if executor else 'unknown'})",
            0xE67E22)
    except discord.HTTPException:
        pass


def _is_prefix_command(content):
    return content.startswith("!") and len(content) > 1


async def guard_command(bot, message):
    """Guard legacy !commands."""
    if not message.guild or not _is_prefix_command(message.content):
        return False

    raw = message.content[1:].strip()
    name = raw.split()[0].lower() if raw else ""

    allowed = {
        "help", "balance", "daily", "shop", "buy", "richest",
        "lfg", "lockdown", "unlock",
    }

    if name in allowed or message.author.guild_permissions.manage_messages:
        return False

    try:
        await message.delete()
    except discord.HTTPException:
        pass

    try:
        await message.channel.send(
            f"⚠️ {message.author.mention} ma 3andekch lha9 tsta3mel had command hna a sahbi. "
            "sta3mel ghir commands lli msmo7in lik 👀",
            delete_after=6,
        )
    except discord.HTTPException:
        pass

    return True


class _RoleSelect(discord.ui.Select):
    def __init__(self, roles, page=0, per_page=25):
        self.roles_all = roles
        self.page = page
        self.per_page = per_page

        start = page * per_page
        chunk = roles[start:start + per_page]

        options = []
        for role in chunk:
            emoji, label = _role_emoji_and_label(role)
            options.append(
                discord.SelectOption(
                    label=label[:100],
                    value=str(role.id),
                    description="khtar had rol",
                    emoji=emoji,
                )
            )

        super().__init__(
            placeholder="khtar rol lli bghiti",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        bot = interaction.client
        cfg = bot.gcfg(guild)
        allowed = giveable_roles(guild, cfg)

        target_id = int(self.values[0])
        target = guild.get_role(target_id)

        if target is None or target not in allowed:
            await interaction.response.send_message(
                "❌ had rol ma b9atch motaha lik a sahbi. 3awd `/get role` 👀",
                ephemeral=True,
            )
            return

        member = interaction.user

        if target in member.roles:
            await interaction.response.send_message(
                f"ℹ️ 3andek **{target.name}** men 9bel a sahbi.",
                ephemeral=True,
            )
            return

        try:
            await member.add_roles(target, reason="/get role self-service")
        except discord.HTTPException:
            await interaction.response.send_message(
                f"❌ ma 9dartch n3tik **{target.name}** a sahbi. "
                "khas rotbat lbot tkon fo9 had rol f Discord, "
                "w ykon 3ando Manage Roles 👀",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            f"✅ khditi **{target.name}** 🎉",
            ephemeral=True,
        )

        try:
            await bot.event_log(
                guild,
                "members",
                "🎭 Self-service role",
                f"{member.mention} → **{target.name}**",
                0x9B59B6,
            )
        except Exception:
            pass


class _RolePage(discord.ui.View):
    def __init__(self, roles, page=0, per_page=25):
        super().__init__(timeout=120)
        self.roles = roles
        self.page = page
        self.per_page = per_page

        self.add_item(_RoleSelect(roles, page, per_page))

        pages = max(1, (len(roles) + per_page - 1) // per_page)
        self.prev_page.disabled = page <= 0
        self.next_page.disabled = page >= pages - 1
        self.page_label.label = f"Page {page + 1}/{pages}"

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page <= 0:
            await interaction.response.defer()
            return

        self.page -= 1
        await interaction.response.edit_message(
            view=_RolePage(self.roles, self.page, self.per_page)
        )

    @discord.ui.button(
        label="Page 1/1",
        style=discord.ButtonStyle.secondary,
        disabled=True,
    )
    async def page_label(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        pages = max(1, (len(self.roles) + self.per_page - 1) // self.per_page)

        if self.page >= pages - 1:
            await interaction.response.defer()
            return

        self.page += 1
        await interaction.response.edit_message(
            view=_RolePage(self.roles, self.page, self.per_page)
        )


class _RolePanelView(discord.ui.View):
    """Public role panel using the existing animated RoleButton callback."""

    def __init__(self, roles):
        super().__init__(timeout=None)

        from modules import RoleButton

        for role in roles[:25]:
            _, label = _role_emoji_and_label(role)
            emoji = _panel_emoji(role)

            button = RoleButton(role.id, label)

            if emoji is not None:
                button.emoji = emoji

            self.add_item(button)


# adam 2026-12-25: Warn 2 reminder must vary, never the same line every
# day. Angry emoji in every line, rotated per member (warn2_last_line).
WARN2_REMINDER_LINES = [
    "😡 {mention} mazal ma gulti smahli ababa gogo a 9awad? Warn 2 3andek, wahda akhra w rolat ghadi ymchiw 👊",
    "🤬 {mention} a zamel, smahli ababa gogo mazal ma sma3tha mennek. Warn 2, ghalta wahda w ghadi tb9a ghir b Member 💢",
    "👊 {mention} finak a sahbi, harbti? goul smahli ababa gogo w salina, wala warn akhor w rolat ghadi ytayro 😡",
    "😤 {mention} rasi wja3ni mennek, Warn 2 w mazal ma tlabti smah. goul smahli ababa gogo daba 🤬",
    "💢 {mention} wach katsanna nb9a nsaynek? smahli ababa gogo, ghir jouj kalimat a 9awad, goulhom w hna salina 😡",
    "😡 {mention} ana ma nsitakch a zamel. Warn 2 3andek w smahli ababa gogo mazal ma gultiha, wahda akhra w ghadi tchouf 👊",
    "🤬 {mention} tfakkar chno darti w goul smahli ababa gogo, 9bel ma warn talet yhayad lik ga3 rolat 😤",
    "👊 {mention} a sahbi rja3 l 3a9lek, smahli ababa gogo w ghadi nsamah lik. b9iti hakda, rolat ghadi ymchiw 💢",
    "😤 {mention} mazal katmattal ma wa9a3 walou? Warn 2 msajjal 3andek, goul smahli ababa gogo w baraka 😡",
    "💢 {mention} lwa9t kaydoz a 9awad w nta sakat. smahli ababa gogo daba, wala ghadi nkammal m3ak b warn akhor 🤬",
    "😡 {mention} wach bghiti tb9a b Member bohdha? goul smahli ababa gogo w rja3 bhal nass 👊",
    "🤬 {mention} ana GOGO ma kansach. Warn 2, w smahli ababa gogo hiya tri9ek l wahida bach tsalak 😤",
    "👊 {mention} yallah a zamel, kalma wahda mennek w nsaw hadchi kamal: smahli ababa gogo 💢",
    "😤 {mention} 9arrabti men lhad a sahbi, warn wahd akhor w rolat kamlin ghadi ymchiw. goul smahli ababa gogo 😡",
]


def _warn2_reminder_line(cfg, uid, mention):
    """Pick a reminder line different from the last one this member got,
    remember it in cfg so restarts do not repeat it either."""
    last = (cfg.get("warn2_last_line") or {}).get(str(uid))
    choices = [i for i in range(len(WARN2_REMINDER_LINES)) if i != last]
    idx = random.choice(choices)
    cfg.setdefault("warn2_last_line", {})[str(uid)] = idx
    return WARN2_REMINDER_LINES[idx].format(mention=mention)


async def _warn2_reminder_loop(bot):
    """Idea 7: Warn 2 member who does not apologise in 24h gets tagged
    once a day in ask-gogo, varied line each time, until he says
    smahli ababa gogo or hits Warn 3."""
    import asyncio as _a
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            for guild in bot.guilds:
                cfg = (bot.config.get(str(guild.id)) or {}).get("ownertools") or {}
                insults = cfg.get("insults") or {}
                chan = next((c for c in guild.text_channels
                             if "ask-gogo" in c.name), None)
                if chan is None:
                    continue
                # Direct owner warns record no insult: iterating only
                # the insults dict meant a Warn 2 from adam's own
                # 'warn @x' never got its reminder.
                for uid in list(insults) + [u for u in
                                            (cfg.get("warn2_since") or {})
                                            if u not in insults]:
                    member = guild.get_member(int(uid)) if str(uid).isdigit() else None
                    if member is None or _warn_count(bot, guild, member.id) != 2:
                        continue
                    since = (cfg.get("warn2_since") or {}).get(str(uid))
                    if not since:
                        # Warn 2 from before this record existed: start
                        # his 24h now instead of tagging him at restart.
                        cfg.setdefault("warn2_since", {})[str(uid)] = time.time()
                        bot.persist()
                        continue
                    if time.time() - float(since) < doors.warn2_delay(bot, guild):
                        continue
                    # adam 2026-12-21: once a day PER MEMBER, remembered
                    # across restarts - a restart must not tag him again.
                    last = (cfg.get("warn2_last_tag") or {}).get(str(uid))
                    if last and time.time() - float(last) < 86400:
                        continue
                    await chan.send(_warn2_reminder_line(cfg, uid, member.mention))
                    cfg.setdefault("warn2_last_tag", {})[str(uid)] = time.time()
                    bot.persist()
        except Exception:
            pass
        await _a.sleep(3600)  # check hourly, tag at most once a day each


_warn2_loop_started = False


def register(bot):
    # register() runs in ServerBot.__init__, before bot.run(): there is
    # no running event loop yet, so a task created here would sit on a
    # dead loop and idea 7 would never tag anyone. Start it on the
    # first on_ready instead, like gogolife does.
    original_on_ready = bot.on_ready

    async def on_ready():
        global _warn2_loop_started
        await original_on_ready()
        if not _warn2_loop_started:
            _warn2_loop_started = True
            asyncio.create_task(_warn2_reminder_loop(bot))

    bot.on_ready = on_ready
    tree = bot.tree
    group = app_commands.Group(
        name="get",
        description="Self-service roles",
    )

    @group.command(
        name="role",
        description="khod rol msmo7 lik f had server",
    )
    @app_commands.guild_only()
    async def get_role(interaction: discord.Interaction):
        guild = interaction.guild
        cfg = bot.gcfg(guild)
        allowed = giveable_roles(guild, cfg)
        limit = _max_role(guild, cfg)

        if not allowed:
            reason = ""

            if limit is None:
                reason = "ma l9itch rol l9oswa **🌟 [HR] Legend** f server."
            elif guild.me is None or guild.me.top_role.position <= 0:
                reason = "bot role ma baynach 3andi."
            else:
                reason = "taakkad anna bot role tala3 fo9 rolat lli bghiti GOGO y3tiha."

            await interaction.response.send_message(
                f"❌ ma kaynach daba hta rol 9abla l ikhtiyar a sahbi. {reason} 👀",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            f"🎭 khtar rol lli bghiti a sahbi.\n"
            f"**a9sa rol y9dar GOGO y3tiha:** "
            f"{limit.name if limit else MAX_GIVE_ROLE}",
            view=_RolePage(allowed),
            ephemeral=True,
        )

    @group.command(
        name="panel",
        description="nchar lawhat ikhtiyar rolat f had channel",
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_roles=True)
    async def get_panel(interaction: discord.Interaction):
        guild = interaction.guild
        allowed = giveable_roles(guild, bot.gcfg(guild))

        if not allowed:
            await interaction.response.send_message(
                "❌ ma l9itch rolat motaha a sahbi. taakkad men i3dadat rolat "
                "w wojod 🌟 [HR] Legend 👀",
                ephemeral=True,
            )
            return

        lines = []

        for role in allowed:
            _, label = _role_emoji_and_label(role)
            emoji = _panel_emoji(role)
            prefix = str(emoji) if emoji else "🎭"
            lines.append(f"{prefix} **{label}**")

        decoration = _panel_decoration(guild)
        panel_title = (
            f"{decoration} CHOOSE YOUR ROLES"
            if decoration
            else "🎭 CHOOSE YOUR ROLES"
        )

        embed = discord.Embed(
            title=panel_title,
            description=(
                "khtar rolat lli bghiti men azrar ltaht a sahbi.\n"
                "dghat mara akhra 3la nafs zrar bach thayad rol.\n\n"
                + "\n".join(lines)
            ),
            color=discord.Colour.from_rgb(124, 58, 237),
        )
        embed.set_footer(text="GOGO • SELF ROLE PANEL")

        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            await interaction.channel.send(
                embed=embed,
                view=_RolePanelView(allowed),
            )
            await interaction.followup.send(
                "✅ tnachrat Role Panel b najah f had channel 🔥",
                ephemeral=True,
            )
        except discord.HTTPException as error:
            await interaction.followup.send(
                f"❌ ma 9dartch nanchr Panel a sahbi: {str(error)[:300]} 👀",
                ephemeral=True,
            )

    tree.add_command(group)

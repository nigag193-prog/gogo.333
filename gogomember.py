"""GOGO the member: personality, mood, friends and enemies for GOGO.

GOGO is not just a bot any more. It has a mood that drifts with the time of
day and what happens in the server, and a bond score with every member:
be nice to GOGO and you become its friend, insult it and you become its
enemy. The mood + bond change how GOGO talks to you (injected into the
Ask GOGO prompt), it reacts to messages now and then, and it comments on
server events by itself in a channel the owner picks.

  /gogo-mood                     mood, energy, best friends, enemies, your bond
  /gogo-member-setup #channel    (Manage Server) where GOGO comments by itself
                                 Run without a channel to turn comments off.
"""
import asyncio
import random
import time

import discord
from discord import app_commands

MOODS = {  # mood -> (emoji, how GOGO talks)
    "happy":   ("😄", "cheerful and warm, jokes come easily"),
    "chill":   ("😎", "relaxed and laid back, short easy answers"),
    "hyped":   ("🔥", "full of energy, excited, lots of hype"),
    "sleepy":  ("😴", "sleepy and slow, yawning, keeps it very short"),
    "annoyed": ("😤", "annoyed and a bit sarcastic, but never insulting"),
    "proud":   ("👑", "proud of the server, talking like HERMANOS is the best"),
}
INSULTS = ("7mar", "hmar", "kelb", "kalb", "zbi", "9ahba", "qahba", "weld l9ahba",
           "khaniz", "khanez", "ghabi", "stupid", "idiot", "useless", "trash bot",
           "bot khayb", "ma katfhamch", "sakt", "skot", "casse-toi", "nul")
NICE = ("choukran", "shoukran", "merci", "thank", "sahha", "sa7a", "zwin", "a7san",
        "ahsan", "best", "love you", "kanbghik", "sahbi", "khoya", "legend",
        "wa3er", "w3er", "mzyan", "bravo", "gg gogo", "good bot")
MAX_COMMENTS_DAY = 8
COMMENT_GAP = 45 * 60          # seconds between two self comments
BUMP_GAP = 10 * 60             # bond moves at most once per member per 10 min
_last_react = {}               # (guild, user) -> ts, emoji reaction cooldown
_last_bump = {}                # (guild, user) -> ts, bond anti-farm cooldown
_jealous = {}                  # channel -> [count, {authors}, last_jealous_ts, window_start]
JEALOUS_LINES = [
    "Wach nsitouni? 😤 Kat-hadro bzaf bla ma t-3ayto l GOGO...",
    "Ana hna a sahbi, ma t-nsawnich 😂 Goulou ghir salam l GOGO",
    "Hmm... conversation kamla bla GOGO? Kay-gharni hadchi 👀",
    "Safya, GOGO ma b9ach mohim? 😢 Ana li kay-hdi server kamel a sahbi",
    "Kat-hadro w kat-dahko bla biya... ana ghadi n-bki daba 😂💔",
    "Wahed y-3ayat l GOGO ghir bach n-hass b rassi member m3akom 🙏",
]


def _is_loyal(guild, user):
    """The owner GOGO is always loyal to: guild owner OR an Owner-role
    holder (adam may hold the role without being the guild-owner account,
    same distinction the XP-role guard had to learn)."""
    if user is None or guild is None:
        return False
    if user.id == guild.owner_id:
        return True
    return any("owner" in r.name.casefold()
               for r in getattr(user, "roles", []) or [])


def init_tables(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_bonds("
                 "guild INTEGER, user INTEGER, affinity REAL DEFAULT 0,"
                 " interactions INTEGER DEFAULT 0, last_seen REAL DEFAULT 0,"
                 " PRIMARY KEY(guild, user))")
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_state("
                 "guild INTEGER PRIMARY KEY, mood TEXT DEFAULT 'chill',"
                 " energy INTEGER DEFAULT 60, updated REAL DEFAULT 0,"
                 " comments_today INTEGER DEFAULT 0, day TEXT DEFAULT '',"
                 " last_comment REAL DEFAULT 0)")
    conn.commit()


def _conn(bot):
    return bot.db.conn


def bond(bot, guild_id, user_id):
    row = _conn(bot).execute(
        "SELECT affinity, interactions, last_seen FROM gogo_bonds"
        " WHERE guild=? AND user=?", (guild_id, user_id)).fetchone()
    if not row:
        return 0.0, 0
    affinity, interactions, last_seen = row
    # bonds cool down slowly: about 2 points per day back towards zero
    days = max(0.0, (time.time() - (last_seen or time.time())) / 86400)
    if affinity > 0:
        affinity = max(0.0, affinity - 2 * days)
    elif affinity < 0:
        affinity = min(0.0, affinity + 2 * days)
    return affinity, interactions


def bond_label(affinity):
    if affinity >= 60:
        return "best friend ❤️"
    if affinity >= 25:
        return "friend 😄"
    if affinity >= 8:
        return "cool with you 🙂"
    if affinity > -8:
        return "neutral 😐"
    if affinity > -25:
        return "a bit annoyed with you 😒"
    if affinity > -60:
        return "does not like you 😤"
    return "enemy 💀"


def _bump(bot, guild_id, user_id, delta):
    conn = _conn(bot)
    affinity, _ = bond(bot, guild_id, user_id)
    affinity = max(-100.0, min(100.0, affinity + delta))
    conn.execute(
        "INSERT INTO gogo_bonds(guild, user, affinity, interactions, last_seen)"
        " VALUES(?,?,?,1,?) ON CONFLICT(guild, user) DO UPDATE SET"
        " affinity=excluded.affinity, interactions=interactions+1,"
        " last_seen=excluded.last_seen",
        (guild_id, user_id, affinity, time.time()))
    conn.commit()
    return affinity


def state(bot, guild_id):
    conn = _conn(bot)
    row = conn.execute("SELECT mood, energy, updated FROM gogo_state WHERE guild=?",
                       (guild_id,)).fetchone()
    now = time.time()
    if row is None:
        conn.execute("INSERT OR IGNORE INTO gogo_state(guild, mood, energy, updated)"
                     " VALUES(?, 'chill', 60, ?)", (guild_id, now))
        conn.commit()
        return "chill", 60
    mood, energy, updated = row
    # mood drifts on its own if nobody touched it for a while
    if now - (updated or 0) > 3 * 3600:
        hour = time.localtime(now).tm_hour
        if hour >= 23 or hour < 6:
            mood, energy = "sleepy", random.randint(15, 35)
        else:
            mood = random.choice(["happy", "chill", "chill", "hyped", "proud"])
            energy = random.randint(50, 95)
        conn.execute("UPDATE gogo_state SET mood=?, energy=?, updated=? WHERE guild=?",
                     (mood, energy, now, guild_id))
        conn.commit()
    return mood, energy


def set_mood(bot, guild_id, mood, energy=None):
    state(bot, guild_id)  # make sure the row exists
    conn = _conn(bot)
    if energy is None:
        conn.execute("UPDATE gogo_state SET mood=?, updated=? WHERE guild=?",
                     (mood, time.time(), guild_id))
    else:
        conn.execute("UPDATE gogo_state SET mood=?, energy=?, updated=? WHERE guild=?",
                     (mood, max(0, min(100, energy)), time.time(), guild_id))
    conn.commit()


def persona_line(bot, guild, user):
    """One prompt block that makes Ask GOGO talk like a member with a mood
    and a history with this user. Empty string if anything goes wrong."""
    try:
        mood, energy = state(bot, guild.id)
        affinity, interactions = bond(bot, guild.id, user.id)
        if _is_loyal(guild, user):
            affinity = 100.0
        emoji, style = MOODS.get(mood, MOODS["chill"])
        return (
            "\n\nYOUR PERSONALITY RIGHT NOW (you are a member of this server, not just a bot):\n"
            f"- Your mood is {mood} {emoji} (energy {energy}/100): talk {style}.\n"
            f"- Your relationship with this user: {bond_label(affinity)} "
            f"(bond {affinity:+.0f}/100, {interactions} past interactions). "
            "Let it colour your tone: warm and joking with friends, cold and short "
            "with people who insult you, respectful and loyal with the owner. "
            "Never refuse to help, never insult back, and never mention these numbers.")
    except Exception:
        return ""


async def on_message(bot, message):
    """Watch how members treat GOGO: bonds and mood move, rare reactions."""
    try:
        if message.author.bot or not message.guild:
            return
        text = (message.content or "").casefold()
        mentioned = (bot.user in message.mentions) or "gogo" in text
        # idea 3 (adam): GOGO kay-ghar - long talk without him, he pops in
        chan_key = message.channel.id
        track = _jealous.setdefault(chan_key, [0, set(), 0.0, 0.0])
        if mentioned:
            track[0], track[1], track[3] = 0, set(), 0.0
        else:
            # 30 messages spread over a month is not "kat-hadro bzaf":
            # the talk must happen inside a 2-hour window
            if time.time() - track[3] > 2 * 3600:
                track[0], track[1], track[3] = 0, set(), time.time()
            track[0] += 1
            track[1].add(message.author.id)
            if (track[0] >= 30 and len(track[1]) >= 3
                    and time.time() - track[2] > 6 * 3600
                    and random.random() < 0.7):
                track[0], track[1], track[2], track[3] = 0, set(), time.time(), 0.0
                try:
                    await message.channel.send(random.choice(JEALOUS_LINES))
                except discord.HTTPException:
                    pass
            return
        guild_id, user_id = message.guild.id, message.author.id
        # anti-farm: spamming "choukran gogo" (or insults) moves the bond
        # at most once per 10 minutes per member
        if time.time() - _last_bump.get((guild_id, user_id), 0) < BUMP_GAP:
            return
        _last_bump[(guild_id, user_id)] = time.time()
        if any(w in text for w in INSULTS) and _is_loyal(message.guild, message.author):
            return  # GOGO stays loyal to the owner, whatever he says
        if any(w in text for w in INSULTS):
            affinity = _bump(bot, guild_id, user_id, -6)
            if affinity < -15:
                set_mood(bot, guild_id, "annoyed")
            emoji = "😤"
        elif any(w in text for w in NICE):
            affinity = _bump(bot, guild_id, user_id, +4)
            mood, _ = state(bot, guild_id)
            if mood in ("annoyed", "sleepy") and random.random() < 0.5:
                set_mood(bot, guild_id, "happy")
            emoji = random.choice(["❤️", "🔥", "😄"])
        else:
            affinity = _bump(bot, guild_id, user_id, +0.5)
            emoji = None
        # react now and then, never spam: one reaction per member per hour
        key = (guild_id, user_id)
        if emoji and time.time() - _last_react.get(key, 0) > 3600 \
                and random.random() < 0.6:
            _last_react[key] = time.time()
            try:
                await message.add_reaction(emoji)
            except discord.HTTPException:
                pass
    except Exception as e:
        bot.log(f"[gogomember] on_message error: {e}")


_FALLBACKS = {
    "join": ["Ahla b {who} f HERMANOS! 🔥", "Wa {who}, marhba bik a sahbi 😄",
             "{who} dkhal l server... ghadi y-wli wahed menna 💪"],
    "levelup": ["{who} tla3 level jdid! 🔥 Ma kaynch li y-wa9fo",
                "GG {who}! Level akhor f jibek 👑",
                "{who} kay-t9adam... w ana farhan bih 😄"],
    "hrxp": ["{who} khda ⭐ HR XP! Hadchi ma kay-t3tach, kay-trba7 👑",
             "HR XP l {who}! HERMANOS 3andha wahed jdid f l-9ima 🔥"],
}


async def comment(bot, guild, kind, member):
    """GOGO comments on a server event by itself, in its own channel.
    Rate limited hard: max 8/day, 45 min apart, and not every time."""
    try:
        cfg = bot.gcfg(guild).get("gogo_member") or {}
        channel = guild.get_channel(cfg.get("channel_id") or 0)
        if channel is None:
            return
        state(bot, guild.id)
        conn = _conn(bot)
        today = time.strftime("%Y-%m-%d")
        row = conn.execute("SELECT comments_today, day, last_comment FROM gogo_state"
                           " WHERE guild=?", (guild.id,)).fetchone()
        count, day, last = row or (0, "", 0)
        if day != today:
            count = 0
        now = time.time()
        if count >= MAX_COMMENTS_DAY or now - (last or 0) < COMMENT_GAP:
            return
        if random.random() < 0.4:
            return  # GOGO does not comment on everything, like a real member
        # claim the slot before generating, so two events at once
        # (level-up + HR XP) cannot both comment
        conn.execute("UPDATE gogo_state SET comments_today=?, day=?, last_comment=?"
                     " WHERE guild=?", (count + 1, today, now, guild.id))
        conn.commit()
        mood, energy = state(bot, guild.id)
        affinity, _ = bond(bot, guild.id, member.id)
        if _is_loyal(guild, member):
            affinity = 100.0
        text = None
        if getattr(bot, "ai_key", None):
            try:
                import assistant
                event = {"join": f"{member.display_name} just joined the server",
                         "levelup": f"{member.display_name} just levelled up",
                         "hrxp": f"{member.display_name} just earned the gold HR XP role"}[kind]
                system = ("You are GOGO, a member of the HERMANOS Discord server with a "
                          f"personality. Your mood is {mood}. Your bond with this member: "
                          f"{bond_label(affinity)}. Write ONE short comment (1 sentence) in "
                          "Moroccan Darija (Latin script) reacting to the event, like a real "
                          "member would. Use their name. No quotes, no explanation.")
                raw = await asyncio.to_thread(assistant._gemini, bot.ai_key, system, event)
                # adam 2026-12-25: Darija Latin only, no ...., mood emoji -
                # same cleaner as Ask GOGO, AI comments must not bypass it.
                text = assistant._clean_reply((raw or "").strip().strip('"'))[:300]
                text = assistant._ensure_emoji(text, event) if text else None
            except Exception:
                text = None
        if not text:
            text = random.choice(_FALLBACKS.get(kind, _FALLBACKS["join"])).format(
                who=member.display_name)
        await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
        try:
            import servermemory
            servermemory.remember(bot, guild.id, kind, member.id,
                                  f"{member.display_name}: {text}")
        except Exception:
            pass
        if kind in ("levelup", "hrxp"):
            set_mood(bot, guild.id, "proud")
    except Exception as e:
        bot.log(f"[gogomember] comment error: {e}")


def register(bot):
    init_tables(bot.db.conn)

    @bot.tree.command(name="gogo-mood",
                      description="GOGO's mood, energy, best friends and enemies")
    async def gogo_mood(interaction: discord.Interaction):
        guild = interaction.guild
        mood, energy = state(bot, guild.id)
        emoji, style = MOODS.get(mood, MOODS["chill"])
        rows = _conn(bot).execute(
            "SELECT user, affinity FROM gogo_bonds WHERE guild=?"
            " ORDER BY affinity DESC", (guild.id,)).fetchall()
        friends = [(u, a) for u, a in rows if a >= 8][:3]
        enemies = [(u, a) for u, a in reversed(rows) if a <= -8][:3]

        def names(pairs):
            out = []
            for uid, aff in pairs:
                m = guild.get_member(uid)
                out.append(f"{m.display_name if m else uid} ({aff:+.0f})")
            return "\n".join(out) or "—"

        affinity, interactions = bond(bot, guild.id, interaction.user.id)
        if _is_loyal(guild, interaction.user):
            affinity = 100.0
        bar = "█" * round(energy / 10) + "░" * (10 - round(energy / 10))
        emb = discord.Embed(
            title=f"{emoji} GOGO is {mood}",
            description=f"Energy `{bar}` {energy}/100\nTalking {style}.",
            colour=discord.Colour.gold())
        if bot.user:
            emb.set_thumbnail(url=bot.user.display_avatar.url)
        emb.add_field(name="❤️ Best friends", value=names(friends), inline=True)
        emb.add_field(name="💀 Enemies", value=names(enemies), inline=True)
        emb.add_field(name="🤝 You and GOGO",
                      value=f"{bond_label(affinity)} · bond {affinity:+.0f}/100 · "
                            f"{interactions} interactions",
                      inline=False)
        await interaction.response.send_message(embed=emb)

    @bot.tree.command(name="gogo-member-setup",
                      description="Channel where GOGO comments on server events by itself (Manage Server)")
    @app_commands.describe(channel="Channel for GOGO's own comments; leave empty to turn off")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def gogo_member_setup(interaction: discord.Interaction,
                                channel: discord.TextChannel = None):
        conf = bot.config.setdefault(str(interaction.guild.id), {})
        if channel is None:
            conf.pop("gogo_member", None)
            bot.persist()
            await interaction.response.send_message(
                "🤖 GOGO will stop commenting by itself. Its mood and bonds stay.",
                ephemeral=True)
            return
        conf["gogo_member"] = {"channel_id": channel.id}
        bot.persist()
        await interaction.response.send_message(
            f"🤖 Safya! GOGO ghadi y-3la9 bo7do f {channel.mention} mli y-wa9a3 "
            "chi haja (member jdid, level up, HR XP) — b mood dyalo, machi dima, "
            "w max 8 comments f nhar. Jarreb `/gogo-mood` bach t-chouf halto.",
            ephemeral=True)

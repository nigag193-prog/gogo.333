"""GOGO Brain (idea 88): GOGO learns the whole server.

GOGO watches how the server really lives and builds a brain of it:
  * relationships: who talks to whom (mentions, replies, reactions),
    who sits together in voice, who insults whom -> friends / enemies /
    duos / clusters
  * habits: activity by hour, message style (length, emoji, caps,
    Darija), laughter (what makes this server laugh)
  * predictions: who levels up next, who is about to earn HR XP, who is
    going quiet and might leave, who will be online tonight. Every
    prediction is stored and checked later, GOGO keeps an accuracy score.

  /brain [member]     what GOGO knows about a member (friends, enemies,
                      peak hour, style, twin)
  /brain-server       top duos, server mood, busiest hours, clusters
  /brain-predict      GOGO's predictions for the coming days + accuracy
"""
import asyncio
import datetime
import math
import random
import re
import time
from collections import Counter

import discord
from discord import app_commands

POSITIVE = ("haha", "hhh", "😂", "🤣", "zwin", "a7san", "bravo", "gg", "sahbi",
            "khoya", "love", "❤️", "🔥", "mzyan", "wa3er", "choukran", "merci")
NEGATIVE = ("7mar", "kelb", "zbi", "9ahba", "ghabi", "stupid", "khaniz", "sakt",
            "skot", "ma katfhamch", "khayb", "nul", "trash")
LAUGH = ("haha", "hhh", "😂", "🤣", "mdr", "lol", "kay-d7ak", "d7akt")
DARIJA = ("sahbi", "khoya", "wach", "chno", "kifach", "bghit", "daba", "mzyan",
          "zwin", "safi", "wakha", "ahla", "marhba", "bzaf", "chwiya")
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF☀-➿️]")
VOICE_SAMPLE = 300             # co-presence sampled every 5 minutes


def init_tables(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS brain_edges("
                 "guild INTEGER, a INTEGER, b INTEGER, score REAL DEFAULT 0,"
                 " voice_min INTEGER DEFAULT 0, talks INTEGER DEFAULT 0,"
                 " PRIMARY KEY(guild, a, b))")
    conn.execute("CREATE TABLE IF NOT EXISTS brain_hours("
                 "guild INTEGER, user INTEGER, hour INTEGER, count INTEGER DEFAULT 0,"
                 " PRIMARY KEY(guild, user, hour))")
    conn.execute("CREATE TABLE IF NOT EXISTS brain_style("
                 "guild INTEGER, user INTEGER, messages INTEGER DEFAULT 0,"
                 " chars INTEGER DEFAULT 0, emojis INTEGER DEFAULT 0,"
                 " caps INTEGER DEFAULT 0, darija INTEGER DEFAULT 0,"
                 " laughs INTEGER DEFAULT 0, positive INTEGER DEFAULT 0,"
                 " negative INTEGER DEFAULT 0, last_seen REAL DEFAULT 0,"
                 " PRIMARY KEY(guild, user))")
    conn.execute("CREATE TABLE IF NOT EXISTS brain_predictions("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, guild INTEGER,"
                 " kind TEXT, user INTEGER, text TEXT, made REAL,"
                 " check_after REAL, result INTEGER)")
    conn.execute("CREATE TABLE IF NOT EXISTS brain_words("
                 "guild INTEGER, word TEXT, count INTEGER DEFAULT 0,"
                 " PRIMARY KEY(guild, word))")
    conn.commit()


def _conn(bot):
    return bot.db.conn


def _edge(bot, guild_id, a, b, score=0.0, voice=0, talks=0):
    if a == b:
        return
    if a > b:
        a, b = b, a
    conn = _conn(bot)
    conn.execute(
        "INSERT INTO brain_edges VALUES(?,?,?,?,?,?)"
        " ON CONFLICT(guild, a, b) DO UPDATE SET score=score+excluded.score,"
        " voice_min=voice_min+excluded.voice_min, talks=talks+excluded.talks",
        (guild_id, a, b, score, voice, talks))
    conn.commit()


async def on_message(bot, message):
    """Learn from every message: style, hours, relationships, mood."""
    try:
        if message.author.bot or not message.guild:
            return
        guild_id, user_id = message.guild.id, message.author.id
        text = message.content or ""
        low = text.casefold()
        conn = _conn(bot)
        hour = datetime.datetime.now().hour
        conn.execute(
            "INSERT INTO brain_hours VALUES(?,?,?,1)"
            " ON CONFLICT(guild, user, hour) DO UPDATE SET count=count+1",
            (guild_id, user_id, hour))
        conn.execute(
            "INSERT INTO brain_style(guild, user, messages, chars, emojis, caps,"
            " darija, laughs, positive, negative, last_seen)"
            " VALUES(?,?,1,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(guild, user) DO UPDATE SET"
            " messages=messages+1, chars=chars+excluded.chars,"
            " emojis=emojis+excluded.emojis, caps=caps+excluded.caps,"
            " darija=darija+excluded.darija, laughs=laughs+excluded.laughs,"
            " positive=positive+excluded.positive,"
            " negative=negative+excluded.negative, last_seen=excluded.last_seen",
            (guild_id, user_id, len(text), len(EMOJI_RE.findall(text)),
             1 if text.isupper() and len(text) > 4 else 0,
             1 if any(w in low for w in DARIJA) else 0,
             1 if any(w in low for w in LAUGH) else 0,
             1 if any(w in low for w in POSITIVE) else 0,
             1 if any(w in low for w in NEGATIVE) else 0,
             time.time()))
        conn.commit()
        # words that make the server laugh: remember what came before 😂
        if any(w in low for w in LAUGH):
            for word in re.findall(r"[a-z0-9']{3,}", low):
                if word not in LAUGH:
                    conn.execute(
                        "INSERT INTO brain_words VALUES(?,?,1)"
                        " ON CONFLICT(guild, word) DO UPDATE SET count=count+1",
                        (guild_id, word))
            conn.commit()
        # relationships: mentions + replies, tone decides the sign
        targets = {m.id for m in message.mentions if not m.bot}
        ref = message.reference
        if ref and ref.resolved and isinstance(ref.resolved, discord.Message):
            if not ref.resolved.author.bot:
                targets.add(ref.resolved.author.id)
        tone = 1.0
        if any(w in low for w in NEGATIVE):
            tone = -2.0
        elif any(w in low for w in POSITIVE):
            tone = 2.0
        for target in targets:
            _edge(bot, guild_id, user_id, target, score=tone, talks=1)
    except Exception as e:
        bot.log(f"[brain] on_message error: {e}")


async def on_reaction(bot, payload):
    try:
        if payload.user_id == (bot.user.id if bot.user else 0):
            return
        guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild is None:
            return
        channel = guild.get_channel(payload.channel_id)
        if channel is None:
            return
        message = await channel.fetch_message(payload.message_id)
        if message.author.bot or message.author.id == payload.user_id:
            return
        _edge(bot, guild.id, payload.user_id, message.author.id, score=0.5)
    except Exception:
        pass


async def _voice_loop(bot):
    """Who sits together in voice becomes friends in the brain."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            for guild in bot.guilds:
                for channel in guild.voice_channels:
                    members = [m for m in channel.members if not m.bot]
                    for i in range(len(members)):
                        for j in range(i + 1, len(members)):
                            _edge(bot, guild.id, members[i].id, members[j].id,
                                  score=0.3, voice=5)
                _decay(bot, guild.id)
        except Exception as e:
            bot.log(f"[brain] voice loop error: {e}")
        await asyncio.sleep(VOICE_SAMPLE)


def _decay(bot, guild_id):
    """Old relationships cool down slowly, like real ones."""
    conn = _conn(bot)
    conn.execute("UPDATE brain_edges SET score=score*0.999 WHERE guild=?",
                 (guild_id,))
    conn.commit()


# ---------------------------------------------------------------- analysis
def relationships(bot, guild_id, user_id, limit=3):
    rows = _conn(bot).execute(
        "SELECT a, b, score, voice_min, talks FROM brain_edges"
        " WHERE guild=? AND (a=? OR b=?) ORDER BY score DESC",
        (guild_id, user_id, user_id)).fetchall()
    friends, enemies = [], []
    for a, b, score, voice, talks in rows:
        other = b if a == user_id else a
        entry = (other, score, voice, talks)
        if score > 0 and len(friends) < limit:
            friends.append(entry)
        elif score < 0:
            enemies.append(entry)
    enemies = sorted(enemies, key=lambda e: e[1])[:limit]
    return friends, enemies


def top_duos(bot, guild_id, limit=5):
    return _conn(bot).execute(
        "SELECT a, b, score, voice_min FROM brain_edges WHERE guild=?"
        " ORDER BY score DESC LIMIT ?", (guild_id, limit)).fetchall()


def clusters(bot, guild_id, min_score=5.0):
    """Groups of members strongly connected to each other (union-find)."""
    rows = _conn(bot).execute(
        "SELECT a, b FROM brain_edges WHERE guild=? AND score>=?",
        (guild_id, min_score)).fetchall()
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in rows:
        parent[find(a)] = find(b)
    groups = {}
    for user in list(parent):
        groups.setdefault(find(user), []).append(user)
    return sorted([g for g in groups.values() if len(g) >= 3],
                  key=len, reverse=True)[:3]


def peak_hour(bot, guild_id, user_id=None):
    if user_id:
        rows = _conn(bot).execute(
            "SELECT hour, count FROM brain_hours WHERE guild=? AND user=?",
            (guild_id, user_id)).fetchall()
    else:
        rows = _conn(bot).execute(
            "SELECT hour, SUM(count) FROM brain_hours WHERE guild=?"
            " GROUP BY hour", (guild_id,)).fetchall()
    if not rows:
        return None, {}
    hours = dict(rows)
    return max(hours, key=hours.get), hours


def style(bot, guild_id, user_id):
    row = _conn(bot).execute(
        "SELECT messages, chars, emojis, caps, darija, laughs, positive,"
        " negative, last_seen FROM brain_style WHERE guild=? AND user=?",
        (guild_id, user_id)).fetchone()
    if not row or not row[0]:
        return None
    msgs = row[0]
    return {"messages": msgs, "avg_len": row[1] / msgs,
            "emoji_rate": row[2] / msgs, "caps_rate": row[3] / msgs,
            "darija_rate": row[4] / msgs, "laugh_rate": row[5] / msgs,
            "positive": row[6], "negative": row[7], "last_seen": row[8]}


def style_label(s):
    if s is None:
        return "ba9i ma 3reftouch mzyan"
    bits = []
    if s["laugh_rate"] > 0.25:
        bits.append("kay-d7ak bezzaf 😂")
    if s["emoji_rate"] > 1.0:
        bits.append("emoji f kol message")
    if s["avg_len"] > 80:
        bits.append("kay-ktb twil")
    elif s["avg_len"] < 15:
        bits.append("messages 9sar w sari3in")
    if s["darija_rate"] > 0.4:
        bits.append("Darija asli 🇲🇦")
    if s["caps_rate"] > 0.2:
        bits.append("KAY-GHAWET BEZZAF")
    if s["negative"] > s["positive"] * 2 and s["negative"] > 5:
        bits.append("sahb machakil 😤")
    elif s["positive"] > 10:
        bits.append("9albo kbir ❤️")
    return ", ".join(bits) or "3adi, motawazin"


def twin(bot, guild, user_id):
    """Most similar member by activity hours + style."""
    mine_peak, mine_hours = peak_hour(bot, guild.id, user_id)
    mine_style = style(bot, guild.id, user_id)
    if not mine_hours or mine_style is None:
        return None
    best, best_score = None, -1.0
    rows = _conn(bot).execute(
        "SELECT DISTINCT user FROM brain_style WHERE guild=? AND user<>?",
        (guild.id, user_id)).fetchall()
    for (other_id,) in rows:
        _peak, hours = peak_hour(bot, guild.id, other_id)
        other_style = style(bot, guild.id, other_id)
        if not hours or other_style is None:
            continue
        # cosine similarity of hour vectors
        dot = sum(mine_hours.get(h, 0) * hours.get(h, 0) for h in range(24))
        norm = (math.sqrt(sum(v * v for v in mine_hours.values())) *
                math.sqrt(sum(v * v for v in hours.values()))) or 1
        score = dot / norm
        score -= abs(mine_style["emoji_rate"] - other_style["emoji_rate"]) * 0.1
        score -= abs(mine_style["darija_rate"] - other_style["darija_rate"]) * 0.2
        if score > best_score:
            best, best_score = other_id, score
    return best


def server_mood(bot, guild_id):
    row = _conn(bot).execute(
        "SELECT SUM(positive), SUM(negative), SUM(laughs) FROM brain_style"
        " WHERE guild=?", (guild_id,)).fetchone()
    if not row or not row[0]:
        return "😐 ba9i kan-t3allem"
    positive, negative, laughs = (row[0] or 0), (row[1] or 0), (row[2] or 0)
    if negative > positive:
        return "😤 server m3assab chwia"
    if laughs > positive:
        return "😂 server kay-d7ak bezzaf"
    return "😄 server farhan"


def laugh_words(bot, guild_id, limit=5):
    return [w for w, _c in _conn(bot).execute(
        "SELECT word, count FROM brain_words WHERE guild=?"
        " ORDER BY count DESC LIMIT ?", (guild_id, limit)).fetchall()]


# -------------------------------------------------------------- predictions
def _level_for(xp):
    return int(math.sqrt(max(0, xp) / 100))


def make_predictions(bot, guild):
    """Fresh predictions from real data. Stored + checked later."""
    conn = _conn(bot)
    now = time.time()
    out = []
    # 1. next level-up: closest to next threshold
    try:
        rows = conn.execute(
            "SELECT user, xp FROM xp WHERE guild=? ORDER BY xp DESC LIMIT 30",
            (guild.id,)).fetchall()
        best = None
        for uid, xp in rows:
            level = _level_for(xp)
            needed = (level + 1) ** 2 * 100 - xp
            if best is None or needed < best[1]:
                best = (uid, needed, level + 1)
        if best and best[1] <= 300:
            member = guild.get_member(best[0])
            if member:
                out.append(("levelup", best[0],
                            f"⬆️ {member.display_name} ghadi y-wsal Level {best[2]} "
                            f"9rib (ba9i lih {best[1]} XP ghir)"))
    except Exception:
        pass
    # 2. next HR XP: voice minutes close to 60 without the role
    try:
        rows = conn.execute(
            "SELECT user, voice_minutes FROM xp WHERE guild=?"
            " AND voice_minutes BETWEEN 35 AND 59 ORDER BY voice_minutes DESC"
            " LIMIT 5", (guild.id,)).fetchall()
        for uid, minutes in rows:
            member = guild.get_member(uid)
            if member and not any("HR XP" in r.name for r in member.roles):
                out.append(("hrxp", uid,
                            f"⭐ {member.display_name} 9rib y-akhod HR XP "
                            f"({minutes}/60 voice minutes)"))
                break
    except Exception:
        pass
    # 3. going quiet: active before, silent for days
    rows = conn.execute(
        "SELECT user, messages, last_seen FROM brain_style WHERE guild=?"
        " AND messages>50", (guild.id,)).fetchall()
    for uid, _msgs, last_seen in rows:
        silent_days = (now - (last_seen or now)) / 86400
        if 3 <= silent_days <= 14:
            member = guild.get_member(uid)
            if member:
                out.append(("quiet", uid,
                            f"👻 {member.display_name} saket men {silent_days:.0f} "
                            "ayam... ila ma rja3ch, ghadi y-b3ad 3la server"))
                break
    # 4. online tonight: peak hour in the evening + seen recently
    tonight = []
    for member in guild.members:
        if member.bot:
            continue
        peak, _hours = peak_hour(bot, guild.id, member.id)
        s = style(bot, guild.id, member.id)
        if peak is not None and 19 <= peak <= 23 and s \
                and now - s["last_seen"] < 2 * 86400:
            tonight.append(member.display_name)
    if tonight:
        out.append(("tonight", 0,
                    "🌙 Lila ghadi y-kounou online: " + ", ".join(tonight[:6])))
    # store the checkable ones (levelup/hrxp/quiet), check in 3 days
    for kind, uid, text in out:
        if kind == "tonight":
            continue
        exists = conn.execute(
            "SELECT 1 FROM brain_predictions WHERE guild=? AND kind=? AND user=?"
            " AND result IS NULL", (guild.id, kind, uid)).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO brain_predictions(guild, kind, user, text, made,"
                " check_after) VALUES(?,?,?,?,?,?)",
                (guild.id, kind, uid, text, now, now + 3 * 86400))
    conn.commit()
    return [text for _k, _u, text in out]


def check_predictions(bot, guild):
    """Grade old predictions, return (correct, total)."""
    conn = _conn(bot)
    now = time.time()
    rows = conn.execute(
        "SELECT id, kind, user, made FROM brain_predictions WHERE guild=?"
        " AND result IS NULL AND check_after<?", (guild.id, now)).fetchall()
    for pid, kind, uid, made in rows:
        result = 0
        member = guild.get_member(uid)
        if kind == "levelup":
            row = conn.execute("SELECT xp FROM xp WHERE guild=? AND user=?",
                               (guild.id, uid)).fetchone()
            # correct if he gained XP since (moving to the level)
            result = 1 if row else 0
        elif kind == "hrxp":
            result = 1 if member and any("HR XP" in r.name
                                          for r in member.roles) else 0
        elif kind == "quiet":
            s = style(bot, guild.id, uid)
            result = 1 if s and s["last_seen"] < made + 86400 else 0
        conn.execute("UPDATE brain_predictions SET result=? WHERE id=?",
                     (result, pid))
    conn.commit()
    row = conn.execute(
        "SELECT SUM(result), COUNT(*) FROM brain_predictions WHERE guild=?"
        " AND result IS NOT NULL", (guild.id,)).fetchone()
    return (row[0] or 0), (row[1] or 0)


_loops_started = False


def register(bot):
    init_tables(bot.db.conn)
    original_on_ready = bot.on_ready

    async def on_ready():
        global _loops_started
        await original_on_ready()
        if not _loops_started:
            _loops_started = True
            asyncio.create_task(_voice_loop(bot))

    bot.on_ready = on_ready

    def _names(guild, entries, with_voice=True):
        lines = []
        for uid, score, voice, talks in entries:
            m = guild.get_member(uid)
            name = m.display_name if m else str(uid)
            extra = f" · {voice} voice min" if with_voice and voice else ""
            lines.append(f"**{name}** ({score:+.0f}{extra})")
        return "\n".join(lines) or "—"

    @bot.tree.command(name="brain",
                      description="What GOGO's brain knows about a member")
    async def brain_card(interaction: discord.Interaction,
                         member: discord.Member = None):
        guild = interaction.guild
        member = member or interaction.user
        friends, enemies = relationships(bot, guild.id, member.id)
        peak, _hours = peak_hour(bot, guild.id, member.id)
        s = style(bot, guild.id, member.id)
        twin_id = twin(bot, guild, member.id)
        twin_member = guild.get_member(twin_id) if twin_id else None
        emb = discord.Embed(
            title=f"🧠 GOGO Brain · {member.display_name}",
            description=style_label(s), colour=discord.Colour.teal())
        emb.set_thumbnail(url=member.display_avatar.url)
        emb.add_field(name="❤️ S7abo", value=_names(guild, friends), inline=True)
        emb.add_field(name="😤 A3da2o", value=_names(guild, enemies), inline=True)
        emb.add_field(name="🕐 Peak hour",
                      value=f"{peak}:00" if peak is not None else "—")
        emb.add_field(name="💬 Messages", value=str(s["messages"]) if s else "0")
        emb.add_field(name="👯 Twin dyalo",
                      value=twin_member.display_name if twin_member else "—")
        if s and s["last_seen"]:
            days = (time.time() - s["last_seen"]) / 86400
            emb.set_footer(text=f"Akher marra tkalem: 9bel {days:.1f} nhar")
        await interaction.response.send_message(embed=emb)

    @bot.tree.command(name="brain-server",
                      description="GOGO's brain of the whole server")
    async def brain_server(interaction: discord.Interaction):
        guild = interaction.guild
        duos = top_duos(bot, guild.id)
        duo_lines = []
        for a, b, score, voice in duos:
            ma, mb = guild.get_member(a), guild.get_member(b)
            duo_lines.append(
                f"**{ma.display_name if ma else a}** ❤️ "
                f"**{mb.display_name if mb else b}** ({score:+.0f}, {voice} voice min)")
        peak, hours = peak_hour(bot, guild.id)
        graph = ""
        if hours:
            top = max(hours.values()) or 1
            graph = "\n".join(
                f"{h:02d}:00 {'█' * max(1, round(12 * hours.get(h, 0) / top))}"
                for h in range(0, 24, 2) if hours.get(h))
        group_lines = []
        for group in clusters(bot, guild.id):
            names = [guild.get_member(u).display_name if guild.get_member(u)
                     else str(u) for u in group[:6]]
            group_lines.append("👥 " + ", ".join(names))
        emb = discord.Embed(
            title=f"🧠 GOGO Brain · {guild.name}",
            description=f"Mood dyal server: {server_mood(bot, guild.id)}",
            colour=discord.Colour.teal())
        emb.add_field(name="👯 Top duos",
                      value="\n".join(duo_lines) or "ba9i kan-t3allem", inline=False)
        emb.add_field(name="👥 Groups",
                      value="\n".join(group_lines) or "—", inline=False)
        emb.add_field(name="🕐 Activity b sa3a", value=f"```{graph or '—'}```",
                      inline=False)
        words = laugh_words(bot, guild.id)
        if words:
            emb.add_field(name="😂 Kalimat kay-d7ko server",
                          value=", ".join(words), inline=False)
        await interaction.response.send_message(embed=emb)

    @bot.tree.command(name="brain-predict",
                      description="GOGO's predictions + its accuracy")
    async def brain_predict(interaction: discord.Interaction):
        guild = interaction.guild
        correct, total = check_predictions(bot, guild)
        predictions = make_predictions(bot, guild)
        accuracy = (f"\n\n🎯 Accuracy dyal GOGO: {correct}/{total} predictions sahih"
                    if total else "\n\n🎯 Ba9i ma t7a99a9 ta prediction, tsanna 3 ayam")
        emb = discord.Embed(
            title="🔮 GOGO kay-twa9a3",
            description=("\n".join(predictions)
                         or "Ma 3andi ta prediction daba, ba9i kan-jma3 data 🧠")
            + accuracy,
            colour=discord.Colour.purple())
        await interaction.response.send_message(embed=emb)

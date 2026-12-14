"""Server Memory (94) + GOGO the mediator (95).

94: GOGO keeps the server's memories: first messages, joins, level-ups,
HR XP, quiz wins, ghosts, the funniest messages. On the anniversary of
a memory it reposts it: "nhar b7al l-youm...". /memories browses them,
/memory-add lets staff save one by hand.

95: When the brain sees two members becoming enemies, GOGO tries to make
peace: it tags both with a shared question in its channel. If both answer
within a day, both win coins, their relationship score jumps, and GOGO
announces the peace. One mediation per day at most.
"""
import asyncio
import datetime
import random
import time

import discord
from discord import app_commands

ENEMY_SCORE = -10
MEDIATION_REWARD = 250
PEACE_QUESTIONS = [
    "Chno a7san game l3abtouh f hyatkom? Jawbo joujkom 🎮",
    "Ila rba7to million, chno awal haja ghadi t-chriwha? 💰",
    "Chkon a9wa: Goku wla Vegeta? Dfa3o 3la ra2ykom 😂",
    "Chno akbar dahk wa9a3 likom f HERMANOS? 😂",
    "Pizza wla tacos? Had sou2al kay-farra9 s7ab 🍕",
    "Chno l-game li ma kat-mallouch mno abadan? 🎯",
]
PEACE_LINES = [
    "🕊️ Safya, {a} w {b} tsal7o! GOGO farhan bikom, khodo {coins} coins kol wahad",
    "🤝 Peace! {a} w {b} wllaw s7ab tani, +{coins} coins l kol wahad",
    "❤️ {a} w {b} salaw l-machakil. HERMANOS famille wahda, +{coins} 🪙",
]


def init_tables(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS server_memories("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, guild INTEGER,"
                 " kind TEXT, user INTEGER, text TEXT, day TEXT, ts REAL,"
                 " shown_year INTEGER DEFAULT 0)")
    conn.execute("CREATE TABLE IF NOT EXISTS mediations("
                 "guild INTEGER, a INTEGER, b INTEGER, channel INTEGER,"
                 " started REAL, a_done INTEGER DEFAULT 0,"
                 " b_done INTEGER DEFAULT 0, done INTEGER DEFAULT 0,"
                 " PRIMARY KEY(guild, a, b))")
    conn.commit()


def _conn(bot):
    return bot.db.conn


def _channel(bot, guild):
    cfg = bot.gcfg(guild).get("gogo_member") or {}
    return guild.get_channel(cfg.get("channel_id") or 0)


def remember(bot, guild_id, kind, user_id, text):
    try:
        conn = _conn(bot)
        conn.execute(
            "INSERT INTO server_memories(guild, kind, user, text, day, ts)"
            " VALUES(?,?,?,?,?,?)",
            (guild_id, kind, user_id, text[:500],
             datetime.date.today().isoformat(), time.time()))
        conn.commit()
    except Exception:
        pass


async def on_message(bot, message):
    try:
        if message.author.bot or not message.guild:
            return
        guild_id, user_id = message.guild.id, message.author.id
        conn = _conn(bot)
        # first message of a member = memory
        seen = conn.execute(
            "SELECT 1 FROM server_memories WHERE guild=? AND kind='first'"
            " AND user=?", (guild_id, user_id)).fetchone()
        joined = message.author.joined_at
        recent_join = joined is not None and (
            time.time() - joined.timestamp() < 86400)
        if not seen and message.content and recent_join:
            remember(bot, guild_id, "first", user_id,
                     f"{message.author.display_name} gal awal message dyalo: "
                     f"\"{message.content[:200]}\"")
        # mediation answers
        rows = conn.execute(
            "SELECT a, b, channel, a_done, b_done FROM mediations"
            " WHERE guild=? AND done=0 AND started>? AND (a=? OR b=?)",
            (guild_id, time.time() - 86400, user_id, user_id)).fetchall()
        for a, b, channel_id, a_done, b_done in rows:
            if message.channel.id != channel_id:
                continue
            was_done = a_done if user_id == a else b_done
            if user_id == a:
                a_done = 1
            if user_id == b:
                b_done = 1
            conn.execute(
                "UPDATE mediations SET a_done=?, b_done=? WHERE guild=?"
                " AND a=? AND b=?", (a_done, b_done, guild_id, a, b))
            conn.commit()
            if a_done and b_done:
                conn.execute(
                    "UPDATE mediations SET done=1 WHERE guild=? AND a=? AND b=?",
                    (guild_id, a, b))
                conn.commit()
                try:
                    import brain
                    brain._edge(bot, guild_id, a, b, score=15, talks=1)
                except Exception:
                    pass
                try:
                    import extras
                    for uid in (a, b):
                        balance, _, _ = extras._row(conn, guild_id, uid)
                        extras._save(conn, guild_id, uid,
                                     balance=balance + MEDIATION_REWARD)
                except Exception:
                    pass
                ma = message.guild.get_member(a)
                mb = message.guild.get_member(b)
                line = random.choice(PEACE_LINES).format(
                    a=ma.mention if ma else a, b=mb.mention if mb else b,
                    coins=MEDIATION_REWARD)
                await message.channel.send(line)
                remember(bot, guild_id, "peace", a,
                         f"{ma.display_name if ma else a} w "
                         f"{mb.display_name if mb else b} tsal7o b mosa3adat GOGO 🕊️")
            elif not was_done:
                other = b if user_id == a else a
                await message.reply(
                    f"🕊️ {message.author.mention} jawb! Ba9i ghir <@{other}> "
                    "y-jawb w tsal7o w trba7o coins")
    except Exception as e:
        bot.log(f"[servermemory] on_message error: {e}")


async def _memory_loop(bot):
    """Repost memories on their anniversary + start mediations."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            today = datetime.date.today()
            for guild in bot.guilds:
                channel = _channel(bot, guild)
                if channel is None:
                    continue
                conn = _conn(bot)
                rows = conn.execute(
                    "SELECT id, text, day FROM server_memories WHERE guild=?"
                    " AND shown_year<?", (guild.id, today.year)).fetchall()
                for mid, text, day in rows:
                    try:
                        when = datetime.date.fromisoformat(day)
                    except ValueError:
                        continue
                    if when.month == today.month and when.day == today.day \
                            and (today - when).days >= 7:
                        await channel.send(
                            f"📚 **Dhikra men HERMANOS** — nhar b7al l-youm "
                            f"({day}):\n{text}")
                        conn.execute(
                            "UPDATE server_memories SET shown_year=? WHERE id=?",
                            (today.year, mid))
                        conn.commit()
                await _maybe_mediate(bot, guild, channel)
        except Exception as e:
            bot.log(f"[servermemory] loop error: {e}")
        await asyncio.sleep(6 * 3600)


async def _maybe_mediate(bot, guild, channel):
    conn = _conn(bot)
    active = conn.execute(
        "SELECT 1 FROM mediations WHERE guild=? AND done=0"
        " AND started>?", (guild.id, time.time() - 86400)).fetchone()
    if active:
        return
    # expire old unfinished mediations
    conn.execute("UPDATE mediations SET done=1 WHERE guild=? AND done=0"
                 " AND started<=?", (guild.id, time.time() - 86400))
    conn.commit()
    try:
        rows = conn.execute(
            "SELECT a, b, score FROM brain_edges WHERE guild=? AND score<=?"
            " ORDER BY score ASC LIMIT 5", (guild.id, ENEMY_SCORE)).fetchall()
    except Exception:
        return
    for a, b, _score in rows:
        ma, mb = guild.get_member(a), guild.get_member(b)
        if not ma or not mb or ma.bot or mb.bot:
            continue
        recent = conn.execute(
            "SELECT 1 FROM mediations WHERE guild=? AND a=? AND b=?"
            " AND started>?", (guild.id, a, b, time.time() - 7 * 86400)).fetchone()
        if recent:
            continue
        conn.execute(
            "INSERT OR REPLACE INTO mediations VALUES(?,?,?,?,?,0,0,0)",
            (guild.id, a, b, channel.id, time.time()))
        conn.commit()
        await channel.send(
            f"🕊️ {ma.mention} {mb.mention} — GOGO chaf bli binatkom machakil, "
            "w bgha y-sala7 binatkom. Jawbo **joujkom** hna 3la had sou2al "
            f"w kol wahad ghadi y-rba7 {MEDIATION_REWARD} coins:\n"
            f"❓ **{random.choice(PEACE_QUESTIONS)}**")
        return


_loops_started = False


def register(bot):
    init_tables(bot.db.conn)
    original_on_ready = bot.on_ready

    async def on_ready():
        global _loops_started
        await original_on_ready()
        if not _loops_started:
            _loops_started = True
            asyncio.create_task(_memory_loop(bot))

    bot.on_ready = on_ready

    @bot.tree.command(name="memories",
                      description="HERMANOS memories GOGO has saved")
    async def memories(interaction: discord.Interaction):
        rows = _conn(bot).execute(
            "SELECT text, day FROM server_memories WHERE guild=?"
            " ORDER BY RANDOM() LIMIT 8", (interaction.guild.id,)).fetchall()
        total = _conn(bot).execute(
            "SELECT COUNT(*) FROM server_memories WHERE guild=?",
            (interaction.guild.id,)).fetchone()[0]
        emb = discord.Embed(
            title="📚 Dhikrayat HERMANOS",
            description=("\n\n".join(f"**{day}** — {text}" for text, day in rows)
                         or "Ba9i ma kayn ta dhikra, GOGO kay-jma3hom daba 🧠"),
            colour=discord.Colour.gold())
        emb.set_footer(text=f"{total} dhikra mkhazna · GOGO kay-3awd y-postihom f anniversaire dyalhom")
        await interaction.response.send_message(embed=emb)

    @bot.tree.command(name="memory-add",
                      description="Save a server memory by hand (Manage Server)")
    @app_commands.describe(text="The memory to save")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def memory_add(interaction: discord.Interaction, text: str):
        remember(bot, interaction.guild.id, "manual", interaction.user.id, text)
        await interaction.response.send_message(
            "📚 Tkhaznat! GOGO ghadi y-tfakarha w y-3awd y-postihha f anniversaire dyalha.",
            ephemeral=True)

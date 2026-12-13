"""GOGO's life: Voice Ghost (59), anniversaries (62), daily question (65).

59 Voice Ghost: a member who sits in voice with the mic muted for a long
   time becomes a ghost: GOGO gives him the 👻 Ghost role and comments
   about him with a DIFFERENT line every time (AI-written when possible,
   big template pool otherwise, never the same twice in a row). Unmute
   or leave voice and the role goes away.
62 Anniversaries: GOGO remembers the day each member joined (and the day
   he earned HR XP) and celebrates it by itself with a message and a
   coin gift. Milestones too: 30 / 100 / 365 days in the server.
65 Daily question: once a day GOGO picks a random member, tags him in the
   chat of a RANDOM VOICE channel (adam: questions only in voice-channel
   chats) and asks him a
   question. Then it plays with his mind until he answers: hints, teasing,
   persuasion. If he insults GOGO, GOGO roasts him back ("mkalkh, ma3rftich
   l-jawab w khtarti tsabni?") and keeps pushing. When he finally answers,
   GOGO tells him if it is right or wrong, gives coins if right, and then
   stops talking to him. /gogo-quiz starts one now (Manage Server).
"""
import asyncio
import datetime
import random
import re
import time

import discord
from discord import app_commands

GHOST_AFTER = 90 * 60          # muted in voice this long = ghost
GHOST_ROLE = "👻 Ghost"
QUIZ_TIMEOUT = 6 * 3600
QUIZ_MAX_ATTEMPTS = 5
QUIZ_REWARD = 300
ANNIVERSARY_GIFT = 500
EXCLUDE_CHANNEL_WORDS = ("log", "mod", "staff", "ticket", "admin", "owner",
                         "welcome", "rules", "announce", "stats", "verify")

_ghost_since = {}              # (guild, user) -> ts muted since
_ghosts = set()                # (guild, user) currently ghost
_last_line = {}                # (guild, kind) -> last template used

GHOST_LINES = [
    "{who} kayn m3ana f voice walakin ro7o ghayba 👻",
    "Chi wahed y-fi9 {who}, rah wla ghost b sah 👻",
    "{who} saket men zman... wach ba9i 3ayech? 👻",
    "Mic dyal {who} mat, w howa wla ro7 kat-hawem f voice 👻",
    "{who} kay-sma3 kolchi w ma kay-goul walou... ghost mode 👻",
    "Attention: {who} t7awel l ghost, li y-sma3 sawto y-3lamna 👻",
    "{who} f voice ghir b jismo, 3a9lo f blasa akhra 👻",
    "Ghost jdid f server: {who} 👻 Sawto ghayb men sa3at",
    "{who} kay-ra9ebna b skat... ana khayf mno daba 👻",
    "Ila {who} hdar daba, ghadi n-tkhla3 kamlin 👻",
    "{who} wla decoration dyal voice channel 👻",
    "Skat dyal {who} wla aswat men kalamo 👻",
]
GHOST_BACK_LINES = [
    "{who} rja3 men l-mawt! Sawto ba9i kayn 😂",
    "Ghost {who} tkalem! Ma3jiza f HERMANOS 🔥",
    "{who} fa9 أخيرا, marhba bik bin l-a7ya2 😄",
    "Sawt {who} rja3, safi ma ba9ach ghost 👻➡️😄",
]
ANNIVERSARY_LINES = [
    "Nhar b7al l-youm, {who} dkhal HERMANOS 🎂 {gift} coins gift men 3andi!",
    "Anniversaire dyal {who} f server l-youm! 🎉 Khod {gift} coins a sahbi",
    "{who} kamal {years} f HERMANOS 🎂 Hadchi kay-stahel {gift} coins",
    "Ma nsitch a {who}: nhar b7al hada dkhalti 3andna 🎉 {gift} coins lik",
]
MILESTONE_LINES = [
    "{who} kamal {days} nhar f HERMANOS 🔥 {gift} coins gift!",
    "{days} nhar w {who} ba9i m3ana 💪 Khod {gift} coins",
]
QUESTIONS = [  # (question, accepted answers)
    ("Ch7al men continent kayn f l-3alam?", ["7", "sab3a", "seven"]),
    ("Achno hiya 3asimat l-Maghrib?", ["rabat", "rbat"]),
    ("Ch7al men joueur kay-l3ab f équipe dyal kora f terrain?", ["11", "hdach"]),
    ("Achno akbar océan f l-3alam?", ["pacifique", "pacific", "hadi", "l-hadi"]),
    ("Ch7al men nhar kayn f sana bissextile?", ["366"]),
    ("Achno hiya akbar planète f système solaire?", ["jupiter", "mushtari"]),
    ("Chkon rba7 Coupe du Monde 2022?", ["argentine", "argentina", "l-arjantin"]),
    ("Ch7al men 9alb 3and l-octopus?", ["3", "tlata", "three"]),
    ("Achno l-7ayawan li kay-tbadal louno 3la 7sab blasa?", ["caméléon", "cameleon", "hirba2", "l-hirba"]),
    ("Ch7al men da9i9a kayn f nhar kamel?", ["1440"]),
    ("Achno hiya asra3 7ayawan f l-ard?", ["guépard", "guepard", "fahd", "cheetah"]),
    ("Achno l-metal li kay-koun liquide f température dyal dar?", ["mercure", "mercury", "zibaq"]),
]
INSULT_WORDS = ("7mar", "hmar", "kelb", "kalb", "zbi", "9ahba", "qahba", "ghabi",
                "stupid", "idiot", "sakt", "skot", "ma katfhamch", "bot khayb",
                "useless", "trash", "nul", "khaniz")
ROAST_LINES = [
    "Mkalkh 😂 ma3rftich l-jawab w khtarti tsabni? Jawb a sahbi, machi s3ib",
    "Hahaha, sabbni kima bghiti, walakin l-jawab ba9i ma 3titihch 😏 Fakar chwia",
    "Ana bot w 3andi jawab, nta insan w ma 3andekch? 😂 Yallah jawb",
    "L-insult ma ghadi y-jawbekch 3la sou2al a {who} 😌 Rakez w jawb",
    "Zid sabb, ana ghadi n-b9a hna 7ta tjawb 😎 Sou2al ba9i kay-tsannak",
]
PERSUADE_LINES = [
    "9rib a {who}... fakar chwia akhor, rak 9ader 3liha 💪",
    "La la, machi hadak 😂 Jarreb marra akhra, ghadi t-jibha",
    "Hmm, jawbek ghrib... wakin ana 3arfek dki, 3awd fakar 🤔",
    "Ma t-staslamch a {who}, l-jawab 9rib mennek aktar ma kat-tsawwar 👀",
    "Ghalat, walakin ma ghadi n-goul likch l-jawab 😏 Zid 7awel",
    "Rak kat-9arreb... wla kat-b3ad? 😂 Kamal, ana kay-tsannak",
]


def init_tables(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_quiz("
                 "guild INTEGER PRIMARY KEY, user INTEGER, channel INTEGER,"
                 " question TEXT, answers TEXT, attempts INTEGER DEFAULT 0,"
                 " started REAL)")
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_events("
                 "guild INTEGER, user INTEGER, kind TEXT, day TEXT,"
                 " PRIMARY KEY(guild, user, kind))")
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_celebrated("
                 "guild INTEGER, user INTEGER, kind TEXT, year INTEGER,"
                 " PRIMARY KEY(guild, user, kind, year))")
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_quiz_day("
                 "guild INTEGER PRIMARY KEY, day TEXT)")
    conn.commit()


def _conn(bot):
    return bot.db.conn


def _gift_coins(bot, guild_id, user_id, amount):
    try:
        import extras
        conn = _conn(bot)
        balance, _, _ = extras._row(conn, guild_id, user_id)
        extras._save(conn, guild_id, user_id, balance=balance + amount)
    except Exception:
        pass


def _announce_channel(bot, guild):
    cfg = bot.gcfg(guild).get("gogo_member") or {}
    return guild.get_channel(cfg.get("channel_id") or 0)


def _pick_line(guild_id, kind, pool, **fmt):
    choices = [l for l in pool if l != _last_line.get((guild_id, kind))]
    line = random.choice(choices or pool)
    _last_line[(guild_id, kind)] = line
    return line.format(**fmt)


async def _ai_line(bot, system, prompt):
    if not getattr(bot, "ai_key", None):
        return None
    try:
        import assistant
        raw = await asyncio.to_thread(assistant._gemini, bot.ai_key, system, prompt)
        return (raw or "").strip().strip('"')[:400] or None
    except Exception:
        return None


# ---------------------------------------------------------------- 59 ghost
async def on_voice(bot, member, before, after):
    try:
        if member.bot:
            return
        key = (member.guild.id, member.id)
        in_voice = after.channel is not None
        muted = bool(after.self_mute or after.self_deaf)
        if in_voice and muted:
            _ghost_since.setdefault(key, time.time())
        else:
            _ghost_since.pop(key, None)
            if key in _ghosts:
                _ghosts.discard(key)
                role = discord.utils.get(member.guild.roles, name=GHOST_ROLE)
                if role and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="GOGO: ghost spoke again")
                    except discord.HTTPException:
                        pass
                channel = _announce_channel(bot, member.guild)
                if channel and random.random() < 0.7:
                    line = await _ai_line(
                        bot, "You are GOGO, a funny member of HERMANOS Discord. "
                        "Write ONE short Darija (Latin script) line, different every "
                        "time, joking that this member finally unmuted/spoke after "
                        "being a silent ghost in voice. Use his name. No quotes.",
                        member.display_name)
                    if not line:
                        line = _pick_line(member.guild.id, "ghost_back",
                                          GHOST_BACK_LINES, who=member.display_name)
                    try:
                        await channel.send(line, allowed_mentions=discord.AllowedMentions.none())
                    except discord.HTTPException:
                        pass
    except Exception as e:
        bot.log(f"[gogolife] ghost voice error: {e}")


async def _ghost_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            now = time.time()
            # Seed members already muted in voice (e.g. after a restart):
            # on_voice only fires on a change, so without this their
            # 90 minutes would never start counting.
            for guild in bot.guilds:
                for vc in guild.voice_channels:
                    for m in vc.members:
                        if not m.bot and m.voice and (m.voice.self_mute or m.voice.self_deaf):
                            _ghost_since.setdefault((guild.id, m.id), now)
            for (guild_id, user_id), since in list(_ghost_since.items()):
                if now - since < GHOST_AFTER or (guild_id, user_id) in _ghosts:
                    continue
                guild = bot.get_guild(guild_id)
                member = guild.get_member(user_id) if guild else None
                if member is None or not member.voice or not member.voice.channel:
                    _ghost_since.pop((guild_id, user_id), None)
                    continue
                _ghosts.add((guild_id, user_id))
                role = discord.utils.get(guild.roles, name=GHOST_ROLE)
                if role is None:
                    try:
                        role = await guild.create_role(
                            name=GHOST_ROLE, colour=discord.Colour.light_grey(),
                            reason="GOGO: Voice Ghost")
                    except discord.HTTPException:
                        role = None
                if role and role not in member.roles:
                    try:
                        await member.add_roles(role, reason="GOGO: silent in voice too long")
                    except discord.HTTPException:
                        pass
                channel = _announce_channel(bot, guild)
                if channel:
                    line = await _ai_line(
                        bot, "You are GOGO, a funny member of HERMANOS Discord. "
                        "Write ONE short Darija (Latin script) line, different every "
                        "time, joking that this member has been muted/silent in voice "
                        "for hours and became a ghost. Use his name, add 👻. No quotes.",
                        member.display_name)
                    if not line:
                        line = _pick_line(guild_id, "ghost", GHOST_LINES,
                                          who=member.display_name)
                    try:
                        await channel.send(line, allowed_mentions=discord.AllowedMentions.none())
                    except discord.HTTPException:
                        pass
        except Exception as e:
            bot.log(f"[gogolife] ghost loop error: {e}")
        await asyncio.sleep(300)


# --------------------------------------------------------- 62 anniversaries
def record_event(bot, guild_id, user_id, kind):
    try:
        _conn(bot).execute(
            "INSERT OR IGNORE INTO gogo_events(guild, user, kind, day) VALUES(?,?,?,?)",
            (guild_id, user_id, kind, datetime.date.today().isoformat()))
        _conn(bot).commit()
    except Exception:
        pass


async def _anniversary_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            today = datetime.date.today()
            for guild in bot.guilds:
                channel = _announce_channel(bot, guild)
                if channel is None:
                    continue
                for member in guild.members:
                    if member.bot or member.joined_at is None:
                        continue
                    joined = member.joined_at.date()
                    days = (today - joined).days
                    kind = None
                    if days in (30, 100, 365):
                        kind = f"milestone{days}"
                    elif days >= 365 and joined.month == today.month \
                            and joined.day == today.day:
                        kind = "anniversary"
                    if not kind:
                        continue
                    conn = _conn(bot)
                    seen = conn.execute(
                        "SELECT 1 FROM gogo_celebrated WHERE guild=? AND user=?"
                        " AND kind=? AND year=?",
                        (guild.id, member.id, kind, today.year)).fetchone()
                    if seen:
                        continue
                    conn.execute(
                        "INSERT OR IGNORE INTO gogo_celebrated VALUES(?,?,?,?)",
                        (guild.id, member.id, kind, today.year))
                    conn.commit()
                    _gift_coins(bot, guild.id, member.id, ANNIVERSARY_GIFT)
                    if kind == "anniversary":
                        line = _pick_line(guild.id, "anniv", ANNIVERSARY_LINES,
                                          who=member.mention, gift=ANNIVERSARY_GIFT,
                                          years=f"{days // 365} sana")
                    else:
                        line = _pick_line(guild.id, "mile", MILESTONE_LINES,
                                          who=member.mention, gift=ANNIVERSARY_GIFT,
                                          days=days)
                    try:
                        await channel.send(line)
                    except discord.HTTPException:
                        pass
        except Exception as e:
            bot.log(f"[gogolife] anniversary error: {e}")
        await asyncio.sleep(6 * 3600)


# ------------------------------------------------------------------ 65 quiz
def _quiz_row(bot, guild_id):
    return _conn(bot).execute(
        "SELECT user, channel, question, answers, attempts, started"
        " FROM gogo_quiz WHERE guild=?", (guild_id,)).fetchone()


def _quiz_clear(bot, guild_id):
    _conn(bot).execute("DELETE FROM gogo_quiz WHERE guild=?", (guild_id,))
    _conn(bot).commit()


async def start_quiz(bot, guild, member=None):
    """Pick a member + a random channel, tag him, ask. Returns text or None."""
    row = _quiz_row(bot, guild.id)
    if row:
        if time.time() - (row[5] or 0) <= QUIZ_TIMEOUT:
            return None
        _quiz_clear(bot, guild.id)   # ignored question: never block the next one
    # adam: questions go ONLY in voice-channel chats, never text channels
    channels = [c for c in guild.voice_channels
                if c.permissions_for(guild.me).send_messages
                and "afk" not in c.name.casefold()
                and not any(w in c.name.casefold() for w in EXCLUDE_CHANNEL_WORDS)]
    if not channels:
        return None
    if member is None:
        rows = _conn(bot).execute(
            "SELECT user FROM gogo_bonds WHERE guild=? ORDER BY interactions DESC"
            " LIMIT 30", (guild.id,)).fetchall()
        candidates = [guild.get_member(r[0]) for r in rows]
        candidates = [m for m in candidates if m and not m.bot]
        if not candidates:
            candidates = [m for m in guild.members if not m.bot]
        if not candidates:
            return None
        member = random.choice(candidates)
    channel = random.choice(channels)
    question, answers = None, []
    raw = await _ai_line(
        bot, "Invent ONE fun general-knowledge question in Moroccan Darija "
        "(Latin script), easy-medium, with a short clear answer. Reply ONLY as "
        "JSON: {\"q\": \"question\", \"a\": [\"answer\", \"synonym\"]}",
        f"For member {member.display_name}, seed {random.randint(1, 999999)}")
    if raw:
        try:
            import json
            data = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
            question = str(data["q"]).strip()
            answers = [str(a).casefold().strip() for a in data["a"] if str(a).strip()]
        except Exception:
            question, answers = None, []
    if not question or not answers:
        question, answers = random.choice(QUESTIONS)
    intro = await _ai_line(
        bot, "You are GOGO, a playful member of HERMANOS Discord. Write ONE short "
        "Darija (Latin script) line calling this member out for a surprise "
        "question, teasing him a bit. Do NOT write the question itself. No quotes.",
        member.display_name)
    text = (f"{member.mention} {intro or 'wa sahbi, 3andi lik sou2al 😏'}\n"
            f"❓ **{question}**\nJawb hna, ana kay-tsannak 👀")
    try:
        await channel.send(text)
    except discord.HTTPException:
        return None
    conn = _conn(bot)
    conn.execute("INSERT OR REPLACE INTO gogo_quiz VALUES(?,?,?,?,?,0,?)",
                 (guild.id, member.id, channel.id, question,
                  "\n".join(answers), time.time()))
    conn.execute("INSERT OR REPLACE INTO gogo_quiz_day VALUES(?,?)",
                 (guild.id, datetime.date.today().isoformat()))
    conn.commit()
    return text


async def on_message(bot, message):
    """The quizzed member answering: judge, roast insults, persuade, finish."""
    try:
        if message.author.bot or not message.guild:
            return
        row = _quiz_row(bot, message.guild.id)
        if not row:
            return
        user_id, channel_id, question, answers, attempts, started = row
        if message.author.id != user_id or message.channel.id != channel_id:
            return
        if time.time() - started > QUIZ_TIMEOUT:
            _quiz_clear(bot, message.guild.id)
            await message.channel.send(
                f"{message.author.mention} fat l-wa9t 😴 L-jawab kan: **{answers.splitlines()[0]}**. "
                "Marra akhra jawb b zrba!")
            return
        text = (message.content or "").casefold()
        if any(w in text for w in INSULT_WORDS):
            line = await _ai_line(
                bot, "You are GOGO, a playful Discord member. The member insulted you "
                "instead of answering your quiz question. Roast him back in ONE short "
                "Darija (Latin script) line, funny not truly offensive, like 'mkalkh, "
                "ma3rftich l-jawab w khtarti tsabni?', and push him to answer. "
                "Different every time. No quotes.",
                f"{message.author.display_name} said: {message.content[:200]}")
            if not line:
                line = _pick_line(message.guild.id, "roast", ROAST_LINES,
                                  who=message.author.display_name)
            await message.reply(line)
            return
        accepted = [a for a in answers.split("\n") if a]
        # Whole-word match: plain substring would call "ma3rftch" a correct
        # answer to "ch7al men 9alb 3and l-octopus?" (answer "3").
        correct = any(re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", text)
                      for a in accepted)
        if not correct and getattr(bot, "ai_key", None):
            verdict = await _ai_line(
                bot, "Judge a quiz answer. Reply ONLY 'yes' if the answer is "
                "essentially correct (synonyms, spelling, Darija/French/English "
                "all count), else ONLY 'no'.",
                f"Question: {question}\nCorrect answers: {accepted}\n"
                f"Member answered: {message.content[:300]}")
            correct = bool(verdict and verdict.casefold().startswith("yes"))
        if correct:
            _quiz_clear(bot, message.guild.id)
            _gift_coins(bot, message.guild.id, user_id, QUIZ_REWARD)
            line = await _ai_line(
                bot, "You are GOGO, playful Discord member. The member answered your "
                "quiz question CORRECTLY. Congratulate him in ONE short Darija "
                "(Latin script) line, a bit surprised/proud. No quotes.",
                message.author.display_name)
            await message.reply(
                f"✅ {line or 'Sahih a sahbi! Ma kontch mtwa9a3ha mennek 😂'} "
                f"+{QUIZ_REWARD} coins 🪙")
            return
        attempts += 1
        if attempts >= QUIZ_MAX_ATTEMPTS:
            _quiz_clear(bot, message.guild.id)
            await message.reply(
                f"❌ Safya, salat l-mohawalat 😂 L-jawab الصحيح kan: "
                f"**{accepted[0]}**. Marra akhra rakaz aktar a {message.author.display_name}")
            return
        _conn(bot).execute("UPDATE gogo_quiz SET attempts=? WHERE guild=?",
                           (attempts, message.guild.id))
        _conn(bot).commit()
        line = await _ai_line(
            bot, "You are GOGO, playful Discord member running a quiz. The member's "
            "answer is WRONG. In ONE short Darija (Latin script) line: tease him, "
            "play with his mind, give a tiny hint without the answer, and persuade "
            "him to try again. Different every time. No quotes.",
            f"Question: {question}\nCorrect: {accepted[0]}\nHe answered: "
            f"{message.content[:200]}\nAttempt {attempts}/{QUIZ_MAX_ATTEMPTS}")
        if not line:
            line = _pick_line(message.guild.id, "persuade", PERSUADE_LINES,
                              who=message.author.display_name)
        await message.reply(line)
    except Exception as e:
        bot.log(f"[gogolife] quiz error: {e}")


async def _quiz_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            hour = datetime.datetime.now().hour
            today = datetime.date.today().isoformat()
            if 17 <= hour <= 22:
                for guild in bot.guilds:
                    if not _announce_channel(bot, guild):
                        continue
                    row = _conn(bot).execute(
                        "SELECT day FROM gogo_quiz_day WHERE guild=?",
                        (guild.id,)).fetchone()
                    if row and row[0] == today:
                        continue
                    if random.random() < 0.25:   # random moment in the evening
                        await start_quiz(bot, guild)
        except Exception as e:
            bot.log(f"[gogolife] quiz loop error: {e}")
        await asyncio.sleep(1800)


_loops_started = False


def register(bot):
    init_tables(bot.db.conn)
    # register() runs before bot.run(): no event loop yet, so the loops
    # start on the first on_ready, like freegames/deals do.
    original_on_ready = bot.on_ready

    async def on_ready():
        global _loops_started
        await original_on_ready()
        if not _loops_started:
            _loops_started = True
            asyncio.create_task(_ghost_loop(bot))
            asyncio.create_task(_anniversary_loop(bot))
            asyncio.create_task(_quiz_loop(bot))

    bot.on_ready = on_ready

    @bot.tree.command(name="gogo-quiz",
                      description="GOGO asks a random member a surprise question now (Manage Server)")
    @app_commands.describe(member="Who to ask (empty = random active member)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def gogo_quiz(interaction: discord.Interaction, member: discord.Member = None):
        await interaction.response.defer(ephemeral=True)
        text = await start_quiz(bot, interaction.guild, member)
        if text:
            await interaction.followup.send(
                "🎤 Safya, GOGO sawwal w ghadi y-b9a yl3ab lih 3la 3a9lo 7ta y-jawb 😏",
                ephemeral=True)
        else:
            await interaction.followup.send(
                "⚠️ Kayn deja sou2al khdam, wla ma l9itch channel/member. Tsanna y-sali.",
                ephemeral=True)

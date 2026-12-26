"""HERMANOS RPG (idea 78): the server becomes an RPG world.

Every text channel is a zone (forest / cave / city / dungeon / volcano,
picked from the channel name). Monsters spawn in zones, members fight
them together with buttons, earn loot coins + RPG XP, level up, buy
weapons / armor / potions, die and respawn. A weekly boss with huge HP
needs the whole server. /rpg shows your hero.

  /rpg                 your hero card (HP, level, weapon, armor, potions)
  /rpg-hunt            find / spawn a monster in this channel's zone
  /rpg-attack          attack the monster here (buttons do the same)
  /rpg-shop            buy weapon / armor / potion with coins
  /rpg-top             RPG leaderboard
  /rpg-boss            (Manage Server) summon the weekly boss here
"""
import asyncio
import hashlib
import random
import time

import discord
from discord import app_commands

ZONES = {
    "forest":  ("🌲 Forest", [("🐺 Wolf", 60, 8), ("🐗 Boar", 80, 10),
                              ("🕷️ Spider", 50, 12), ("🦉 Owl Beast", 70, 11)]),
    "cave":    ("🕳️ Cave", [("🦇 Bat Swarm", 55, 9), ("👹 Goblin", 90, 12),
                            ("🐍 Cave Serpent", 110, 14), ("💀 Skeleton", 100, 13)]),
    "city":    ("🏙️ City", [("🥷 Thief", 85, 13), ("🤖 Rogue Bot", 120, 15),
                            ("🐀 Sewer Rat King", 95, 12), ("👺 Street Demon", 130, 16)]),
    "dungeon": ("🏰 Dungeon", [("🧌 Troll", 160, 18), ("🧟 Zombie Knight", 150, 17),
                               ("👻 Wraith", 140, 20), ("🐉 Young Dragon", 220, 24)]),
    "volcano": ("🌋 Volcano", [("🔥 Fire Imp", 130, 20), ("🌋 Lava Golem", 240, 22),
                               ("🦂 Magma Scorpion", 170, 21), ("👿 Inferno Demon", 260, 26)]),
}
BOSSES = [("🐲 HERMANOS DRAGON", 3000, 30), ("👑 DEMON KING", 3500, 34),
          ("🌋 VOLCANO TITAN", 4000, 32), ("💀 DEATH ITSELF", 4500, 38)]
WEAPONS = [(0, "👊 Fists", 5), (500, "🗡️ Dagger", 12), (1500, "⚔️ Sword", 22),
           (4000, "🪓 War Axe", 35), (10000, "🔥 Flame Blade", 55),
           (25000, "👑 HERMANOS Blade", 85)]
ARMORS = [(0, "👕 Clothes", 0), (500, "🧥 Leather", 4), (1500, "🛡️ Chainmail", 9),
          (4000, "⚙️ Steel Armor", 16), (10000, "🐉 Dragon Scale", 26),
          (25000, "👑 HERMANOS Armor", 40)]
POTION_PRICE, POTION_HEAL = 150, 60
SPAWN_EVERY = 2 * 3600         # auto monster roughly every 2 hours
MONSTER_TIMEOUT = 3600         # monster leaves after 1 hour unfought
_views = {}                    # (guild, channel) -> FightView


def init_tables(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS rpg_players("
                 "guild INTEGER, user INTEGER, hp INTEGER DEFAULT 100,"
                 " level INTEGER DEFAULT 1, xp INTEGER DEFAULT 0,"
                 " weapon INTEGER DEFAULT 0, armor INTEGER DEFAULT 0,"
                 " potions INTEGER DEFAULT 1, kills INTEGER DEFAULT 0,"
                 " deaths INTEGER DEFAULT 0, PRIMARY KEY(guild, user))")
    conn.execute("CREATE TABLE IF NOT EXISTS rpg_monsters("
                 "guild INTEGER, channel INTEGER, name TEXT, hp INTEGER,"
                 " maxhp INTEGER, atk INTEGER, level INTEGER, boss INTEGER DEFAULT 0,"
                 " spawned REAL, PRIMARY KEY(guild, channel))")
    conn.execute("CREATE TABLE IF NOT EXISTS rpg_quests("
                 "guild INTEGER, user INTEGER, day TEXT, kind TEXT,"
                 " target INTEGER, progress INTEGER DEFAULT 0,"
                 " reward INTEGER, claimed INTEGER DEFAULT 0,"
                 " PRIMARY KEY(guild, user, day, kind))")
    conn.execute("CREATE TABLE IF NOT EXISTS rpg_damage("
                 "guild INTEGER, channel INTEGER, user INTEGER, damage INTEGER,"
                 " PRIMARY KEY(guild, channel, user))")
    conn.commit()


def _conn(bot):
    return bot.db.conn


def zone_of(channel):
    names = list(ZONES)
    digest = hashlib.md5(channel.name.casefold().encode()).hexdigest()
    return names[int(digest[:4], 16) % len(names)]


def player(bot, guild_id, user_id):
    conn = _conn(bot)
    row = conn.execute(
        "SELECT hp, level, xp, weapon, armor, potions, kills, deaths"
        " FROM rpg_players WHERE guild=? AND user=?", (guild_id, user_id)).fetchone()
    if row is None:
        conn.execute("INSERT OR IGNORE INTO rpg_players(guild, user) VALUES(?,?)",
                     (guild_id, user_id))
        conn.commit()
        row = (100, 1, 0, 0, 0, 1, 0, 0)
    keys = ("hp", "level", "xp", "weapon", "armor", "potions", "kills", "deaths")
    return dict(zip(keys, row))


def max_hp(p):
    return 100 + (p["level"] - 1) * 20


def xp_needed(level):
    return level * 100


def _save_player(bot, guild_id, user_id, p):
    conn = _conn(bot)
    conn.execute(
        "INSERT INTO rpg_players VALUES(?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(guild, user) DO UPDATE SET hp=excluded.hp,"
        " level=excluded.level, xp=excluded.xp, weapon=excluded.weapon,"
        " armor=excluded.armor, potions=excluded.potions,"
        " kills=excluded.kills, deaths=excluded.deaths",
        (guild_id, user_id, p["hp"], p["level"], p["xp"], p["weapon"],
         p["armor"], p["potions"], p["kills"], p["deaths"]))
    conn.commit()


def _coins(bot, guild_id, user_id, delta):
    try:
        import extras
        conn = _conn(bot)
        balance, _, _ = extras._row(conn, guild_id, user_id)
        if delta < 0 and balance < -delta:
            return None
        extras._save(conn, guild_id, user_id, balance=balance + delta)
        return balance + delta
    except Exception:
        return None


def monster(bot, guild_id, channel_id):
    row = _conn(bot).execute(
        "SELECT name, hp, maxhp, atk, level, boss, spawned FROM rpg_monsters"
        " WHERE guild=? AND channel=?", (guild_id, channel_id)).fetchone()
    if row is None:
        return None
    keys = ("name", "hp", "maxhp", "atk", "level", "boss", "spawned")
    m = dict(zip(keys, row))
    if time.time() - (m["spawned"] or 0) > MONSTER_TIMEOUT and not m["boss"]:
        _clear_monster(bot, guild_id, channel_id)
        return None
    return m


def _clear_monster(bot, guild_id, channel_id):
    conn = _conn(bot)
    conn.execute("DELETE FROM rpg_monsters WHERE guild=? AND channel=?",
                 (guild_id, channel_id))
    conn.execute("DELETE FROM rpg_damage WHERE guild=? AND channel=?",
                 (guild_id, channel_id))
    conn.commit()
    _views.pop((guild_id, channel_id), None)


def _hp_bar(hp, maxhp, width=14):
    filled = max(0, min(width, round(width * hp / max(1, maxhp))))
    return "█" * filled + "░" * (width - filled)


def monster_embed(guild, channel, m):
    zone_name = ZONES[zone_of(channel)][0]
    emb = discord.Embed(
        title=f"{'👑 BOSS ' if m['boss'] else ''}{m['name']}  ·  Lv {m['level']}",
        description=(f"Zone: **{zone_name}**\n"
                     f"HP `{_hp_bar(m['hp'], m['maxhp'])}` {m['hp']}/{m['maxhp']}\n"
                     f"Attack: **{m['atk']}**\n\n"
                     "Press ⚔️ Attack to fight together! Loot is split by damage."),
        colour=discord.Colour.red() if m["boss"] else discord.Colour.orange())
    return emb


async def spawn_monster(bot, guild, channel, boss=False):
    existing = monster(bot, guild.id, channel.id)
    if existing:
        return existing, False
    if boss:
        name, hp, atk = random.choice(BOSSES)
        level = 20
    else:
        zone = zone_of(channel)
        name, hp, atk = random.choice(ZONES[zone][1])
        level = max(1, hp // 40)
        hp = int(hp * random.uniform(0.9, 1.3))
    conn = _conn(bot)
    conn.execute("INSERT OR REPLACE INTO rpg_monsters VALUES(?,?,?,?,?,?,?,?,?)",
                 (guild.id, channel.id, name, hp, hp, atk, level,
                  1 if boss else 0, time.time()))
    conn.execute("DELETE FROM rpg_damage WHERE guild=? AND channel=?",
                 (guild.id, channel.id))
    conn.commit()
    return monster(bot, guild.id, channel.id), True


async def post_monster(bot, guild, channel, m, intro=None):
    view = FightView(bot, guild.id, channel.id)
    _views[(guild.id, channel.id)] = view
    text = intro or f"⚠️ **{m['name']}** appeared in {channel.mention}!"
    return await channel.send(text, embed=monster_embed(guild, channel, m), view=view)


async def attack(bot, guild, channel, member):
    """One attack. Returns (text, monster_or_None)."""
    m = monster(bot, guild.id, channel.id)
    if m is None:
        return "Ma kayn ta monster hna daba. Dir `/rpg-hunt` bach t-9alab 3lih.", None
    p = player(bot, guild.id, member.id)
    if p["hp"] <= 0:
        p["hp"] = max_hp(p) // 2
        _save_player(bot, guild.id, member.id, p)
        return (f"💀 {member.mention} rja3 l hayat b nos HP. "
                "Chrab potion wla tsanna chwia."), m
    weapon_atk = WEAPONS[p["weapon"]][2]
    damage = weapon_atk + p["level"] * 2 + random.randint(0, 10)
    crit = random.random() < 0.15
    if crit:
        damage = int(damage * 1.8)
    m["hp"] -= damage
    conn = _conn(bot)
    conn.execute(
        "INSERT INTO rpg_damage VALUES(?,?,?,?) ON CONFLICT(guild, channel, user)"
        " DO UPDATE SET damage=damage+excluded.damage",
        (guild.id, channel.id, member.id, damage))
    quest_progress(bot, guild.id, member.id, "damage", damage)
    if m["boss"] or m["level"] >= 5:
        quest_progress(bot, guild.id, member.id, "boss_hit")
    lines = [f"⚔️ {member.mention} dar **{damage}** damage"
             + (" 💥 CRITICAL!" if crit else "")
             + f" l {m['name']} ({max(0, m['hp'])}/{m['maxhp']} HP)"]
    if m["hp"] <= 0:
        loot_total = (m["maxhp"] // 2) + m["level"] * 30
        if m["boss"]:
            loot_total *= 5
        xp_total = m["level"] * 25 + (200 if m["boss"] else 0)
        rows = conn.execute(
            "SELECT user, damage FROM rpg_damage WHERE guild=? AND channel=?"
            " ORDER BY damage DESC", (guild.id, channel.id)).fetchall()
        total_damage = sum(d for _, d in rows) or 1
        lines.append(f"\n🏆 **{m['name']} mat!** Loot: {loot_total} coins + {xp_total} XP")
        for uid, dealt in rows:
            share = dealt / total_damage
            coins = max(1, int(loot_total * share))
            xp = max(1, int(xp_total * share))
            _coins(bot, guild.id, uid, coins)
            fighter = player(bot, guild.id, uid)
            fighter["xp"] += xp
            fighter["kills"] += 1
            quest_progress(bot, guild.id, uid, "kills")
            leveled = False
            while fighter["xp"] >= xp_needed(fighter["level"]):
                fighter["xp"] -= xp_needed(fighter["level"])
                fighter["level"] += 1
                fighter["hp"] = max_hp(fighter)
                leveled = True
            _save_player(bot, guild.id, uid, fighter)
            who = guild.get_member(uid)
            lines.append(f"• {who.mention if who else uid}: +{coins} 🪙 +{xp} XP"
                         + (f" ⬆️ **Level {fighter['level']}!**" if leveled else ""))
        _clear_monster(bot, guild.id, channel.id)
        return "\n".join(lines), None
    conn.execute("UPDATE rpg_monsters SET hp=? WHERE guild=? AND channel=?",
                 (m["hp"], guild.id, channel.id))
    conn.commit()
    # monster hits back
    armor_def = ARMORS[p["armor"]][2]
    taken = max(1, m["atk"] + random.randint(-3, 5) - armor_def)
    p["hp"] -= taken
    if p["hp"] <= 0:
        p["hp"] = 0
        p["deaths"] += 1
        lost = min(200, m["level"] * 20)
        _coins(bot, guild.id, member.id, -lost)
        _save_player(bot, guild.id, member.id, p)
        lines.append(f"💀 {m['name']} 9tal {member.mention}! Khsar {lost} coins. "
                     "Ghadi y-rja3 b nos HP.")
    else:
        _save_player(bot, guild.id, member.id, p)
        lines.append(f"🩸 {m['name']} radd b **{taken}** damage "
                     f"({member.display_name}: {p['hp']}/{max_hp(p)} HP)")
    return "\n".join(lines), m


QUESTS = [  # (kind, label, target, reward coins)
    ("kills", "9tal {n} monsters", 3, 400),
    ("damage", "Dir {n} damage total", 300, 350),
    ("boss_hit", "Darab boss wla monster Lv5+", 1, 500),
    ("potion", "Chrab potion w kamal l-ma3raka", 1, 200),
]


def _today():
    import datetime
    return datetime.date.today().isoformat()


def quests(bot, guild_id, user_id):
    """Today's 3 quests for a member, created on first look."""
    conn = _conn(bot)
    day = _today()
    rows = conn.execute(
        "SELECT kind, target, progress, reward, claimed FROM rpg_quests"
        " WHERE guild=? AND user=? AND day=?", (guild_id, user_id, day)).fetchall()
    if not rows:
        seed = hash((guild_id, user_id, day)) & 0xFFFFFFFF
        rng = random.Random(seed)
        for kind, _label, target, reward in rng.sample(QUESTS, 3):
            conn.execute("INSERT OR IGNORE INTO rpg_quests VALUES(?,?,?,?,?,0,?,0)",
                         (guild_id, user_id, day, kind, target, reward))
        conn.commit()
        rows = conn.execute(
            "SELECT kind, target, progress, reward, claimed FROM rpg_quests"
            " WHERE guild=? AND user=? AND day=?",
            (guild_id, user_id, day)).fetchall()
    labels = {k: label for k, label, _t, _r in QUESTS}
    return [{"kind": k, "label": labels[k].format(n=target), "target": target,
             "progress": progress, "reward": reward, "claimed": bool(claimed)}
            for k, target, progress, reward, claimed in rows]


def quest_progress(bot, guild_id, user_id, kind, amount=1):
    try:
        quests(bot, guild_id, user_id)  # make sure today's rows exist
        conn = _conn(bot)
        conn.execute(
            "UPDATE rpg_quests SET progress=MIN(target, progress+?)"
            " WHERE guild=? AND user=? AND day=? AND kind=? AND claimed=0",
            (amount, guild_id, user_id, _today(), kind))
        conn.commit()
    except Exception:
        pass


class FightView(discord.ui.View):
    def __init__(self, bot, guild_id, channel_id):
        super().__init__(timeout=MONSTER_TIMEOUT)
        self.bot, self.guild_id, self.channel_id = bot, guild_id, channel_id

    async def _refresh(self, interaction, text, m):
        if m is None:
            await interaction.response.edit_message(content=text, embed=None, view=None)
        else:
            await interaction.response.edit_message(
                content=text,
                embed=monster_embed(interaction.guild, interaction.channel, m),
                view=self)

    @discord.ui.button(label="Attack", emoji="⚔️", style=discord.ButtonStyle.danger)
    async def attack_button(self, interaction, button):
        text, m = await attack(self.bot, interaction.guild,
                               interaction.channel, interaction.user)
        await self._refresh(interaction, text, m)

    @discord.ui.button(label="Potion", emoji="🧪", style=discord.ButtonStyle.success)
    async def potion_button(self, interaction, button):
        bot, guild, member = self.bot, interaction.guild, interaction.user
        p = player(bot, guild.id, member.id)
        if p["potions"] <= 0:
            await interaction.response.send_message(
                "🧪 Ma 3andek ta potion. Chriha b `/rpg-shop`.", ephemeral=True)
            return
        p["potions"] -= 1
        quest_progress(bot, guild.id, member.id, "potion")
        p["hp"] = min(max_hp(p), p["hp"] + POTION_HEAL)
        _save_player(bot, guild.id, member.id, p)
        m = monster(bot, guild.id, interaction.channel.id)
        await self._refresh(
            interaction,
            f"🧪 {member.mention} chrab potion: {p['hp']}/{max_hp(p)} HP "
            f"({p['potions']} ba9yin)", m)

    @discord.ui.button(label="Flee", emoji="🏃", style=discord.ButtonStyle.secondary)
    async def flee_button(self, interaction, button):
        await interaction.response.send_message(
            f"🏃 {interaction.user.mention} hrab men l-ma3raka 😂", ephemeral=False)


async def _spawn_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            for guild in bot.guilds:
                cfg = bot.gcfg(guild).get("gogo_member") or {}
                channels = [c for c in guild.text_channels
                            if c.permissions_for(guild.me).send_messages
                            and not any(w in c.name.casefold() for w in
                                        ("log", "mod", "staff", "ticket", "welcome",
                                         "rules", "announce", "stats"))]
                if not channels:
                    continue
                channel = random.choice(channels)
                if monster(bot, guild.id, channel.id):
                    continue
                m, fresh = await spawn_monster(bot, guild, channel)
                if fresh:
                    await post_monster(bot, guild, channel, m)
        except Exception as e:
            bot.log(f"[rpg] spawn loop error: {e}")
        await asyncio.sleep(SPAWN_EVERY)


_loops_started = False


def register(bot):
    init_tables(bot.db.conn)
    original_on_ready = bot.on_ready

    async def on_ready():
        global _loops_started
        await original_on_ready()
        if not _loops_started:
            _loops_started = True
            asyncio.create_task(_spawn_loop(bot))

    bot.on_ready = on_ready

    @bot.tree.command(name="rpg", description="Your HERMANOS RPG hero card")
    async def rpg_card(interaction: discord.Interaction, member: discord.Member = None):
        member = member or interaction.user
        p = player(bot, interaction.guild.id, member.id)
        emb = discord.Embed(
            title=f"🗺️ {member.display_name} · RPG Level {p['level']}",
            colour=discord.Colour.purple())
        emb.set_thumbnail(url=member.display_avatar.url)
        emb.add_field(name="❤️ HP",
                      value=f"`{_hp_bar(p['hp'], max_hp(p))}` {p['hp']}/{max_hp(p)}",
                      inline=False)
        emb.add_field(name="⭐ XP", value=f"{p['xp']}/{xp_needed(p['level'])}")
        emb.add_field(name="⚔️ Weapon", value=f"{WEAPONS[p['weapon']][1]} (+{WEAPONS[p['weapon']][2]})")
        emb.add_field(name="🛡️ Armor", value=f"{ARMORS[p['armor']][1]} (+{ARMORS[p['armor']][2]})")
        emb.add_field(name="🧪 Potions", value=str(p["potions"]))
        emb.add_field(name="🏆 Kills", value=str(p["kills"]))
        emb.add_field(name="💀 Deaths", value=str(p["deaths"]))
        zone = ZONES[zone_of(interaction.channel)][0] \
            if isinstance(interaction.channel, discord.TextChannel) else "—"
        emb.set_footer(text=f"This channel's zone: {zone} · /rpg-hunt to fight")
        await interaction.response.send_message(embed=emb)

    @bot.tree.command(name="rpg-hunt",
                      description="Find or spawn a monster in this channel's zone")
    async def rpg_hunt(interaction: discord.Interaction):
        guild, channel = interaction.guild, interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "🗺️ Hunt ghir f text channels a sahbi.", ephemeral=True)
            return
        m, fresh = await spawn_monster(bot, guild, channel)
        view = FightView(bot, guild.id, channel.id)
        _views[(guild.id, channel.id)] = view
        intro = (f"🔍 {interaction.user.mention} 9alab f {ZONES[zone_of(channel)][0]}"
                 + (" w l9a monster!" if fresh else "... monster deja kayn hna!"))
        await interaction.response.send_message(
            intro, embed=monster_embed(guild, channel, m), view=view)

    @bot.tree.command(name="rpg-attack",
                      description="Attack the monster in this channel")
    async def rpg_attack(interaction: discord.Interaction):
        text, m = await attack(bot, interaction.guild, interaction.channel,
                               interaction.user)
        if m is None:
            await interaction.response.send_message(text)
        else:
            view = FightView(bot, interaction.guild.id, interaction.channel.id)
            await interaction.response.send_message(
                text, embed=monster_embed(interaction.guild, interaction.channel, m),
                view=view)

    @bot.tree.command(name="rpg-shop",
                      description="Buy weapon, armor or potion with coins")
    @app_commands.describe(item="What to buy")
    @app_commands.choices(item=[
        app_commands.Choice(name="⚔️ Next weapon", value="weapon"),
        app_commands.Choice(name="🛡️ Next armor", value="armor"),
        app_commands.Choice(name="🧪 Potion (150 coins)", value="potion")])
    async def rpg_shop(interaction: discord.Interaction,
                       item: app_commands.Choice[str]):
        guild, member = interaction.guild, interaction.user
        p = player(bot, guild.id, member.id)
        if item.value == "potion":
            if _coins(bot, guild.id, member.id, -POTION_PRICE) is None:
                await interaction.response.send_message(
                    f"🪙 Ma 3andekch {POTION_PRICE} coins.", ephemeral=True)
                return
            p["potions"] += 1
            _save_player(bot, guild.id, member.id, p)
            await interaction.response.send_message(
                f"🧪 {member.mention} chra potion ({p['potions']} 3ando daba)")
            return
        table = WEAPONS if item.value == "weapon" else ARMORS
        current = p[item.value]
        if current + 1 >= len(table):
            await interaction.response.send_message(
                "👑 3andek a7san haja deja, ma kayn ma a7san.", ephemeral=True)
            return
        price, name, stat = table[current + 1]
        if _coins(bot, guild.id, member.id, -price) is None:
            await interaction.response.send_message(
                f"🪙 {name} b {price} coins, ma 3andekch kafya.", ephemeral=True)
            return
        p[item.value] = current + 1
        _save_player(bot, guild.id, member.id, p)
        await interaction.response.send_message(
            f"🎉 {member.mention} chra **{name}** (+{stat}) b {price} coins!")

    @bot.tree.command(name="rpg-top", description="HERMANOS RPG leaderboard")
    async def rpg_top(interaction: discord.Interaction):
        rows = _conn(bot).execute(
            "SELECT user, level, kills FROM rpg_players WHERE guild=?"
            " ORDER BY level DESC, kills DESC LIMIT 10",
            (interaction.guild.id,)).fetchall()
        if not rows:
            await interaction.response.send_message(
                "🗺️ Ba9i ta wahed ma bda RPG. Dir `/rpg-hunt`!")
            return
        lines = []
        for i, (uid, level, kills) in enumerate(rows, 1):
            m = interaction.guild.get_member(uid)
            lines.append(f"{i}. {m.display_name if m else uid} — Lv {level}, {kills} kills")
        emb = discord.Embed(title="🏆 HERMANOS RPG Top",
                            description="\n".join(lines),
                            colour=discord.Colour.gold())
        await interaction.response.send_message(embed=emb)

    @bot.tree.command(name="rpg-quests",
                      description="Your daily RPG quests and rewards")
    async def rpg_quests(interaction: discord.Interaction):
        guild, member = interaction.guild, interaction.user
        today_quests = quests(bot, guild.id, member.id)
        lines, claimable = [], 0
        for q in today_quests:
            done = q["progress"] >= q["target"]
            if done and not q["claimed"]:
                claimable += q["reward"]
                _coins(bot, guild.id, member.id, q["reward"])
                _conn(bot).execute(
                    "UPDATE rpg_quests SET claimed=1 WHERE guild=? AND user=?"
                    " AND day=? AND kind=?",
                    (guild.id, member.id, _today(), q["kind"]))
                _conn(bot).commit()
                q["claimed"] = True
            mark = "✅" if q["claimed"] else ("🎁" if done else "⬜")
            lines.append(f"{mark} {q['label']} — {q['progress']}/{q['target']}"
                         f" · {q['reward']} 🪙")
        emb = discord.Embed(
            title=f"📜 Daily quests · {member.display_name}",
            description=chr(10).join(lines)
            + ((chr(10) * 2 + f"🎉 Khditi **{claimable} coins** daba!") if claimable
               else (chr(10) * 2 + "Kamal quests w rja3 hna bach t-akhod rewards.")),
            colour=discord.Colour.green())
        await interaction.response.send_message(embed=emb)

    @bot.tree.command(name="rpg-boss",
                      description="Summon the weekly boss in this channel (Manage Server)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def rpg_boss(interaction: discord.Interaction):
        guild, channel = interaction.guild, interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "👑 Boss ghir f text channels.", ephemeral=True)
            return
        if monster(bot, guild.id, channel.id):
            await interaction.response.send_message(
                "⚠️ Kayn deja monster hna, 9atloh l-awwal.", ephemeral=True)
            return
        m, _ = await spawn_monster(bot, guild, channel, boss=True)
        view = FightView(bot, guild.id, channel.id)
        await interaction.response.send_message(
            f"🚨 @here **BOSS {m['name']}** dkhal {channel.mention}! "
            "Kolchi y-7arb, loot kbira l li y-darbo aktar!",
            embed=monster_embed(guild, channel, m), view=view,
            allowed_mentions=discord.AllowedMentions(everyone=True))

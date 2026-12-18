"""Adhkar + adhan + Quran (adam 2026-12-15).

  /adhkar setup #channel   (Manage Server) GOGO posts there forever:
                           adhan text at every prayer (Fajr, Dhuhr, Asr,
                           Maghrib, Isha), morning adhkar after Fajr,
                           evening adhkar after Asr, and a Quran ayah
                           with every adhan. Times: Casablanca (Morocco).
  /adhkar off              stop
  /adhkar now              post one right now (test)

Text only, in the channel adam chooses. Sent marks are kept in config so
a restart never double-posts the same prayer.
"""
import asyncio
import datetime
import random
from typing import Optional

import discord
from discord import app_commands

LAT, LON, METHOD = 33.5731, -7.5898, 21      # Casablanca, Morocco (Habous)
PRAYERS = [("Fajr", "الفجر"), ("Dhuhr", "الظهر"), ("Asr", "العصر"),
           ("Maghrib", "المغرب"), ("Isha", "العشاء")]

ADHAN = ("الله أكبر، الله أكبر\nالله أكبر، الله أكبر\n"
         "أشهد أن لا إله إلا الله\nأشهد أن لا إله إلا الله\n"
         "أشهد أن محمداً رسول الله\nأشهد أن محمداً رسول الله\n"
         "حي على الصلاة\nحي على الصلاة\nحي على الفلاح\nحي على الفلاح\n"
         "{extra}"
         "الله أكبر، الله أكبر\nلا إله إلا الله")

MORNING = [
    "أصبحنا وأصبح الملك لله، والحمد لله، لا إله إلا الله وحده لا شريك له، له الملك وله الحمد وهو على كل شيء قدير.",
    "اللهم بك أصبحنا وبك أمسينا وبك نحيا وبك نموت وإليك النشور.",
    "سبحان الله وبحمده (100 مرة) — حُطت خطاياه وإن كانت مثل زبد البحر.",
    "رضيت بالله رباً، وبالإسلام ديناً، وبمحمد صلى الله عليه وسلم نبياً.",
    "اللهم إني أسألك علماً نافعاً، ورزقاً طيباً، وعملاً متقبلاً.",
    "بسم الله الذي لا يضر مع اسمه شيء في الأرض ولا في السماء وهو السميع العليم (3 مرات).",
    "أعوذ بكلمات الله التامات من شر ما خلق (3 مرات).",
    "اللهم عافني في بدني، اللهم عافني في سمعي، اللهم عافني في بصري، لا إله إلا أنت.",
]
EVENING = [
    "أمسينا وأمسى الملك لله، والحمد لله، لا إله إلا الله وحده لا شريك له، له الملك وله الحمد وهو على كل شيء قدير.",
    "اللهم بك أمسينا وبك أصبحنا وبك نحيا وبك نموت وإليك المصير.",
    "أعوذ بكلمات الله التامات من شر ما خلق (3 مرات).",
    "بسم الله الذي لا يضر مع اسمه شيء في الأرض ولا في السماء وهو السميع العليم (3 مرات).",
    "رضيت بالله رباً، وبالإسلام ديناً، وبمحمد صلى الله عليه وسلم نبياً.",
    "سبحان الله وبحمده (100 مرة).",
    "اللهم إني أمسيت أشهدك وأشهد حملة عرشك وملائكتك وجميع خلقك أنك أنت الله لا إله إلا أنت وحدك لا شريك لك، وأن محمداً عبدك ورسولك.",
    "حسبي الله لا إله إلا هو، عليه توكلت وهو رب العرش العظيم (7 مرات).",
]
AFTER_PRAYER = [
    "أستغفر الله (3 مرات)، اللهم أنت السلام ومنك السلام تباركت يا ذا الجلال والإكرام.",
    "سبحان الله (33)، الحمد لله (33)، الله أكبر (33)، لا إله إلا الله وحده لا شريك له، له الملك وله الحمد وهو على كل شيء قدير.",
    "اللهم لا مانع لما أعطيت، ولا معطي لما منعت، ولا ينفع ذا الجد منك الجد.",
    "اللهم أعني على ذكرك وشكرك وحسن عبادتك.",
]
AYAT = [
    "﴿إِنَّ مَعَ الْعُسْرِ يُسْرًا﴾ — الشرح 6",
    "﴿وَقُل رَّبِّ زِدْنِي عِلْمًا﴾ — طه 114",
    "﴿فَإِنَّ اللَّهَ مَعَ الصَّابِرِينَ﴾ — البقرة 153",
    "﴿وَمَن يَتَّقِ اللَّهَ يَجْعَل لَّهُ مَخْرَجًا﴾ — الطلاق 2",
    "﴿أَلَا بِذِكْرِ اللَّهِ تَطْمَئِنُّ الْقُلُوبُ﴾ — الرعد 28",
    "﴿إِنَّ اللَّهَ لَا يُضِيعُ أَجْرَ الْمُحْسِنِينَ﴾ — التوبة 120",
    "﴿وَقَالَ رَبُّكُمُ ادْعُونِي أَسْتَجِبْ لَكُمْ﴾ — غافر 60",
    "﴿لَا يُكَلِّفُ اللَّهُ نَفْسًا إِلَّا وُسْعَهَا﴾ — البقرة 286",
    "﴿وَهُوَ مَعَكُمْ أَيْنَ مَا كُنتُمْ﴾ — الحديد 4",
    "﴿فَاذْكُرُونِي أَذْكُرْكُمْ وَاشْكُرُوا لِي وَلَا تَكْفُرُونِ﴾ — البقرة 152",
]


def _now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Africa/Casablanca"))
    except Exception:
        return datetime.datetime.now()


def _embed(prayer_en, prayer_ar, when):
    extra = "الصلاة خير من النوم\nالصلاة خير من النوم\n" if prayer_en == "Fajr" else ""
    emb = discord.Embed(title=f"🕌 أذان {prayer_ar} — {when}",
                        description=ADHAN.format(extra=extra), color=0x1B7A43)
    if prayer_en == "Fajr":
        adhkar = random.sample(MORNING, 3)
        emb.add_field(name="🌅 أذكار الصباح", value="\n\n".join(adhkar), inline=False)
    elif prayer_en in ("Asr", "Maghrib"):
        adhkar = random.sample(EVENING, 3)
        emb.add_field(name="🌇 أذكار المساء", value="\n\n".join(adhkar), inline=False)
    else:
        emb.add_field(name="🤲 أذكار بعد الصلاة",
                      value=random.choice(AFTER_PRAYER), inline=False)
    emb.add_field(name="📖 آية من القرآن", value=random.choice(AYAT), inline=False)
    emb.set_footer(text="Casablanca • GOGO 🕌")
    return emb


async def _post(bot, guild, prayer_en, prayer_ar, when):
    cfg = bot.gcfg(guild).get("adhkar") or {}
    channel = guild.get_channel(cfg.get("channel_id") or 0)
    if channel is None:
        return False
    try:
        await channel.send(embed=_embed(prayer_en, prayer_ar, when))
        return True
    except discord.HTTPException as e:
        bot.log(f"[adhkar] post failed in {guild.name}: {e}")
        return False


def _due(now, when):
    """Prayer is due at its minute, and for 15 minutes after: a restart or
    an API hiccup during the exact minute must not lose that adhan."""
    try:
        h, m = map(int, str(when)[:5].split(":"))
    except (ValueError, AttributeError):
        return False
    start = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return 0 <= (now - start).total_seconds() < 15 * 60


async def _loop(bot):
    await bot.wait_until_ready()
    import prayer as prayer_mod
    while not bot.is_closed():
        try:
            now = _now()
            data = None
            for guild in bot.guilds:
                cfg = bot.gcfg(guild).get("adhkar") or {}
                if not cfg.get("channel_id"):
                    continue
                if data is None:
                    data = await asyncio.to_thread(
                        prayer_mod.fetch, LAT, LON, METHOD)
                sent = cfg.setdefault("sent", {})
                for en, ar in PRAYERS:
                    when = str(data["timings"][en])[:5]
                    key = f"{now.date()} {en}"
                    if _due(now, when) and key not in sent:
                        if await _post(bot, guild, en, ar, when):
                            sent[key] = True
                            for old in [k for k in sent
                                        if not k.startswith(str(now.date()))]:
                                del sent[old]
                            bot.persist()
                            bot.log(f"[adhkar] {en} posted in {guild.name}")
        except Exception as e:
            bot.log(f"[adhkar] loop error: {e}")
        await asyncio.sleep(30)


def register(bot):
    group = app_commands.Group(name="adhkar", description="Adhan, adhkar and Quran in your channel")

    @group.command(name="setup", description="GOGO posts adhan + adhkar + Quran here forever")
    @app_commands.describe(channel="Channel for adhan and adhkar")
    @app_commands.default_permissions(manage_guild=True)
    async def setup(inter: discord.Interaction, channel: discord.TextChannel):
        if inter.guild is None or not inter.user.guild_permissions.manage_guild:
            await inter.response.send_message("Manage Server permission required.", ephemeral=True)
            return
        cfg = bot.config.setdefault(str(inter.guild.id), {})
        cfg["adhkar"] = {"channel_id": channel.id,
                         "sent": (cfg.get("adhkar") or {}).get("sent") or {}}
        bot.persist()
        await inter.response.send_message(
            f"🕌 Safya! GOGO ghadi y-ktab **adhan** f {channel.mention} f kol sala "
            "(Fajr, Dhuhr, Asr, Maghrib, Isha b wa9t Casablanca), **adhkar sabah** "
            "b3d Fajr, **adhkar l-masa2** b3d Asr/Maghrib, w **aya men Quran** m3a "
            "kol adhan. Dima, bla ma t-3awd t-dir commande. "
            "Bach t-wa9af: `/adhkar off`", ephemeral=True)
        await _post(bot, inter.guild, "Dhuhr", "الظهر", _now().strftime("%H:%M"))

    @group.command(name="off", description="Stop adhan and adhkar posts")
    @app_commands.default_permissions(manage_guild=True)
    async def off(inter: discord.Interaction):
        if inter.guild is None or not inter.user.guild_permissions.manage_guild:
            await inter.response.send_message("Manage Server permission required.", ephemeral=True)
            return
        cfg = bot.config.setdefault(str(inter.guild.id), {})
        cfg.pop("adhkar", None)
        bot.persist()
        await inter.response.send_message("🕌 T-wa9af adhan w adhkar.", ephemeral=True)

    @group.command(name="now", description="Post adhan + adhkar right now (test)")
    @app_commands.default_permissions(manage_guild=True)
    async def now_cmd(inter: discord.Interaction):
        if inter.guild is None or not inter.user.guild_permissions.manage_guild:
            await inter.response.send_message("Manage Server permission required.", ephemeral=True)
            return
        ok = await _post(bot, inter.guild, "Maghrib", "المغرب",
                         _now().strftime("%H:%M"))
        await inter.response.send_message(
            "🕌 Siftto." if ok else "Dir `/adhkar setup #channel` lwel.",
            ephemeral=True)

    bot.tree.add_command(group)
    started = {"v": False}
    original_on_ready = bot.on_ready

    async def on_ready():
        await original_on_ready()
        if not started["v"]:
            started["v"] = True
            asyncio.create_task(_loop(bot))

    bot.on_ready = on_ready

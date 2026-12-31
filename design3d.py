"""3D design for GOGO (ideas 103 + 109 + animated dashboard).

  * Animated dashboard GIF: server name with a gold shine sweeping over
    it, numbers counting up, newest member's name waving letter by
    letter, top inviter glowing with pulsing ring, gradient background
    shifting purple -> gold. Whoever the newest member / top inviter is,
    the animation follows them.
  * Podium 3D leaderboard GIF: top 3 inviters on a gold/silver/bronze
    podium with their avatars, confetti falling, names bouncing.
  * Living banner (109): a banner image that changes with time of day,
    GOGO's mood and the top member of the day. /banner shows it, and
    GOGO tries to set it as the server banner when Discord allows.
"""
import asyncio
import io
import math
import random
import time

import discord
from discord import app_commands
from PIL import Image, ImageDraw, ImageFont

GOLD = (255, 200, 60)
PURPLE = (138, 92, 246)
PINK = (255, 92, 168)
BG = (18, 16, 28)
CARD = (30, 27, 46)
WHITE = (245, 244, 250)
GREY = (168, 164, 190)
FRAMES = 18

_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans{b}.ttf",
          "/usr/share/fonts/dejavu/DejaVuSans{b}.ttf",
          "/usr/share/fonts/truetype/noto/NotoSans-{r}.ttf",
          "/usr/share/fonts/truetype/liberation/LiberationSans-{r}.ttf"]


def _font(size, bold=True):
    for pat in _FONTS:
        try:
            return ImageFont.truetype(
                pat.format(b="-Bold" if bold else "", r="Bold" if bold else "Regular"), size)
        except OSError:
            continue
    return ImageFont.load_default()


def _circle(png, size, ring=None, ring_width=None):
    try:
        img = Image.open(io.BytesIO(png)).convert("RGBA").resize((size, size))
    except Exception:
        img = Image.new("RGBA", (size, size), PURPLE + (255,))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    img.putalpha(mask)
    if ring:
        ImageDraw.Draw(img).ellipse(
            (1, 1, size - 2, size - 2), outline=ring + (255,),
            width=ring_width or max(2, size // 24))
    return img


def _gradient(w, h, phase):
    """Animated diagonal gradient, purple -> pink -> gold hues.
    Rendered small then upscaled: the pixel loop at full size froze
    the whole bot for 10+ seconds (heartbeat blocked, adam's log)."""
    sw, sh = max(2, w // 8), max(2, h // 8)
    img = Image.new("RGB", (sw, sh), BG)
    px = img.load()
    stops = [(24, 18, 44), (52, 28, 84), (84, 36, 96), (40, 26, 60)]
    for y in range(sh):
        for x in range(sw):
            t = ((x / sw) * 0.7 + (y / sh) * 0.5 + phase * 0.35) % 1.0
            seg = t * (len(stops) - 1)
            i = min(len(stops) - 2, int(seg))
            f = seg - i
            px[x, y] = tuple(int(stops[i][k] + (stops[i + 1][k] - stops[i][k]) * f)
                             for k in range(3))
    return img.resize((w, h), Image.BILINEAR)


def _shine_text(img, xy, text, font, phase, base=WHITE):
    """Text with a gold shine sweeping across it."""
    d = ImageDraw.Draw(img)
    x, y = xy
    total = d.textlength(text, font=font) or 1
    cx = x
    for ch in text:
        w = d.textlength(ch, font=font)
        pos = (cx - x) / total
        glow = max(0.0, 1.0 - abs(pos - phase) * 4)
        colour = tuple(int(base[k] + (GOLD[k] - base[k]) * glow) for k in range(3))
        d.text((cx, y), ch, font=font, fill=colour)
        cx += w


def _wave_text(img, xy, text, font, phase, colour=WHITE):
    """Letters bouncing in a wave (the JMARKO effect)."""
    d = ImageDraw.Draw(img)
    x, y = xy
    cx = x
    for i, ch in enumerate(text):
        w = d.textlength(ch, font=font)
        dy = math.sin(phase * math.pi * 2 + i * 0.7) * 6
        d.text((cx, y + dy), ch, font=font, fill=colour)
        cx += w


def _confetti(d, w, h, phase, seed=7, count=70):
    rng = random.Random(seed)
    colours = [GOLD, PURPLE, PINK, (92, 220, 255), (120, 255, 170)]
    for i in range(count):
        x = rng.random() * w
        speed = 0.5 + rng.random()
        y = ((rng.random() + phase * speed) % 1.0) * h
        size = 4 + rng.random() * 7
        d.rectangle((x, y, x + size, y + size * 0.5),
                    fill=colours[i % len(colours)])


def _save_gif(frames, duration=90):
    buf = io.BytesIO()
    # optimize=False: optimize is very slow on the weak host and was part
    # of the heartbeat-blocked freeze; file is a bit bigger, render is fast.
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:],
                   duration=duration, loop=0, optimize=False)
    return buf.getvalue()


async def _avatar(member, size=128):
    if member is None:
        return None
    try:
        return await member.display_avatar.with_size(size).read()
    except Exception:
        return None


async def dashboard_gif(bot, guild, nums, newest, inviter, inv_total):
    """Animated 3D dashboard. nums: dict members/bots/boosts/roles."""
    W, H = 1100, 600
    icon_png = None
    if guild.icon is not None:
        try:
            icon_png = await guild.icon.with_size(128).read()
        except Exception:
            icon_png = None
    newest_png = await _avatar(newest)
    inviter_png = await _avatar(inviter)
    # Rendering 18 frames is CPU work: it must NOT run on the event loop,
    # or the whole bot freezes (heartbeat blocked) on the weak host.
    return await asyncio.to_thread(
        _dashboard_render, guild.name, nums,
        newest.display_name if newest else None, newest_png,
        inviter.display_name if inviter else None, inviter_png,
        inv_total, icon_png)


def _dashboard_render(guild_name, nums, newest_name, newest_png,
                      inviter_name, inviter_png, inv_total, icon_png):
    W, H = 1100, 600
    cards = (("MEMBERS", nums["members"]), ("BOTS", nums["bots"]),
             ("BOOSTS", nums["boosts"]), ("ROLES", nums["roles"]))
    frames = []
    for f in range(FRAMES):
        phase = f / FRAMES
        img = _gradient(W, H, phase)
        d = ImageDraw.Draw(img, "RGBA")
        d.rectangle((0, 0, W, 8), fill=GOLD)
        _confetti(d, W, H, phase, seed=11, count=36)
        # header: pulsing server icon + shining server name
        pulse = 104 + int(math.sin(phase * math.pi * 2) * 5)
        av = _circle(icon_png, pulse, ring=GOLD, ring_width=4)
        img.paste(av, (48 + (110 - pulse) // 2, 40 + (110 - pulse) // 2), av)
        _shine_text(img, (186, 50), guild_name[:26], _font(54), phase)
        d.text((188, 118), "SERVER DASHBOARD", font=_font(24), fill=GOLD)
        # number cards counting up with a 3D shadow
        cw, gap, y0 = 238, 22, 188
        count_phase = min(1.0, phase * 2.2)
        for i, (label, value) in enumerate(cards):
            x = 48 + i * (cw + gap)
            d.rounded_rectangle((x + 6, y0 + 8, x + cw + 6, y0 + 148),
                                radius=20, fill=(0, 0, 0, 110))
            d.rounded_rectangle((x, y0, x + cw, y0 + 140), radius=20,
                                fill=CARD + (235,),
                                outline=GOLD if i == 0 else (70, 62, 104), width=2)
            d.text((x + 22, y0 + 20), label, font=_font(22), fill=GREY)
            shown = int(value * count_phase)
            d.text((x + 22, y0 + 56), f"{shown:,}", font=_font(56), fill=WHITE)
        # people cards
        pw, py = 492, 362
        people = (("NEWEST MEMBER", newest_name, newest_png,
                   "welcome to the family!", False),
                  ("TOP INVITER", inviter_name, inviter_png,
                   f"{inv_total} invites" if inviter_name else "no invites yet", True))
        for i, (label, member_name, png, sub, gold) in enumerate(people):
            x = 48 + i * (pw + gap)
            glow = int(120 + 100 * math.sin(phase * math.pi * 2)) if gold else 70
            d.rounded_rectangle((x + 6, py + 8, x + pw + 6, py + 148),
                                radius=20, fill=(0, 0, 0, 110))
            d.rounded_rectangle((x, py, x + pw, py + 140), radius=20,
                                fill=CARD + (235,),
                                outline=(255, 200, 60, glow) if gold else (70, 62, 104),
                                width=3 if gold else 2)
            d.text((x + 22, py + 18), label, font=_font(22), fill=GREY)
            ring_w = 3 + int(abs(math.sin(phase * math.pi * 2)) * 4) if gold else 2
            av = _circle(png, 74, ring=GOLD if gold else PURPLE, ring_width=ring_w)
            bob = int(math.sin(phase * math.pi * 2 + i * 2) * 4)
            img.paste(av, (x + 22, py + 52 + bob), av)
            name = member_name[:20] if member_name else "—"
            _wave_text(img, (x + 116, py + 56), name, _font(34), phase + i * 0.3,
                       colour=GOLD if gold else WHITE)
            d.text((x + 116, py + 102), sub, font=_font(22, False), fill=GREY)
        stamp = time.strftime("%d %b %Y • %H:%M")
        d.text((48, H - 42), f"HERMANOS COMMUNITY  •  GOGO.333  •  {stamp}",
               font=_font(18, False), fill=GREY)
        frames.append(img.convert("P", palette=Image.ADAPTIVE, colors=128))
    return _save_gif(frames)


async def podium_gif(bot, guild, rows, invited=None):
    """Invite leaderboard, vertical (adam: b tol, kolhom y-bano): every
    inviter in a tall row with a BIG Discord picture, top inviter first
    and gold, and under him the members he invited with their pictures
    and names. Animated shine, wave names, confetti.
    rows: [(uid, total, joined, left, bonus), ...]
    invited: {inviter_uid: [invited_uid, ...]}"""
    invited = invited or {}
    rows = rows[:10]   # top 10, as /invite-leaderboard promises
    W = 1050
    row_h = 168
    H = 170 + row_h * max(1, len(rows)) + 40
    avatars = {}
    names = {}
    for uid, *_ in rows:
        member = guild.get_member(uid)
        names[uid] = member.display_name if member else None
        avatars[uid] = await _avatar(member, size=128)
    invited_data = {}
    for inviter_uid, member_ids in invited.items():
        pics = []
        for mid in member_ids[:8]:
            member = guild.get_member(mid)
            pics.append((mid, member.display_name[:12] if member else str(mid),
                         await _avatar(member, size=64)))
        invited_data[inviter_uid] = pics
    # Tallest GIF of the bot (up to ~1550px, 18 frames): render off-loop.
    return await asyncio.to_thread(
        _podium_render, guild.name, rows, invited, avatars, invited_data, names)


def _podium_render(guild_name, rows, invited, avatars, invited_data, names):
    W = 1050
    row_h = 168
    H = 170 + row_h * max(1, len(rows)) + 40
    medals = [GOLD, (200, 205, 220), (220, 150, 90)]
    frames = []
    for f in range(FRAMES):
        phase = f / FRAMES
        img = _gradient(W, H, phase)
        d = ImageDraw.Draw(img, "RGBA")
        d.rectangle((0, 0, W, 8), fill=GOLD)
        _confetti(d, W, H, phase, seed=23, count=60)
        _shine_text(img, (48, 34), "TOP INVITERS", _font(50), phase)
        d.text((50, 98), f"{guild_name}  •  li invita aktar howa l-awwal",
               font=_font(24, False), fill=GREY)
        if not rows:
            d.text((48, 190), "Ba9i ta wahed ma invita. Share invite link dyalek!",
                   font=_font(28, False), fill=GREY)
        for i, (uid, total, joined, left, bonus) in enumerate(rows):
            y = 150 + i * row_h
            name = names[uid][:22] if names.get(uid) else f"User {uid}"
            colour = medals[i] if i < 3 else (70, 62, 104)
            # 3D card: shadow + face + gold edge for #1
            d.rounded_rectangle((42, y + 8, W - 36, y + row_h - 8),
                                radius=22, fill=(0, 0, 0, 120))
            d.rounded_rectangle((36, y, W - 42, y + row_h - 16), radius=22,
                                fill=CARD + (238,), outline=colour,
                                width=4 if i == 0 else 2)
            d.text((62, y + 44), f"#{i + 1}", font=_font(46),
                   fill=colour if i < 3 else GREY)
            bob = int(math.sin(phase * math.pi * 2 + i * 1.3) * 5)
            av = _circle(avatars.get(uid), 104, ring=colour, ring_width=5)
            img.paste(av, (150, y + 22 + bob), av)
            if i == 0:
                d.text((186, y - 6 + bob), "★", font=_font(40), fill=GOLD)
            _wave_text(img, (282, y + 24), name, _font(40), phase + i * 0.2,
                       colour=GOLD if i == 0 else WHITE)
            label = f"{total} invites"
            d.text((284, y + 78), label, font=_font(30), fill=GOLD)
            d.text((284 + d.textlength(label, font=_font(30)) + 18, y + 84),
                   f"{joined} joined · {left} left"
                   + (f" · +{bonus} bonus" if bonus else ""),
                   font=_font(21, False), fill=GREY)
            # invited members: big pictures + names, all of them
            pics = invited_data.get(uid, [])
            if pics:
                px = 284
                for k, (mid, mname, png) in enumerate(pics):
                    bob2 = int(math.sin(phase * math.pi * 2 + k * 0.9 + i) * 3)
                    pic = _circle(png, 52, ring=WHITE, ring_width=2)
                    img.paste(pic, (px, y + 104 + bob2), pic)
                    tw = d.textlength(mname, font=_font(16, False))
                    d.text((px + 26 - tw / 2, y + 132 + bob2), mname,
                           font=_font(16, False), fill=GREY)
                    px += 88
                    if px > W - 150:
                        break
                extra = len(invited.get(uid, [])) - len(pics)
                if extra > 0:
                    d.text((px, y + 116), f"+{extra}", font=_font(24), fill=GREY)
            else:
                d.text((284, y + 112), "invites bonus ghir", font=_font(19, False),
                       fill=GREY)
        frames.append(img.convert("P", palette=Image.ADAPTIVE, colors=128))
    return _save_gif(frames)


def _casablanca_hour():
    """Bot timezone, not host timezone (host clock runs an hour ahead,
    same bug the daily quiz had)."""
    try:
        import datetime
        import os
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(
            ZoneInfo(os.getenv("TIMEZONE", "Africa/Casablanca"))).hour
    except Exception:
        return time.localtime().tm_hour


async def banner_image(bot, guild):
    """109: living banner: time of day + GOGO mood + top member."""
    W, H = 1200, 480
    hour = _casablanca_hour()
    if 6 <= hour < 12:
        sky, label = (255, 170, 90), "SBAH LKHEIR ☀️"
    elif 12 <= hour < 18:
        sky, label = (120, 190, 255), "NHAR MZYAN 🌤️"
    elif 18 <= hour < 22:
        sky, label = (255, 110, 140), "3CHIYA ZWINA 🌇"
    else:
        sky, label = (70, 80, 180), "LIL HERMANOS 🌙"
    mood_text = ""
    try:
        import gogomember
        mood, energy = gogomember.state(bot, guild.id)
        emoji, _style = gogomember.MOODS.get(mood, ("🤖", ""))
        mood_text = f"GOGO {emoji} {mood} · energy {energy}/100"
    except Exception:
        pass
    icon_png = None
    if guild.icon is not None:
        try:
            icon_png = await guild.icon.with_size(256).read()
        except Exception:
            icon_png = None
    return await asyncio.to_thread(
        _banner_render, guild.name, guild.member_count or 0,
        icon_png, sky, label, mood_text)


def _banner_render(guild_name, member_count, icon_png, sky, label, mood_text):
    W, H = 1200, 480
    frames = []
    for f in range(12):
        phase = f / 12
        img = _gradient(W, H, phase)
        d = ImageDraw.Draw(img, "RGBA")
        # sun/moon travelling
        sx = 120 + phase * (W - 240)
        sy = 110 - math.sin(phase * math.pi) * 50
        d.ellipse((sx - 46, sy - 46, sx + 46, sy + 46), fill=sky + (200,))
        d.ellipse((sx - 34, sy - 34, sx + 34, sy + 34), fill=sky + (255,))
        _confetti(d, W, H, phase, seed=5, count=40)
        av = _circle(icon_png, 150, ring=GOLD, ring_width=5)
        img.paste(av, (70, 150), av)
        _shine_text(img, (260, 150), guild_name[:24], _font(72), phase)
        d.text((264, 240), label, font=_font(34), fill=GOLD)
        if mood_text:
            d.text((264, 296), mood_text, font=_font(28, False), fill=WHITE)
        d.text((264, 344), f"{member_count} members · HERMANOS COMMUNITY",
               font=_font(24, False), fill=GREY)
        frames.append(img.convert("P", palette=Image.ADAPTIVE, colors=128))
    return _save_gif(frames, duration=110)


async def _banner_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        for guild in bot.guilds:
            try:
                gif = await banner_image(bot, guild)
                # set as server banner when Discord allows (boost level 2+)
                if "BANNER" in guild.features and guild.me.guild_permissions.manage_guild:
                    await guild.edit(banner=gif, reason="GOGO living banner")
            except Exception as e:
                bot.log(f"[design3d] banner error: {e}")
        await asyncio.sleep(6 * 3600)


_loops_started = False


def register(bot):
    original_on_ready = bot.on_ready

    async def on_ready():
        global _loops_started
        await original_on_ready()
        if not _loops_started:
            _loops_started = True
            asyncio.create_task(_banner_loop(bot))

    bot.on_ready = on_ready

    @bot.tree.command(name="banner",
                      description="HERMANOS living banner (changes with time + GOGO mood)")
    async def banner_cmd(interaction: discord.Interaction):
        await interaction.response.defer()
        gif = await banner_image(bot, interaction.guild)
        await interaction.followup.send(
            file=discord.File(io.BytesIO(gif), filename="hermanos-banner.gif"))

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
    """Animated diagonal gradient, purple -> pink -> gold hues."""
    img = Image.new("RGB", (w, h), BG)
    px = img.load()
    stops = [(24, 18, 44), (52, 28, 84), (84, 36, 96), (40, 26, 60)]
    for y in range(0, h, 4):
        for x in range(0, w, 4):
            t = ((x / w) * 0.7 + (y / h) * 0.5 + phase * 0.35) % 1.0
            seg = t * (len(stops) - 1)
            i = min(len(stops) - 2, int(seg))
            f = seg - i
            c = tuple(int(stops[i][k] + (stops[i + 1][k] - stops[i][k]) * f)
                      for k in range(3))
            for dy in range(4):
                for dx in range(4):
                    if x + dx < w and y + dy < h:
                        px[x + dx, y + dy] = c
    return img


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
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:],
                   duration=duration, loop=0, optimize=True)
    return buf.getvalue()


async def _avatar(member, size=160):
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
            icon_png = await guild.icon.with_size(160).read()
        except Exception:
            icon_png = None
    newest_png = await _avatar(newest)
    inviter_png = await _avatar(inviter)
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
        _shine_text(img, (186, 50), guild.name[:26], _font(54), phase)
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
        people = (("NEWEST MEMBER", newest, newest_png,
                   "welcome to the family!", False),
                  ("TOP INVITER", inviter, inviter_png,
                   f"{inv_total} invites" if inviter else "no invites yet", True))
        for i, (label, member, png, sub, gold) in enumerate(people):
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
            name = member.display_name[:20] if member else "—"
            _wave_text(img, (x + 116, py + 56), name, _font(34), phase + i * 0.3,
                       colour=GOLD if gold else WHITE)
            d.text((x + 116, py + 102), sub, font=_font(22, False), fill=GREY)
        stamp = time.strftime("%d %b %Y • %H:%M")
        d.text((48, H - 42), f"HERMANOS COMMUNITY  •  GOGO.333  •  {stamp}",
               font=_font(18, False), fill=GREY)
        frames.append(img.convert("P", palette=Image.ADAPTIVE, colors=128))
    return _save_gif(frames)


async def podium_gif(bot, guild, rows, invited=None):
    """103: top inviters on an animated 3D podium + the rest as a list.
    Under every inviter, the members he invited show with their Discord
    pictures. rows: [(uid, total, joined, left, bonus), ...]
    invited: {inviter_uid: [invited_uid, ...]}"""
    invited = invited or {}
    W, H = 1000, 860
    top3 = rows[:3]
    rest = rows[3:8]
    avatars = []
    for uid, *_ in top3:
        avatars.append(await _avatar(guild.get_member(uid)))
    invited_avatars = {}
    for inviter_uid, member_ids in invited.items():
        pics = []
        for mid in member_ids[:7]:
            pics.append((mid, await _avatar(guild.get_member(mid), size=64)))
        invited_avatars[inviter_uid] = pics
    frames = []
    # podium geometry: (x centre, height, colour, label)
    spots = [(500, 240, GOLD, "#1"), (270, 170, (200, 205, 220), "#2"),
             (730, 130, (220, 150, 90), "#3")]
    order = [0, 1, 2]  # rows index per spot: 1st centre, 2nd left, 3rd right
    for f in range(FRAMES):
        phase = f / FRAMES
        img = _gradient(W, H, phase)
        d = ImageDraw.Draw(img, "RGBA")
        d.rectangle((0, 0, W, 8), fill=GOLD)
        _confetti(d, W, H, phase, seed=23, count=90)
        _shine_text(img, (48, 36), "TOP INVITERS", _font(48), phase)
        d.text((50, 96), f"{guild.name}  •  who brings the most members",
               font=_font(23, False), fill=GREY)
        base_y = 540
        for spot_i, (cx, height, colour, label) in enumerate(spots):
            row_i = order[spot_i]
            # 3D podium block: front + top + side faces
            bw = 190
            rise = min(1.0, phase * 2.5 - spot_i * 0.15)
            rise = max(0.05, rise)
            top_y = base_y - int(height * rise)
            d.polygon([(cx - bw // 2, top_y), (cx - bw // 2 + 26, top_y - 22),
                       (cx + bw // 2 + 26, top_y - 22), (cx + bw // 2, top_y)],
                      fill=tuple(min(255, c + 45) for c in colour))
            d.polygon([(cx + bw // 2, top_y), (cx + bw // 2 + 26, top_y - 22),
                       (cx + bw // 2 + 26, base_y - 22), (cx + bw // 2, base_y)],
                      fill=tuple(max(0, c - 55) for c in colour))
            d.rectangle((cx - bw // 2, top_y, cx + bw // 2, base_y), fill=colour)
            d.text((cx - 22, top_y + 26), label, font=_font(44), fill=(30, 24, 10))
            if row_i < len(top3):
                uid, total, joined, left, bonus = top3[row_i]
                member = guild.get_member(uid)
                name = member.display_name[:16] if member else f"User {uid}"
                bob = int(math.sin(phase * math.pi * 2 + spot_i * 1.7) * 7)
                size = 118 if row_i == 0 else 96
                av = _circle(avatars[row_i], size, ring=colour, ring_width=5)
                img.paste(av, (cx - size // 2, top_y - 30 - size + bob), av)
                if row_i == 0:
                    d.text((cx - 16, top_y - 78 - size + bob), "★", font=_font(44), fill=GOLD)
                _wave_text(img, (cx - d.textlength(name, font=_font(30)) / 2,
                                 base_y + 14), name, _font(30),
                           phase + spot_i * 0.25, colour=WHITE)
                label2 = f"{total} invites"
                d.text((cx - d.textlength(label2, font=_font(24)) / 2, base_y + 52),
                       label2, font=_font(24), fill=GOLD)
                # the invited members, with their Discord pictures
                pics = invited_avatars.get(uid, [])
                if pics:
                    size2, gap2 = 44, 8
                    total_w = len(pics) * size2 + (len(pics) - 1) * gap2
                    start_x = cx - total_w / 2
                    for k, (mid, png) in enumerate(pics):
                        bob2 = int(math.sin(phase * math.pi * 2 + k * 0.9) * 3)
                        pic = _circle(png, size2, ring=WHITE, ring_width=2)
                        img.paste(pic, (int(start_x + k * (size2 + gap2)),
                                        base_y + 92 + bob2), pic)
                    extra = len(invited.get(uid, [])) - len(pics)
                    if extra > 0:
                        d.text((cx + total_w / 2 + 8, base_y + 102),
                               f"+{extra}", font=_font(22), fill=GREY)
        # rest of the leaderboard under the podium, invited pictures too
        y = base_y + 160
        for i, (uid, total, joined, left, bonus) in enumerate(rest):
            member = guild.get_member(uid)
            name = member.display_name[:24] if member else f"User {uid}"
            d.text((70, y), f"#{i + 4}  {name}", font=_font(24), fill=GREY)
            pics = invited_avatars.get(uid, [])
            px = 70 + d.textlength(f"#{i + 4}  {name}", font=_font(24)) + 18
            for mid, png in pics[:5]:
                pic = _circle(png, 34, ring=GREY, ring_width=2)
                img.paste(pic, (int(px), y - 4), pic)
                px += 42
            label = f"{total} invites"
            d.text((W - 70 - d.textlength(label, font=_font(24)), y),
                   label, font=_font(24), fill=GREY)
            y += 44
            if y > H - 30:
                break
        frames.append(img.convert("P", palette=Image.ADAPTIVE, colors=128))
    return _save_gif(frames)


async def banner_image(bot, guild):
    """109: living banner: time of day + GOGO mood + top member."""
    W, H = 1200, 480
    hour = time.localtime().tm_hour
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
    frames = []
    icon_png = None
    if guild.icon is not None:
        try:
            icon_png = await guild.icon.with_size(200).read()
        except Exception:
            icon_png = None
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
        _shine_text(img, (260, 150), guild.name[:24], _font(72), phase)
        d.text((264, 240), label, font=_font(34), fill=GOLD)
        if mood_text:
            d.text((264, 296), mood_text, font=_font(28, False), fill=WHITE)
        d.text((264, 344), f"{guild.member_count or 0} members · HERMANOS COMMUNITY",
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

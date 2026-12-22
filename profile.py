"""Profile card + level-up card for GOGO (member pictures, HERMANOS style).

  /profile [member]       one professional image card with everything:
                          avatar, top role, level + XP progress bar, rank,
                          coins, invites, voice time, joined date
  /levelup-setup #channel (Manage Server) where level-up cards are posted.
                          Run without a channel to turn them off.

When a member levels up, GOGO posts the level-up card (avatar + new level)
in that channel instead of the old plain text line.
"""
import io

import discord
from discord import app_commands
from PIL import Image, ImageDraw, ImageFont

GOLD = (255, 200, 60)
PURPLE = (138, 92, 246)
BG = (18, 16, 28)
CARD = (30, 27, 46)
WHITE = (245, 244, 250)
GREY = (168, 164, 190)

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


def _circle(png, size, ring=None):
    try:
        img = Image.open(io.BytesIO(png)).convert("RGBA").resize((size, size))
    except Exception:
        img = Image.new("RGBA", (size, size), PURPLE + (255,))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    img.putalpha(mask)
    if ring:
        ImageDraw.Draw(img).ellipse((2, 2, size - 3, size - 3),
                                    outline=ring + (255,), width=max(3, size // 30))
    return img


async def _avatar_png(member, size=256):
    try:
        return await member.display_avatar.with_size(size).read()
    except Exception:
        return None


def _level(xp):
    return int((max(0, xp) / 250) ** 0.5)


def _progress(xp):
    """(level, xp_into_level, xp_needed_for_next) with level = sqrt(xp/100)."""
    level = _level(xp)
    base = 250 * level * level
    nxt = 250 * (level + 1) * (level + 1)
    return level, xp - base, nxt - base


def _stats(bot, guild, member):
    pos, xp = bot.db.rank(guild.id, member.id)
    row = bot.db.conn.execute(
        "SELECT balance FROM coins WHERE guild=? AND user=?",
        (guild.id, member.id)).fetchone() if _has_table(bot, "coins") else None
    coins = row[0] if row else 0
    voice_min = bot.db.voice_minutes(guild.id, member.id)
    invites_total = 0
    try:
        import invites as invites_mod
        invites_total = invites_mod._total(bot, guild.id, member.id)
    except Exception:
        pass
    return pos, xp, coins, voice_min, invites_total


def _has_table(bot, name):
    row = bot.db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def _bar(d, x, y, w, h, frac):
    d.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=(52, 48, 74))
    if frac > 0:
        d.rounded_rectangle((x, y, x + max(h, int(w * min(1.0, frac))), y + h),
                            radius=h // 2, fill=GOLD)


async def profile_image(bot, guild, member):
    pos, xp, coins, voice_min, invites_total = _stats(bot, guild, member)
    level, into, needed = _progress(xp)
    W, H = 1200, 640
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 8), fill=GOLD)
    # left: avatar + identity
    av = _circle(await _avatar_png(member), 230, ring=GOLD)
    img.paste(av, (56, 64), av)
    name = member.display_name[:24]
    tw = d.textlength(name, font=_font(44))
    d.text((56 + (230 - tw) / 2, 316), name, font=_font(44), fill=WHITE)
    handle = f"@{member.name}"[:28]
    tw = d.textlength(handle, font=_font(25, False))
    d.text((56 + (230 - tw) / 2, 372), handle, font=_font(25, False), fill=GREY)
    top = member.top_role
    if top is not None and top.name != "@everyone":
        label = top.name[:26]
        tw = d.textlength(label, font=_font(24))
        x0 = 56 + (230 - tw - 44) / 2
        d.rounded_rectangle((x0, 424, x0 + tw + 44, 472), radius=24, fill=CARD,
                            outline=(52, 48, 74), width=2)
        c = top.colour
        d.ellipse((x0 + 14, 438, x0 + 30, 454),
                  fill=(c.r, c.g, c.b) if c.value else GREY)
        d.text((x0 + 38, 434), label, font=_font(24), fill=WHITE)
    if member.joined_at:
        joined = "Joined " + member.joined_at.strftime("%d %b %Y")
        tw = d.textlength(joined, font=_font(22, False))
        d.text((56 + (230 - tw) / 2, 496), joined, font=_font(22, False), fill=GREY)
    # right: level + progress
    x = 356
    d.text((x, 56), f"LEVEL {level}", font=_font(72), fill=GOLD)
    rank_label = f"RANK #{pos}" if xp > 0 else "UNRANKED"
    tw = d.textlength(rank_label, font=_font(30))
    d.text((W - 56 - tw, 84), rank_label, font=_font(30), fill=WHITE)
    _bar(d, x, 152, W - 56 - x, 26, into / needed if needed else 0)
    d.text((x, 190), f"{into:,} / {needed:,} XP to Level {level + 1}",
           font=_font(23, False), fill=GREY)
    # stat cards 2x2
    hours = voice_min / 60
    voice_label = f"{hours:.1f}h" if hours >= 1 else f"{voice_min} min"
    cards = (("TOTAL XP", f"{xp:,}"), ("COINS", f"{coins:,}"),
             ("INVITES", f"{invites_total:,}"), ("VOICE TIME", voice_label))
    cw, ch, gap, y0 = 386, 132, 24, 252
    for i, (label, value) in enumerate(cards):
        cx = x + (i % 2) * (cw + gap)
        cy = y0 + (i // 2) * (ch + gap)
        d.rounded_rectangle((cx, cy, cx + cw, cy + ch), radius=20, fill=CARD,
                            outline=(52, 48, 74), width=2)
        d.text((cx + 26, cy + 20), label, font=_font(23), fill=GREY)
        d.text((cx + 26, cy + 54), value, font=_font(52), fill=WHITE)
    d.text((56, H - 48), "HERMANOS COMMUNITY  •  GOGO.333", font=_font(19, False), fill=GREY)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


async def levelup_image(bot, guild, member, level, xp):
    _lvl, into, needed = _progress(xp)
    W, H = 1200, 420
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 8), fill=GOLD)
    av = _circle(await _avatar_png(member), 240, ring=GOLD)
    img.paste(av, (64, 90), av)
    x = 356
    d.text((x, 64), "LEVEL UP!", font=_font(64), fill=GOLD)
    d.text((x, 146), member.display_name[:26], font=_font(46), fill=WHITE)
    d.text((x, 208), f"reached Level {level}  •  {xp:,} XP total",
           font=_font(30, False), fill=GREY)
    _bar(d, x, 276, W - 64 - x, 24, into / needed if needed else 0)
    d.text((x, 312), f"{into:,} / {needed:,} XP to Level {level + 1}",
           font=_font(22, False), fill=GREY)
    d.text((64, H - 46), "HERMANOS COMMUNITY  •  GOGO.333", font=_font(19, False), fill=GREY)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def register(bot):
    @bot.tree.command(name="profile",
                      description="Profile card of a member: level, XP, coins, invites, voice time")
    @app_commands.describe(member="Whose profile to show (default: you)")
    @app_commands.guild_only()
    async def profile_cmd(interaction: discord.Interaction, member: discord.Member = None):
        await interaction.response.defer()
        target = member or interaction.user
        png = await profile_image(bot, interaction.guild, target)
        await interaction.followup.send(
            file=discord.File(io.BytesIO(png), filename="profile.png"))

    @bot.tree.command(name="levelup-setup",
                      description="Admin: channel where level-up cards are posted")
    @app_commands.describe(channel="Level-up channel (leave empty to turn cards off)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def levelup_setup(interaction: discord.Interaction,
                            channel: discord.TextChannel = None):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You need Manage Server.", ephemeral=True)
            return
        cfg = bot.config.setdefault(str(interaction.guild.id), {})
        lv = cfg.get("levels")
        if not isinstance(lv, dict):
            lv = {}
            cfg["levels"] = lv
        if channel is None:
            lv.pop("channel_id", None)
            bot.persist()
            await interaction.response.send_message(
                "✅ Level-up cards are OFF (members still get their DM and role).",
                ephemeral=True)
            return
        lv["channel_id"] = channel.id
        bot.persist()
        await interaction.response.send_message(
            f"✅ Level-up cards will be posted in {channel.mention} with the "
            "member's picture and new level.", ephemeral=True)

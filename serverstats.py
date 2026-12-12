"""Server stats for GOGO: counter channels + a professional dashboard card.

  /stats-setup          (Manage Server) creates the "📊・Server Stats"
                        category with locked counter channels:
                        👥 Members, 🤖 Bots, 🚀 Boosts, 🎭 Roles.
                        They rename themselves when the numbers change
                        (checked every 10 minutes, Discord's rename limit).
  /stats-panel #channel (Manage Server) posts the dashboard image card:
                        server picture, big numbers, newest member and top
                        inviter with their avatars. It refreshes itself
                        every 30 minutes.
  /stats-off            (Manage Server) removes the counters and the panel
                        (asks for confirmation first).

Saved per server in guild_config.json -> "<server id>": {"stats": {...}}
"""
import asyncio
import io
import time

import discord
from discord import app_commands
from PIL import Image, ImageDraw, ImageFont

GOLD = (255, 200, 60)
PURPLE = (138, 92, 246)
BG = (18, 16, 28)
CARD = (30, 27, 46)
WHITE = (245, 244, 250)
GREY = (168, 164, 190)

COUNTERS = (("members", "👥・Members"), ("bots", "🤖・Bots"),
            ("boosts", "🚀・Boosts"), ("roles", "🎭・Roles"))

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
        ImageDraw.Draw(img).ellipse((1, 1, size - 2, size - 2),
                                    outline=ring + (255,), width=max(2, size // 28))
    return img


def _cfg(bot, gid):
    cfg = bot.config.setdefault(str(gid), {})
    sub = cfg.get("stats")
    if not isinstance(sub, dict):
        sub = {}
        cfg["stats"] = sub
    return sub


def _numbers(guild):
    bots = sum(1 for m in guild.members if m.bot)
    return {"members": guild.member_count or len(guild.members),
            "bots": bots,
            "boosts": guild.premium_subscription_count or 0,
            "roles": len(guild.roles)}


def _top_inviter(bot, guild):
    """(member, total) of the best inviter, or (None, 0) without invite data."""
    try:
        import invites as invites_mod
        rows = invites_mod._leaderboard(bot, guild.id, limit=1)
    except Exception:
        return None, 0
    if not rows:
        return None, 0
    return guild.get_member(rows[0][0]), rows[0][1]


async def _dashboard_image(bot, guild):
    """Professional server dashboard card with member pictures (PNG bytes)."""
    W, H = 1200, 640
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 8), fill=GOLD)
    # header: server picture + name
    icon_png = None
    if guild.icon is not None:
        try:
            icon_png = await guild.icon.with_size(128).read()
        except Exception:
            icon_png = None
    av = _circle(icon_png, 110, ring=GOLD)
    img.paste(av, (48, 42), av)
    d.text((186, 52), guild.name[:30], font=_font(52), fill=WHITE)
    d.text((188, 116), "SERVER DASHBOARD", font=_font(24), fill=GOLD)
    # number cards
    nums = _numbers(guild)
    cards = (("MEMBERS", nums["members"]), ("BOTS", nums["bots"]),
             ("BOOSTS", nums["boosts"]), ("ROLES", nums["roles"]))
    cw, gap, y0 = 258, 24, 196
    for i, (label, value) in enumerate(cards):
        x = 48 + i * (cw + gap)
        d.rounded_rectangle((x, y0, x + cw, y0 + 150), radius=20, fill=CARD,
                            outline=(52, 48, 74), width=2)
        d.text((x + 24, y0 + 22), label, font=_font(23), fill=GREY)
        d.text((x + 24, y0 + 58), f"{value:,}", font=_font(58), fill=WHITE)
    # people cards: newest member + top inviter, with avatars
    humans = [m for m in guild.members if not m.bot and m.joined_at]
    newest = max(humans, key=lambda m: m.joined_at) if humans else None
    inviter, inv_total = _top_inviter(bot, guild)
    people = (("NEWEST MEMBER", newest, "welcome to the family!"),
              ("TOP INVITER", inviter, f"{inv_total} invites" if inviter else "no invites yet"))
    pw, py = 540, 382
    for i, (label, member, sub) in enumerate(people):
        x = 48 + i * (pw + gap)
        d.rounded_rectangle((x, py, x + pw, py + 150), radius=20, fill=CARD,
                            outline=GOLD if i == 1 and member else (52, 48, 74), width=2)
        d.text((x + 24, py + 20), label, font=_font(23), fill=GREY)
        png = None
        if member is not None:
            try:
                png = await member.display_avatar.with_size(128).read()
            except Exception:
                png = None
        av = _circle(png, 76, ring=GOLD if i == 1 else None)
        img.paste(av, (x + 24, py + 56), av)
        name = member.display_name[:22] if member else "—"
        d.text((x + 120, py + 62), name, font=_font(34), fill=WHITE)
        d.text((x + 120, py + 106), sub, font=_font(22, False), fill=GREY)
    stamp = time.strftime("%d %b %Y • %H:%M")
    d.text((48, H - 48), f"HERMANOS COMMUNITY  •  GOGO.333  •  updated {stamp}",
           font=_font(19, False), fill=GREY)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def register(bot):
    async def update_counters(guild):
        cfg = _cfg(bot, guild.id)
        channels = cfg.get("channels") or {}
        if not channels:
            return
        nums = _numbers(guild)
        for key, label in COUNTERS:
            chan = guild.get_channel(channels.get(key) or 0)
            if chan is None:
                continue
            want = f"{label}: {nums[key]:,}"
            if chan.name != want:
                try:
                    await chan.edit(name=want, reason="GOGO server stats")
                except discord.HTTPException:
                    pass        # rename rate limit: next cycle will retry

    async def update_panel(guild):
        cfg = _cfg(bot, guild.id)
        chan = guild.get_channel(cfg.get("panel_channel_id") or 0)
        if chan is None or not cfg.get("panel_message_id"):
            return
        try:
            msg = await chan.fetch_message(cfg["panel_message_id"])
        except discord.HTTPException:
            return
        png = await _dashboard_image(bot, guild)
        try:
            await msg.edit(attachments=[discord.File(io.BytesIO(png),
                                                     filename="server-dashboard.png")])
        except discord.HTTPException:
            pass

    async def loop():
        await bot.wait_until_ready()
        tick = 0
        while not bot.is_closed():
            for guild in bot.guilds:
                try:
                    await update_counters(guild)
                    if tick % 3 == 0:               # panel every ~30 min
                        await update_panel(guild)
                except Exception as e:
                    bot.log(f"[stats] update failed in {guild.name} ({type(e).__name__}: {e})")
            tick += 1
            await asyncio.sleep(600)                # counters every 10 min

    original_on_ready = bot.on_ready
    started = {"v": False}

    async def on_ready():
        try:
            await original_on_ready()
        except Exception as e:
            bot.log(f"[stats] an earlier start-up step failed ({type(e).__name__}: {e}); continuing")
        if not started["v"]:
            started["v"] = True
            asyncio.create_task(loop())

    bot.on_ready = on_ready

    # -------------------------------------------------------------- commands
    @bot.tree.command(name="stats-setup",
                      description="Admin: create the 📊 Server Stats counter channels")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def setup_cmd(interaction: discord.Interaction):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You need Manage Server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        cfg = _cfg(bot, guild.id)
        nums = _numbers(guild)
        category = guild.get_channel(cfg.get("category_id") or 0)
        try:
            if category is None:
                category = await guild.create_category(
                    "📊・Server Stats", position=0, reason="GOGO server stats")
                cfg["category_id"] = category.id
            channels = cfg.get("channels") or {}
            locked = {guild.default_role: discord.PermissionOverwrite(connect=False)}
            for key, label in COUNTERS:
                chan = guild.get_channel(channels.get(key) or 0)
                if chan is None:
                    chan = await guild.create_voice_channel(
                        f"{label}: {nums[key]:,}", category=category,
                        overwrites=locked, reason="GOGO server stats")
                    channels[key] = chan.id
            cfg["channels"] = channels
            bot.persist()
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ I need the **Manage Channels** permission to create the stats channels.",
                ephemeral=True)
            return
        await update_counters(guild)
        await interaction.followup.send(
            "✅ **Server Stats** is live at the top of the channel list: "
            f"👥 {nums['members']:,} members • 🤖 {nums['bots']} bots • "
            f"🚀 {nums['boosts']} boosts • 🎭 {nums['roles']} roles.\n"
            "The numbers update themselves. Use `/stats-panel #channel` for the "
            "dashboard picture card too.", ephemeral=True)

    @bot.tree.command(name="stats-panel",
                      description="Admin: post the server dashboard card (auto-updates)")
    @app_commands.describe(channel="Where to post the dashboard card")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def panel_cmd(interaction: discord.Interaction, channel: discord.TextChannel):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You need Manage Server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        png = await _dashboard_image(bot, interaction.guild)
        try:
            msg = await channel.send(file=discord.File(io.BytesIO(png),
                                                       filename="server-dashboard.png"))
        except discord.Forbidden:
            await interaction.followup.send(
                f"❌ I cannot write in {channel.mention}.", ephemeral=True)
            return
        cfg = _cfg(bot, interaction.guild.id)
        cfg["panel_channel_id"] = channel.id
        cfg["panel_message_id"] = msg.id
        bot.persist()
        await interaction.followup.send(
            f"✅ Dashboard posted in {channel.mention}. It refreshes itself every "
            "30 minutes with the newest member and top inviter pictures.", ephemeral=True)

    @bot.tree.command(name="stats-off",
                      description="Admin: remove the Server Stats counters and dashboard")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def off_cmd(interaction: discord.Interaction):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You need Manage Server.", ephemeral=True)
            return
        guild = interaction.guild
        cfg = _cfg(bot, guild.id)
        targets = [guild.get_channel(cid) for cid in (cfg.get("channels") or {}).values()]
        targets = [c for c in targets if c is not None]
        category = guild.get_channel(cfg.get("category_id") or 0)
        if not targets and not cfg.get("panel_message_id"):
            await interaction.response.send_message(
                "Server Stats is not set up on this server.", ephemeral=True)
            return

        class Confirm(discord.ui.View):
            def __init__(self):
                super().__init__(timeout=60)

            @discord.ui.button(label="Yes, remove stats", style=discord.ButtonStyle.danger)
            async def yes(self, inter: discord.Interaction, _button: discord.ui.Button):
                if inter.user.id != interaction.user.id:
                    await inter.response.send_message("Only the admin who ran /stats-off "
                                                      "can confirm.", ephemeral=True)
                    return
                await inter.response.defer(ephemeral=True)
                for chan in targets:
                    try:
                        await chan.delete(reason="GOGO server stats removed")
                    except discord.HTTPException:
                        pass
                if category is not None and not category.channels:
                    try:
                        await category.delete(reason="GOGO server stats removed")
                    except discord.HTTPException:
                        pass
                panel_chan = guild.get_channel(cfg.get("panel_channel_id") or 0)
                if panel_chan is not None and cfg.get("panel_message_id"):
                    try:
                        msg = await panel_chan.fetch_message(cfg["panel_message_id"])
                        await msg.delete()
                    except discord.HTTPException:
                        pass
                cfg.clear()
                bot.persist()
                self.stop()
                await inter.followup.send("✅ Server Stats removed.", ephemeral=True)

            @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
            async def no(self, inter: discord.Interaction, _button: discord.ui.Button):
                self.stop()
                await inter.response.send_message("Cancelled, nothing was removed.",
                                                  ephemeral=True)

        await interaction.response.send_message(
            f"Remove the **{len(targets)}** stats counter channels"
            + (" and the dashboard card" if cfg.get("panel_message_id") else "")
            + "? Your invite data is kept.", view=Confirm(), ephemeral=True)

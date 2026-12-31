"""Invite tracker for GOGO: who invited whom, with member pictures.

  /invites [member]        professional card: total invites, joined, left,
                           bonus, who invited them, rank (avatar included)
  /invite-leaderboard      top 10 inviters as an image card with avatars
  /invites-setup #channel  (Manage Server) where join announcements go:
                           "X joined, invited by Y (now N invites)" with
                           both members' pictures
  /invite-bonus @user n    (Manage Server) add/remove bonus invites

How it works: GOGO caches every invite of the server (code -> uses). When a
member joins, the invite whose use count went up is the one they used, so
the inviter is known. Joins/leaves are stored in data.db, so the counts
survive restarts. The bot needs the "Manage Server" permission to read the
server's invites.

Saved per server in guild_config.json -> "<server id>": {"invites": {"channel_id": 123}}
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

_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans{b}.ttf",
          "/usr/share/fonts/dejavu/DejaVuSans{b}.ttf",
          "/usr/share/fonts/truetype/noto/NotoSans-{r}.ttf",
          "/usr/share/fonts/truetype/liberation/LiberationSans-{r}.ttf"]


def _plain_role(r):
    import re as _re
    return _re.sub(r"\s+", " ", _re.sub(r"[^\w ]", " ",
                   _re.sub(r"\[.*?\]", " ", r.name))).strip().lower()


def _font(size, bold=True):
    for pat in _FONTS:
        try:
            return ImageFont.truetype(
                pat.format(b="-Bold" if bold else "", r="Bold" if bold else "Regular"), size)
        except OSError:
            continue
    return ImageFont.load_default()


def _circle(png, size, ring=None):
    """Avatar bytes -> circle-cropped RGBA image, optional gold ring."""
    try:
        img = Image.open(io.BytesIO(png)).convert("RGBA").resize((size, size))
    except Exception:
        img = Image.new("RGBA", (size, size), PURPLE + (255,))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    img.putalpha(mask)
    if ring:
        d = ImageDraw.Draw(img)
        d.ellipse((1, 1, size - 2, size - 2), outline=ring + (255,), width=max(2, size // 28))
    return img


async def _avatar_png(user, size=128):
    try:
        return await user.display_avatar.with_size(size).read()
    except Exception:
        return None


def _cfg(bot, gid):
    cfg = bot.config.setdefault(str(gid), {})
    sub = cfg.get("invites")
    if not isinstance(sub, dict):
        sub = {}
        cfg["invites"] = sub
    return sub


def _counts(bot, gid, uid):
    """(joined, left, bonus) for one inviter."""
    row = bot.db.conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(left),0) FROM invite_joins WHERE guild=? AND inviter=?",
        (gid, uid)).fetchone()
    joined, left = (row[0] or 0), (row[1] or 0)
    row = bot.db.conn.execute(
        "SELECT amount FROM invite_bonus WHERE guild=? AND user=?", (gid, uid)).fetchone()
    return joined, left, (row[0] if row else 0)


def _total(bot, gid, uid):
    joined, left, bonus = _counts(bot, gid, uid)
    return joined - left + bonus


def _leaderboard(bot, gid, limit=10):
    """[(user_id, total, joined, left, bonus)] best first, total > 0 only."""
    rows = bot.db.conn.execute(
        "SELECT inviter, COUNT(*), COALESCE(SUM(left),0) FROM invite_joins "
        "WHERE guild=? AND inviter IS NOT NULL GROUP BY inviter", (gid,)).fetchall()
    data = {}
    for uid, joined, left in rows:
        data[uid] = [joined, left, 0]
    for uid, amount in bot.db.conn.execute(
            "SELECT user, amount FROM invite_bonus WHERE guild=?", (gid,)).fetchall():
        data.setdefault(uid, [0, 0, 0])[2] = amount
    out = [(uid, j - l + b, j, l, b) for uid, (j, l, b) in data.items() if j - l + b > 0]
    out.sort(key=lambda r: (-r[1], -r[2]))
    return out[:limit]


def _invited_by(bot, gid, uid):
    row = bot.db.conn.execute(
        "SELECT inviter FROM invite_joins WHERE guild=? AND user=? ORDER BY ts DESC LIMIT 1",
        (gid, uid)).fetchone()
    return row[0] if row else None


def _invited_members(bot, gid, inviter):
    """User ids this inviter brought who are still in the server."""
    return [r[0] for r in bot.db.conn.execute(
        "SELECT user FROM invite_joins WHERE guild=? AND inviter=?"
        " AND left=0 ORDER BY ts DESC", (gid, inviter)).fetchall()]


async def _leaderboard_image(bot, guild, rows):
    """103: animated 3D podium GIF. The top inviter stands highest, and
    under every inviter the members he invited show with their Discord
    pictures (adam: not only the inviter, the invited too)."""
    import design3d
    invited = {uid: _invited_members(bot, guild.id, uid)
               for uid, *_ in rows}
    return await design3d.podium_gif(bot, guild, rows, invited)


def register(bot):
    bot.db.conn.execute(
        "CREATE TABLE IF NOT EXISTS invite_joins(guild INTEGER, user INTEGER, "
        "inviter INTEGER, code TEXT, ts REAL, left INTEGER DEFAULT 0)")
    bot.db.conn.execute(
        "CREATE TABLE IF NOT EXISTS invite_bonus(guild INTEGER, user INTEGER, "
        "amount INTEGER DEFAULT 0, PRIMARY KEY(guild, user))")
    bot.db.conn.commit()

    cache = {}          # guild_id -> {code: (uses, inviter_id, max_uses)}
    join_locks = {}     # guild_id -> asyncio.Lock (one join diff at a time)
    deleted_at = {}     # (guild_id, code) -> ts of on_invite_delete

    async def refresh(guild):
        try:
            invites = await guild.invites()
        except (discord.Forbidden, discord.HTTPException):
            return None
        cache[guild.id] = {inv.code: (inv.uses or 0,
                                      inv.inviter.id if inv.inviter else None,
                                      getattr(inv, "max_uses", 0) or 0)
                           for inv in invites}
        return cache[guild.id]

    original_on_ready = bot.on_ready
    started = {"v": False}

    async def on_ready():
        try:
            await original_on_ready()
        except Exception as e:
            bot.log(f"[invites] an earlier start-up step failed ({type(e).__name__}: {e}); continuing")
        if started["v"]:
            return
        started["v"] = True
        for guild in bot.guilds:
            if await refresh(guild) is None:
                bot.log(f"[invites] cannot read invites in {guild.name}: "
                        "give GOGO the Manage Server permission")

    _orig_invite_create = getattr(bot, "on_invite_create", None)
    _orig_invite_delete = getattr(bot, "on_invite_delete", None)

    async def on_invite_create(invite):
        if invite.guild is not None:
            cache.setdefault(invite.guild.id, {})[invite.code] = (
                invite.uses or 0,
                invite.inviter.id if invite.inviter else None,
                getattr(invite, "max_uses", 0) or 0)
        if _orig_invite_create is not None:
            await _orig_invite_create(invite)

    async def on_invite_delete(invite):
        # Do NOT pop the cache here: a single-use invite is deleted by
        # Discord the moment it is used, and this event can arrive
        # before on_member_join -- popping erased the proof and the
        # inviter got no credit. The join diff (refresh) is what
        # removes vanished codes from the cache. Remember WHEN it
        # vanished: an invite adam deleted by hand an hour ago must
        # not be credited to the next joiner.
        if invite.guild is not None:
            deleted_at[(invite.guild.id, invite.code)] = time.time()
        if _orig_invite_delete is not None:
            await _orig_invite_delete(invite)

    original_on_join = bot.on_member_join

    async def on_member_join(member):
        # adam 2026-12-19: Unverified role first, channels appear at once;
        # invite tracking + leaderboard GIF after, in background.
        await original_on_join(member)
        async def _bg():
            try:
                await _track_join(member)
            except Exception as e:
                bot.log(f"[invites] join tracking failed ({type(e).__name__}: {e})")
        asyncio.create_task(_bg())

    async def refresh_leaderboard(guild):
        """Edit the saved leaderboard message in place with fresh numbers
        (adam: it must update by itself when someone invites, like the
        dashboard)."""
        try:
            saved = _cfg(bot, guild.id).get("leaderboard_message") or {}
            channel = guild.get_channel(saved.get("channel_id") or 0)
            if channel is None or not saved.get("id"):
                return
            rows = _leaderboard(bot, guild.id, limit=10)
            gif = await _leaderboard_image(bot, guild, rows)
            try:
                msg = await channel.fetch_message(saved["id"])
            except discord.NotFound:
                # channel deleted+recreated by delete guard (channel_id
                # remapped, message gone): repost instead of dying here
                msg = await channel.send(file=discord.File(
                    io.BytesIO(gif), filename="top-inviters.gif"))
                _cfg(bot, guild.id)["leaderboard_message"] = {
                    "id": msg.id, "channel_id": channel.id}
                bot.persist()
                bot.log(f"[invites] leaderboard reposted in #{channel.name}")
                return
            await msg.edit(attachments=[discord.File(
                io.BytesIO(gif), filename="top-inviters.gif")])
            bot.log(f"[invites] leaderboard auto-updated in {guild.name}")
        except Exception as e:
            bot.log(f"[invites] leaderboard refresh failed: {e}")

    async def _track_join(member):
        guild = member.guild
        # One diff at a time per guild: two simultaneous joins used to
        # read the same "before" and both credit the first inviter
        # whose count went up.
        lock = join_locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            await _track_join_locked(member)

    async def _track_join_locked(member):
        guild = member.guild
        before = cache.get(guild.id)
        after = await refresh(guild)
        inviter_id, code = None, None
        if before is not None and after is not None:
            candidates = []
            for c, (uses, inv, _max) in after.items():
                if uses > before.get(c, (0, None, 0))[0]:
                    candidates.append((inv, c))
            # Single-use / exhausted invite: it vanishes from the list
            # instead of its count going up. Vanished + was at
            # max_uses-1 = this join used its last slot.
            for c, (uses, inv, max_uses) in before.items():
                gone_at = deleted_at.pop((guild.id, c), None)
                recent = gone_at is None or time.time() - gone_at < 120
                if (c not in after and max_uses
                        and uses + 1 >= max_uses and recent):
                    candidates.append((inv, c))
            if len(candidates) == 1:
                inviter_id, code = candidates[0]
            elif len(candidates) > 1:
                bot.log(f"[invites] {member} join matches "
                        f"{len(candidates)} invites, crediting nobody "
                        "instead of guessing the wrong inviter")
        bot.db.conn.execute(
            "INSERT INTO invite_joins(guild, user, inviter, code, ts, left) VALUES(?,?,?,?,?,0)",
            (guild.id, member.id, inviter_id, code, time.time()))
        bot.db.conn.commit()
        await refresh_leaderboard(guild)
        chan_id = _cfg(bot, guild.id).get("channel_id")
        chan = guild.get_channel(chan_id) if chan_id else None
        if chan is None or member.bot:
            return
        inviter = guild.get_member(inviter_id) if inviter_id else None
        embed = discord.Embed(
            title="👋 New member joined",
            description=f"{member.mention} just joined **{guild.name}**!",
            color=discord.Color.from_rgb(*GOLD))
        embed.set_thumbnail(url=member.display_avatar.url)
        if inviter is not None:
            embed.add_field(name="Invited by",
                            value=f"{inviter.mention}\n**{_total(bot, guild.id, inviter.id)}** invites in total",
                            inline=True)
            embed.set_author(name=inviter.display_name, icon_url=inviter.display_avatar.url)
        else:
            embed.add_field(name="Invited by", value="Unknown (vanity link or invite not tracked)",
                            inline=True)
        embed.add_field(name="Members now", value=f"**{guild.member_count}**", inline=True)
        embed.set_footer(text="HERMANOS COMMUNITY • GOGO.333")
        try:
            await chan.send(embed=embed)
        except discord.HTTPException:
            pass

    original_on_remove = bot.on_member_remove

    async def on_member_remove(member):
        try:
            bot.db.conn.execute(
                "UPDATE invite_joins SET left=1 WHERE guild=? AND user=? AND left=0",
                (member.guild.id, member.id))
            bot.db.conn.commit()
        except Exception:
            pass
        await refresh_leaderboard(member.guild)
        await original_on_remove(member)

    bot.on_ready = on_ready
    bot.on_invite_create = on_invite_create
    bot.on_invite_delete = on_invite_delete
    bot.on_member_join = on_member_join
    bot.on_member_remove = on_member_remove

    # -------------------------------------------------------------- commands
    @bot.tree.command(name="invites", description="Show invite stats of a member (with picture)")
    @app_commands.describe(member="Whose invites to show (default: you)")
    @app_commands.guild_only()
    async def invites_cmd(interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        joined, left, bonus = _counts(bot, interaction.guild.id, target.id)
        total = joined - left + bonus
        board = _leaderboard(bot, interaction.guild.id, limit=1000)
        rank = next((i + 1 for i, r in enumerate(board) if r[0] == target.id), None)
        embed = discord.Embed(title=f"📨 Invites of {target.display_name}",
                              color=discord.Color.from_rgb(*GOLD))
        embed.set_author(name=target.display_name, icon_url=target.display_avatar.url)
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="🏆 Total invites", value=f"**{total}**", inline=True)
        embed.add_field(name="✅ Joined", value=f"**{joined}**", inline=True)
        embed.add_field(name="🚪 Left", value=f"**{left}**", inline=True)
        if bonus:
            embed.add_field(name="🎁 Bonus", value=f"**{bonus:+d}**", inline=True)
        if rank:
            embed.add_field(name="📊 Rank", value=f"**#{rank}** of {len(board)}", inline=True)
        inviter_id = _invited_by(bot, interaction.guild.id, target.id)
        inviter = interaction.guild.get_member(inviter_id) if inviter_id else None
        if inviter is not None:
            embed.add_field(name="👋 Invited by", value=inviter.mention, inline=True)
        embed.set_footer(text="HERMANOS COMMUNITY • GOGO.333")
        await interaction.response.send_message(embed=embed)

    async def protect_delete(message):
        """Nobody deletes the leaderboard except the owner (adam): if it
        is deleted by anyone else, GOGO reposts it at once."""
        try:
            if not message.guild:
                return
            cfg = _cfg(bot, message.guild.id)
            saved = cfg.get("leaderboard_message") or {}
            if saved.get("id") != message.id:
                return
            # who deleted it? The audit log lags the delete event, so
            # wait for it (same 1.5s pattern as bot.py) and only trust a
            # FRESH entry for THIS channel: without that, adam deleting
            # it himself reads as "unknown" and GOGO reposts it, so the
            # owner could never delete the leaderboard for good.
            await asyncio.sleep(2)
            executor = None
            try:
                async for entry in message.guild.audit_logs(
                        limit=10, action=discord.AuditLogAction.message_delete):
                    extra = getattr(entry, "extra", None)
                    chan = getattr(extra, "channel", None)
                    fresh = (discord.utils.utcnow()
                             - entry.created_at).total_seconds() < 30
                    if (entry.target and entry.target.id == bot.user.id
                            and fresh
                            and (chan is None
                                 or chan.id == message.channel.id)):
                        executor = entry.user
                        break
            except discord.HTTPException:
                pass
            guild = message.guild
            def _exact_owner(r):
                import re as _re
                plain = _re.sub(r"\s+", " ", _re.sub(
                    r"[^\w ]", " ", _re.sub(r"\[.*?\]", " ", r.name))).strip().lower()
                return plain in ("owner", "hr owner", "co owner")
            is_owner = executor is not None and (
                executor.id == guild.owner_id or any(
                    _exact_owner(r)
                    for r in getattr(guild.get_member(executor.id), "roles", [])))
            if is_owner:
                cfg.pop("leaderboard_message", None)
                bot.persist()
                return
            rows = _leaderboard(bot, guild.id, limit=10)
            gif = await _leaderboard_image(bot, guild, rows)
            channel = guild.get_channel(saved.get("channel_id") or 0) \
                or message.channel
            msg = await channel.send(
                "🛡️ Leaderboard ma kay-tmsa7ch ghir b iden l-owner. "
                "Rja3to likom:",
                file=discord.File(io.BytesIO(gif), filename="top-inviters.gif"))
            cfg["leaderboard_message"] = {"id": msg.id, "channel_id": channel.id}
            bot.persist()
            bot.log(f"[invites] leaderboard deleted by {executor}, reposted")
        except Exception as e:
            bot.log(f"[invites] protect_delete error: {e}")

    bot.invites_protect_delete = protect_delete

    async def on_raw_message_delete(payload):
        # discord.py only fires on_message_delete for CACHED messages;
        # after a restart the cache is empty, so deleting the leaderboard
        # then would go unseen and the protection would look dead.
        # Raw events fire always; skip cached ones (already handled).
        try:
            if payload.cached_message is not None or not payload.guild_id:
                return
            guild = bot.get_guild(payload.guild_id)
            if guild is None:
                return
            saved = _cfg(bot, guild.id).get("leaderboard_message") or {}
            if saved.get("id") != payload.message_id:
                return
            channel = guild.get_channel(payload.channel_id)
            if channel is None:
                return

            class _Deleted:
                pass

            msg = _Deleted()
            msg.guild = guild
            msg.channel = channel
            msg.id = payload.message_id
            await protect_delete(msg)
        except Exception as e:
            bot.log(f"[invites] raw delete protection error: {e}")

    bot.on_raw_message_delete = on_raw_message_delete

    @bot.tree.command(name="invite-leaderboard",
                      description="Top 10 inviters of the server (image card with avatars)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def leaderboard_cmd(interaction: discord.Interaction):
        # This command MOVES the protected leaderboard pointer, so only
        # staff may run it: any member running it elsewhere would leave
        # the real leaderboard stale and unprotected.
        user = interaction.user
        allowed = (user.id == interaction.guild.owner_id
                   or user.guild_permissions.manage_guild
                   or any(_plain_role(r) in ("owner", "hr owner", "co owner",
                                             "founder", "hr founder")
                          for r in getattr(user, "roles", [])))
        if not allowed:
            await interaction.response.send_message(
                "Had l-command ghir l-staff (Manage Server).", ephemeral=True)
            return
        await interaction.response.defer()
        rows = _leaderboard(bot, interaction.guild.id, limit=10)
        png = await _leaderboard_image(bot, interaction.guild, rows)
        msg = await interaction.followup.send(
            file=discord.File(io.BytesIO(png), filename="top-inviters.gif"),
            wait=True)
        cfg = _cfg(bot, interaction.guild.id)
        cfg["leaderboard_message"] = {"id": msg.id,
                                      "channel_id": interaction.channel.id}
        bot.persist()

    @bot.tree.command(name="invites-setup",
                      description="Admin: channel where new-member invite announcements are posted")
    @app_commands.describe(channel="Announcement channel (leave empty to turn announcements off)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def setup_cmd(interaction: discord.Interaction, channel: discord.TextChannel = None):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You need Manage Server.", ephemeral=True)
            return
        cfg = _cfg(bot, interaction.guild.id)
        if channel is None:
            cfg.pop("channel_id", None)
            bot.persist()
            await interaction.response.send_message(
                "✅ Invite announcements are OFF. Tracking keeps working for /invites.",
                ephemeral=True)
            return
        cfg["channel_id"] = channel.id
        bot.persist()
        ok = await refresh(interaction.guild)
        note = "" if ok is not None else (
            "\n⚠️ I cannot read this server's invites yet: give GOGO the **Manage Server** "
            "permission, then restart me.")
        await interaction.response.send_message(
            f"✅ New members will be announced in {channel.mention} with their picture "
            f"and who invited them.{note}", ephemeral=True)

    @bot.tree.command(name="invite-bonus",
                      description="Admin: add or remove bonus invites for a member")
    @app_commands.describe(member="The member", amount="Bonus to add (negative to remove)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def bonus_cmd(interaction: discord.Interaction, member: discord.Member, amount: int):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You need Manage Server.", ephemeral=True)
            return
        bot.db.conn.execute(
            "INSERT INTO invite_bonus(guild, user, amount) VALUES(?,?,?) "
            "ON CONFLICT(guild, user) DO UPDATE SET amount=amount+excluded.amount",
            (interaction.guild.id, member.id, amount))
        bot.db.conn.commit()
        await interaction.response.send_message(
            f"✅ {member.mention} now has **{_total(bot, interaction.guild.id, member.id)}** "
            f"invites in total ({amount:+d} bonus).", ephemeral=True)

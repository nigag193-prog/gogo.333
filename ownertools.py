"""Owner tools: /removeallroles, /voicelock, /shutup, /unshutup, /cleanup.

  /removeallroles   OWNER ONLY (server owner or a member with an Owner role). Removes EVERY role from
                    EVERY member, except members who hold an Owner / Founder role (and bots): they keep
                    their roles. Anyone else who tries gets "ma3andkch permission". A confirm button
                    guards against an accidental run. Roles above GOGO's own role and bot-managed
                    (integration) roles cannot be removed by Discord and are skipped.
  /voicelock on|off Owner / Founder only. While ON, nobody except Owner / Founder role holders may stay
                    in a voice channel: everyone already in voice is disconnected at once, and anyone who
                    joins (or moves into) a voice channel is disconnected immediately, every time.
                    Channels whose name contains "owner" are exempt. Bots are never touched, so /stay
                    keeps working.
  /shutup @user     Staff (Manage Messages) or Owner / Founder. Every message that user sends is deleted
                    at once and GOGO answers "sir hta traba w t3raf thdar 3ad twali tktb" (the answer
                    deletes itself after a few seconds so the channel stays clean). Owner / Founder and
                    bots can never be shut up.
  /unshutup @user   Lifts /shutup; the user can write normally again.
  /cleanup          OWNER ONLY. Deletes the leftover Quran / music channels (and their categories when
                    they become empty) after showing the list and asking for confirmation, and drops the
                    old quran settings from the config. Music and Quran radio were removed from GOGO;
                    this is the one command that takes their clutter out of the server.

State is saved per server in guild_config.json -> "<server id>": {"ownertools": {"voicelock": true/false,
"shutup": [user ids]}}, so the voice lock and the shutup list survive restarts. On startup, if the voice
lock is still ON, voice channels are swept once.
"""
import asyncio
import os
import re

import discord
from discord import app_commands

OWNER_RE = re.compile(r"(owner|اونر|أونر)", re.I)                       # who may run /removeallroles
PROTECTED_RE = re.compile(r"(owner|founder|fonder|مؤسس|اونر|أونر)", re.I)  # never touched (same as protection.py)
OWNER_CHANNEL_RE = re.compile(r"owner", re.I)                            # voice channels exempt from /voicelock
SHUTUP_PHRASE = "sir hta traba w t3raf thdar 3ad twali tktb"
CLUTTER_RE = re.compile(r"quran|music", re.I)                            # leftover Quran / music channels
DENIED = "❌ Ma3andkch permission. Had l-commande ghir l-owner li y9dar y-dirha."
OWNER_PERMS_ROLE = "👑 Owner Perms"   # /giveownerperms role (Administrator)
_RAR_RUNNING = set()                # guild ids where /removeallroles is running


def _cfg(bot, guild):
    return bot.config.setdefault(str(guild.id), {}).setdefault("ownertools", {})


def _has_role(member, pattern):
    return bool(member and any(pattern.search(r.name) for r in member.roles if not r.is_default()))


def _protected(guild, member):
    """Guild owner or Owner / Founder role holder: never kicked from voice, never stripped, never shut up."""
    return bool(member) and (member.id == guild.owner_id or _has_role(member, PROTECTED_RE))


def _is_owner(guild, user):
    """Server owner or Owner role holder (Founder alone is not enough for /removeallroles).
    The "Owner Perms" role (given by /giveownerperms) does NOT count as an Owner role."""
    if user is None:
        return False
    if user.id == guild.owner_id:
        return True
    member = guild.get_member(user.id)
    return bool(member and any(OWNER_RE.search(r.name) and r.name != OWNER_PERMS_ROLE
                               for r in member.roles if not r.is_default()))


def _can_moderate(interaction):
    user = interaction.user
    return _protected(interaction.guild, user) or bool(
        getattr(user, "guild_permissions", None) and user.guild_permissions.manage_messages)


async def _sweep_voice(bot, guild):
    """Disconnect everyone the voice lock applies to. Returns how many were kicked."""
    kicked = 0
    channels = list(guild.voice_channels) + list(getattr(guild, "stage_channels", []) or [])
    for channel in channels:
        if OWNER_CHANNEL_RE.search(channel.name):
            continue
        for member in list(channel.members):
            if member.bot or _protected(guild, member):
                continue
            try:
                await member.move_to(None, reason="GOGO voice lock")
                kicked += 1
            except (discord.Forbidden, discord.HTTPException):
                pass
    return kicked


class _ConfirmRemoveAll(discord.ui.View):
    def __init__(self, bot, invoker_id):
        super().__init__(timeout=60)
        self.bot = bot
        self.invoker_id = invoker_id

    async def interaction_check(self, interaction):
        if interaction.user.id != self.invoker_id:
            await interaction.response.send_message(DENIED, ephemeral=True)
            return False
        return True

    @discord.ui.button(label="✅ Ah, hayid kolchi", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        self.stop()
        await interaction.response.edit_message(
            content="⏳ Kay-t7aydo roles men kolchi... tsennna chwiya, hadchi kay-akhod l-wa9t 3la hsab 3adad members.",
            view=None)
        asyncio.create_task(self._run(interaction))

    @discord.ui.button(label="❌ La, cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        self.stop()
        await interaction.response.edit_message(content="✅ T-cancelat. Ma t7ayed walou.", view=None)

    async def _run(self, interaction):
        guild = interaction.guild
        if guild.id in _RAR_RUNNING:
            try:
                await interaction.edit_original_response(content="⏳ /removeallroles deja khddam f had server.")
            except discord.HTTPException:
                pass
            return
        _RAR_RUNNING.add(guild.id)
        try:
            await self._run_inner(interaction)
        finally:
            _RAR_RUNNING.discard(guild.id)

    def _save_backup(self, guild):
        """Save {member_id: [role_ids]} before touching anything, so the roles can be given back."""
        import json
        import time
        folder = os.path.join(os.environ.get("DATA_DIR") or os.path.dirname(os.path.abspath(__file__)),
                              "backups", str(guild.id))
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"removeallroles_{int(time.time())}.json")
        data = {str(m.id): [r.id for r in m.roles if not r.is_default() and not r.managed]
                for m in guild.members if not m.bot}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return path

    async def _run_inner(self, interaction):
        guild = interaction.guild
        me = guild.me
        try:
            backup_path = await asyncio.to_thread(self._save_backup, guild)
        except OSError as e:
            await interaction.edit_original_response(
                content=f"❌ Ma9drtch ndir backup dyal roles ({e}). Ma t7ayed walou.")
            return
        changed = removed = skipped = failed = 0
        for member in list(guild.members):
            if member.bot or _protected(guild, member):
                skipped += 1
                continue
            roles = [r for r in member.roles
                     if not r.is_default() and not r.managed and me and r < me.top_role]
            if not roles:
                continue
            try:
                await member.remove_roles(*roles, reason=f"GOGO /removeallroles by {interaction.user}")
                changed += 1
                removed += len(roles)
            except (discord.Forbidden, discord.HTTPException):
                failed += 1
            await asyncio.sleep(0.05)                       # stay friendly with Discord rate limits
        text = (f"✅ **Salina.** T7aydo **{removed} roles** men **{changed} members**.\n"
                f"💾 Backup dyal roles: `{os.path.relpath(backup_path)}`\n"
                f"⏭️ {skipped} t-skipaw (Owner / Founder / bots, roles dyalhom b9aw).")
        if failed:
            text += (f"\n⚠️ {failed} members ma t9derch (roles fo9 role dyal GOGO wla permission na9sa). "
                     "Drag role dyal GOGO l-fo9 f Server Settings → Roles w 3awd.")
        try:
            await interaction.edit_original_response(content=text)
        except discord.HTTPException:
            pass
        try:
            await self.bot.event_log(guild, "members", "🧹 Remove all roles",
                                     f"{interaction.user.mention} hayid {removed} roles men {changed} members "
                                     f"(Owner/Founder ma t9assouch).")
        except Exception:
            pass


def _clutter_channels(guild):
    """Channels (and categories) left over from the removed Quran radio / music features."""
    channels = [c for c in guild.channels
                if not isinstance(c, discord.CategoryChannel) and CLUTTER_RE.search(c.name)]
    categories = [c for c in guild.categories if CLUTTER_RE.search(c.name)]
    return channels, categories


class _ConfirmCleanup(discord.ui.View):
    def __init__(self, bot, invoker_id, channels, categories):
        super().__init__(timeout=120)
        self.bot = bot
        self.invoker_id = invoker_id
        self.channel_ids = [c.id for c in channels]
        self.category_ids = [c.id for c in categories]

    async def interaction_check(self, interaction):
        if interaction.user.id != self.invoker_id:
            await interaction.response.send_message(DENIED, ephemeral=True)
            return False
        return True

    @discord.ui.button(label="✅ Ah, hayid kolchi", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        self.stop()
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        deleted, failed = [], []
        for cid in self.channel_ids:
            channel = guild.get_channel(cid)
            if channel is None:
                continue
            try:
                await channel.delete(reason=f"GOGO /cleanup by {interaction.user}: Quran/music removed")
                deleted.append(channel.name)
            except (discord.Forbidden, discord.HTTPException):
                failed.append(channel.name)
        for cid in self.category_ids:                      # categories only once they are empty
            category = guild.get_channel(cid)
            if category is None or category.channels:
                continue
            try:
                await category.delete(reason=f"GOGO /cleanup by {interaction.user}: Quran/music removed")
                deleted.append(category.name)
            except (discord.Forbidden, discord.HTTPException):
                failed.append(category.name)
        cfg = self.bot.config.get(str(guild.id))
        if isinstance(cfg, dict) and cfg.pop("quran", None) is not None:
            self.bot.persist()
        text = "🧹 **Salina.** T7aydo: " + (", ".join(f"`{n}`" for n in deleted) or "walou")
        if failed:
            text += f"\n⚠️ Ma t9derch n-7ayed: {', '.join(failed)} (permission na9sa?)"
        await interaction.followup.send(text, ephemeral=True)
        try:
            await self.bot.event_log(guild, "server", "🧹 Cleanup",
                                     f"{interaction.user.mention} hayid channels dyal Quran/music: "
                                     + (", ".join(deleted) or "walou"))
        except Exception:
            pass

    @discord.ui.button(label="❌ La, cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        self.stop()
        await interaction.response.edit_message(content="✅ T-cancelat. Ma t7ayed walou.", view=None)


async def _owner_perms_executor(guild, member_id, role_ids):
    """Who just added/removed the Owner Perms role, from a FRESH audit
    entry for this member mentioning that role. None when the audit log
    cannot tell (no View Audit Log, or the entry has not landed yet)."""
    for delay in (1.2, 3.0):                       # audit entries land late
        await asyncio.sleep(delay)
        try:
            async for entry in guild.audit_logs(
                    limit=10, action=discord.AuditLogAction.member_role_update):
                if (discord.utils.utcnow() - entry.created_at).total_seconds() > 30:
                    break
                if getattr(entry.target, "id", None) != member_id:
                    continue
                touched = {r.id for side in ("before", "after")
                           for r in (getattr(getattr(entry, side, None), "roles", None) or [])}
                if touched and not (touched & role_ids):
                    continue
                return entry.user
        except discord.HTTPException:
            return None
    return None


async def _owner_perms_guard(bot, before, after):
    """👑 Owner Perms may only change hands through the guild owner:
    /giveownerperms + /removeownerperms (executor = GOGO) or adam himself
    in Discord settings. Without this, anyone with Administrator -- the
    holder included -- could hand the role to a friend in Server Settings
    and bypass "gha owner d server". Unknown executor (audit log
    unreadable) is left alone rather than guessed at, same as the other
    guards; that is why GOGO needs View Audit Log."""
    added = [r for r in after.roles if r not in before.roles and r.name == OWNER_PERMS_ROLE]
    removed = [r for r in before.roles if r not in after.roles and r.name == OWNER_PERMS_ROLE]
    if not added and not removed:
        return
    guild = after.guild
    who = await _owner_perms_executor(guild, after.id, {r.id for r in added + removed})
    if who is None or who.id == guild.owner_id or (bot.user and who.id == bot.user.id):
        return
    try:
        if added:
            await after.remove_roles(*added, reason="Owner Perms: only the server owner may give it")
            result = "hayadtou lih"
        else:
            await after.add_roles(*removed, reason="Owner Perms: only the server owner may take it")
            result = "raj3tou lih"
    except discord.HTTPException as e:
        result = f"ma 9dartch ({e}); khass role dyal GOGO ykon fou9 {OWNER_PERMS_ROLE}"
    bot.log(f"[ownerperms] {who} tried to change {OWNER_PERMS_ROLE} on {after}: {result}")
    try:
        await bot.event_log(guild, "mod", "👑 Owner Perms guard",
                            f"{who.mention} hawel y-badal **{OWNER_PERMS_ROLE}** dyal "
                            f"{after.mention} — {result}. Ghir owner dyal server li y9dar.",
                            0xE74C3C)
    except Exception:
        pass


def register(bot):
    tree = bot.tree

    # Chain onto on_member_update without replacing the handlers other
    # modules (protection, rolesys via bot.py) already installed.
    _orig_member_update = getattr(bot, "on_member_update", None)

    async def _member_update_with_owner_perms_guard(before, after):
        try:
            if _orig_member_update:
                await _orig_member_update(before, after)
        finally:
            asyncio.create_task(_owner_perms_guard(bot, before, after))

    bot.on_member_update = _member_update_with_owner_perms_guard


    @tree.command(name="zidchannel", description="Owner: zid channel chat/voice, category w roles li ychofoha")
    @app_commands.guild_only()
    @app_commands.describe(name="Smiyat channel", type="chat wala voice",
                           category="Category (khalliha khawya ila bghiti bla category)",
                           role="Role wahd li y9dar ychofha (khawi = kolchi ychofha)",
                           role2="Role tani (optional)")
    @app_commands.choices(type=[app_commands.Choice(name="chat", value="text"),
                                app_commands.Choice(name="voice", value="voice")])
    async def zidchannel(interaction: discord.Interaction, name: str,
                         type: app_commands.Choice[str],
                         category: discord.CategoryChannel = None,
                         role: discord.Role = None, role2: discord.Role = None):
        if not _is_owner(interaction.guild, interaction.user):
            await interaction.response.send_message(DENIED, ephemeral=True); return
        guild = interaction.guild
        overwrites = {}
        roles = [r for r in (role, role2) if r]
        if roles:
            overwrites[guild.default_role] = discord.PermissionOverwrite(view_channel=False)
            for r in roles:
                overwrites[r] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True,
                    connect=True, speak=True)
            if guild.me:
                overwrites[guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, connect=True, manage_channels=True)
        try:
            # overwrites=None (no roles picked) keeps the category's own
            # permissions instead of forcing a public channel inside it.
            if type.value == "voice":
                ch = await guild.create_voice_channel(name, category=category, overwrites=overwrites or None, reason="zidchannel")
            else:
                ch = await guild.create_text_channel(name, category=category, overwrites=overwrites or None, reason="zidchannel")
        except discord.HTTPException as e:
            await interaction.response.send_message(f"❌ Ma 9dartch: {e}", ephemeral=True); return
        who = ", ".join(r.mention for r in roles) if roles else "kolchi"
        await interaction.response.send_message(
            f"✅ Zadt {ch.mention} ({type.name})" + (f" f **{category.name}**" if category else "") + f" — kay-chofoha: {who}", ephemeral=True)

    @tree.command(name="removeallroles",
                  description="Owner only: remove every role from everyone (Owner/Founder keep theirs)")
    @app_commands.guild_only()
    async def removeallroles(interaction: discord.Interaction):
        if not _is_owner(interaction.guild, interaction.user):
            await interaction.response.send_message(DENIED, ephemeral=True)
            return
        await interaction.response.send_message(
            "⚠️ **Remove all roles?** Ghadi n-7ayed **ga3 roles** men **ga3 members**.\n"
            "Ghir li 3andhom role **Owner** wla **Founder** (w bots) ghadi y-b9aw b roles dyalhom.\n"
            "Hadchi **ma kay-t-rje3ch** b commande. Met2akked?",
            view=_ConfirmRemoveAll(bot, interaction.user.id), ephemeral=True)

    @tree.command(name="voicelock",
                  description="Owner/Founder: nobody except Owner/Founder may stay in voice while ON")
    @app_commands.describe(state="on = kick everyone out of voice and keep them out, off = back to normal")
    @app_commands.choices(state=[app_commands.Choice(name="on", value="on"),
                                 app_commands.Choice(name="off", value="off")])
    @app_commands.guild_only()
    async def voicelock(interaction: discord.Interaction, state: app_commands.Choice[str]):
        if not _protected(interaction.guild, interaction.user):
            await interaction.response.send_message(DENIED, ephemeral=True)
            return
        cfg = _cfg(bot, interaction.guild)
        cfg["voicelock"] = state.value == "on"
        bot.persist()
        if state.value == "on":
            await interaction.response.defer(ephemeral=True)
            kicked = await _sweep_voice(bot, interaction.guild)
            await interaction.followup.send(
                f"🔒 **Voice lock ON.** T-kharjo **{kicked}** men voice daba. "
                "Ay wahed ghadi y-dkhol l ay voice channel ghadi y-t-kharrej f l-7al, "
                "ghir Owner / Founder w channels dyal owner. Bach t-tfih: `/voicelock off`.",
                ephemeral=True)
        else:
            await interaction.response.send_message(
                "🔓 **Voice lock OFF.** Kolchi y9dar y-dkhol l voice 3adi daba.", ephemeral=True)

    @tree.command(name="shutup", description="Staff: delete every message of a user until /unshutup")
    @app_commands.describe(user="The user whose messages get deleted")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.guild_only()
    async def shutup(interaction: discord.Interaction, user: discord.Member):
        if not _can_moderate(interaction):
            await interaction.response.send_message(DENIED, ephemeral=True)
            return
        if user.bot or _protected(interaction.guild, user):
            await interaction.response.send_message(
                "❌ Ma t9darch t-dir shutup l Owner / Founder wla bot.", ephemeral=True)
            return
        if interaction.user.id != interaction.guild.owner_id and \
                user.top_role >= interaction.user.top_role:
            await interaction.response.send_message(
                "❌ Ma t9darch t-dir shutup l wahd role dyalo fou9 dyalek wla bhalo.",
                ephemeral=True)
            return
        cfg = _cfg(bot, interaction.guild)
        ids = cfg.setdefault("shutup", [])
        if user.id not in ids:
            ids.append(user.id)
            bot.persist()
        await interaction.response.send_message(
            f"🤫 {user.mention} daba ay message ghadi y-sifto ghadi y-tmse7. Bach t-7ayedha: `/unshutup`.",
            ephemeral=True)

    @tree.command(name="unshutup", description="Staff: let a /shutup user write again")
    @app_commands.describe(user="The user who may write again")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.guild_only()
    async def unshutup(interaction: discord.Interaction, user: discord.Member):
        if not _can_moderate(interaction):
            await interaction.response.send_message(DENIED, ephemeral=True)
            return
        if interaction.user.id != interaction.guild.owner_id and \
                user.top_role >= interaction.user.top_role:
            await interaction.response.send_message(
                "❌ Ma t9darch thayad shutup 3la wahd role dyalo fou9 dyalek wla bhalo.",
                ephemeral=True)
            return
        cfg = _cfg(bot, interaction.guild)
        ids = cfg.setdefault("shutup", [])
        if user.id in ids:
            ids.remove(user.id)
            bot.persist()
            await interaction.response.send_message(
                f"✅ {user.mention} y9dar y-kteb 3adi daba.", ephemeral=True)
        else:
            await interaction.response.send_message(
                f"ℹ️ {user.mention} ma kanch f shutup.", ephemeral=True)

    # adam 2026-12-16: permission to TALK TO GOGO like the owner (owner
    # commands in Darija), NOT server Administrator. Guild owner only.
    @tree.command(name="giveownerperms",
                  description="Owner only: let a user give GOGO owner commands like you")
    @app_commands.describe(user="The user who may command GOGO like the owner")
    @app_commands.guild_only()
    async def giveownerperms(interaction: discord.Interaction, user: discord.Member):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message(DENIED, ephemeral=True)
            return
        if user.bot:
            await interaction.response.send_message("❌ Ma t9darch t-3tiha l bot.", ephemeral=True)
            return
        cfg = _cfg(bot, interaction.guild)
        ids = cfg.setdefault("gogo_owners", [])
        if user.id not in ids:
            ids.append(user.id)
            bot.persist()
        await interaction.response.send_message(
            f"👑 {user.mention} wlla y9dar y-hdar m3a GOGO w y-3tih commandes bhalek. "
            "Ma 3andoch Administrator dyal server. Bach t-hayadha: `/removeownerperms`.",
            ephemeral=True)

    @tree.command(name="removeownerperms",
                  description="Owner only: user may no longer command GOGO like the owner")
    @app_commands.describe(user="The user who loses GOGO owner-command permission")
    @app_commands.guild_only()
    async def removeownerperms(interaction: discord.Interaction, user: discord.Member):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message(DENIED, ephemeral=True)
            return
        cfg = _cfg(bot, interaction.guild)
        ids = cfg.setdefault("gogo_owners", [])
        if user.id in ids:
            ids.remove(user.id)
            bot.persist()
            await interaction.response.send_message(
                f"✅ {user.mention} ma b9ach y9dar y-commandi GOGO bhalek.", ephemeral=True)
        else:
            await interaction.response.send_message(
                f"ℹ️ {user.mention} ma 3andoch had permission.", ephemeral=True)

    @tree.command(name="cleanup",
                  description="Owner only: delete the leftover Quran/music channels from the server")
    @app_commands.guild_only()
    async def cleanup(interaction: discord.Interaction):
        if not _is_owner(interaction.guild, interaction.user):
            await interaction.response.send_message(DENIED, ephemeral=True)
            return
        channels, categories = _clutter_channels(interaction.guild)
        if not channels and not categories:
            await interaction.response.send_message(
                "✅ Ma kayn walou dyal Quran/music f server. N9i deja.", ephemeral=True)
            return
        listing = "\n".join(f"• {c.mention} (`{c.name}`)" for c in channels)
        listing += "".join(f"\n• category `{c.name}` (ila wellat khawya)" for c in categories)
        await interaction.response.send_message(
            "🧹 **Cleanup:** ghadi n-7ayed had channels dyal Quran/music:\n" + listing
            + "\nHadchi **ma kay-t-rje3ch**. Met2akked?",
            view=_ConfirmCleanup(bot, interaction.user.id, channels, categories), ephemeral=True)

    # ---- voice lock enforcement: instant kick on join / move ----------------
    _orig_voice = bot.on_voice_state_update

    async def _on_voice_state_update(member, before, after):
        try:
            guild = member.guild
            if (after.channel is not None and not member.bot
                    and not OWNER_CHANNEL_RE.search(after.channel.name)
                    and not _protected(guild, member)
                    and (bot.config.get(str(guild.id)) or {}).get("ownertools", {}).get("voicelock")):
                asyncio.create_task(_kick(member))
        except Exception:
            pass
        await _orig_voice(member, before, after)

    async def _kick(member):
        try:
            await member.move_to(None, reason="GOGO voice lock")
        except (discord.Forbidden, discord.HTTPException):
            pass

    bot.on_voice_state_update = _on_voice_state_update

    # ---- shutup enforcement: delete + phrase, nothing else runs ------------
    _orig_message = bot.on_message

    async def _on_message(message):
        try:
            if (message.guild and not message.author.bot
                    and message.author.id in
                    (bot.config.get(str(message.guild.id)) or {}).get("ownertools", {}).get("shutup", [])
                    and not _protected(message.guild, message.author)):
                try:
                    await message.delete()
                except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                    pass
                try:
                    await message.channel.send(f"{message.author.mention} {SHUTUP_PHRASE}", delete_after=5)
                except (discord.Forbidden, discord.HTTPException):
                    pass
                return                                   # no XP, no commands, no AI for this user
        except Exception:
            pass
        await _orig_message(message)

    bot.on_message = _on_message

    # ---- after a restart, a still-ON voice lock sweeps voice once ----------
    _orig_ready = bot.on_ready

    async def _on_ready():
        await _orig_ready()
        for guild in bot.guilds:
            if (bot.config.get(str(guild.id)) or {}).get("ownertools", {}).get("voicelock"):
                asyncio.create_task(_sweep_voice(bot, guild))

    bot.on_ready = _on_ready

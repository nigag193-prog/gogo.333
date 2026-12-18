"""Self-service roles for ANY server: /get role, /get config, /get panel, /get emoji.

  /get role     Everyone. A private menu: pick the roles you want to get (or drop).
  /get config   Admins (Manage Roles). GOGO lists EVERY role of the server, sorted and labelled, and you choose which ones
                members may claim. Then it can post a public panel with reactions.
  /get panel    Admins. Posts (or moves) the public REACTION panel in the current channel:
                an embed "REACT TO GET YOUR ROLE" with one line per role ("emoji | @role"),
                a HERMANOS COMMUNITY banner, and one reaction per role. React to get a
                role, remove your reaction to drop it again. Max 20 roles per panel
                (Discord reaction limit); more roles stay available via /get role.
  /get emoji    Admins. Set the emoji of one role on the reaction panel:
                /get emoji                    (no role) opens a menu with EVERY self-service
                role, 25 per page — pick one, then type its emoji in a popup.
                /get emoji role:Team emoji:✅  (unicode emoji, or a custom server emoji
                like <:name:123456789>). The role option is a searchable text field: typing
                a name lists every matching role (Discord's own role picker only shows 10
                roles, and it cannot be searched). Without a chosen emoji, a popup asks
                for one. Without a chosen emoji, a default one is used on the panel.

Every role is classified:
   ✅ normal         anybody with Manage Roles can offer it
   ⚠️ powerful       has permissions like Kick/Ban/Manage...: ONLY THE SERVER OWNER can offer it (clearly marked)
   ⛔ not possible   Administrator roles (never offered), bot-managed roles, and roles ABOVE GOGO's role (Discord forbids it;
                     move GOGO's role up and they appear)
Saved per server in guild_config.json -> "<server id>": {"getrole": {"role_ids": [...], "risky_ok": [...],
"emojis": {"<role id>": "<emoji>"}, "channel_id": ..., "message_id": ...}}
Servers that never ran /get config keep the previous behaviour, so nothing breaks. Every click re-checks the role.
"""
import re
from pathlib import Path

import discord
from discord import app_commands

PAGE = 25                                         # options of one Discord select menu
MAX_ROLES = 100                                   # 4 select menus in the /get role menu
REACT_MAX = 20                                    # Discord allows at most 20 reactions per message
PANEL_COLOR = 0xFFD700                            # gold (HERMANOS COMMUNITY banner colour)
BANNER_FILE = Path(__file__).resolve().parent / "hermanos_banner.png"
DEFAULT_EMOJIS = ["✅", "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣",
                  "🔟", "⭐", "🎮", "🎵", "🎨", "📚", "💎", "🔥", "🌟", "💜"]
HARD_BLOCK = ("administrator",)
RISKY = ("manage_guild", "manage_roles", "manage_channels", "manage_messages", "manage_webhooks", "manage_nicknames",
         "manage_expressions", "manage_emojis_and_stickers", "manage_threads", "manage_events", "kick_members", "ban_members",
         "moderate_members", "mention_everyone", "view_audit_log", "move_members", "mute_members", "deafen_members",
         "view_guild_insights")


# ---------------------------------------------------------------- classification
def is_system_role(role):
    """Roles GOGO manages itself (XP ladder / HR XP, warns, Voice Ghost):
    earned or imposed, never self-claimable, even if an admin ticked them
    in /get config by mistake. The XP grant guard trusts the bot itself,
    so a claim here would stick."""
    plain = re.sub(r"[^\w ]", "", role.name).strip().lower()
    return (role.name == "⭐ HR XP" or re.match(r"⭐\s*Level\s*\d+", role.name)
            or re.match(r"⚠️\s*Warn\s*\d*", role.name) or role.name == "👻 Ghost"
            or plain in ("owner", "founder", "owner perms")
            or "owner" in plain.split() or "founder" in plain.split())


def risk(role):
    if is_system_role(role):
        return "blocked"
    p = role.permissions
    if any(getattr(p, x, False) for x in HARD_BLOCK):
        return "blocked"
    return "risky" if any(getattr(p, x, False) for x in RISKY) else "safe"


def giveable(guild, role):
    """Can GOGO technically give this role? (Discord rules)"""
    me = guild.me
    return not (role.is_default() or role.managed or me is None or role >= me.top_role)


def survey(guild):
    """{'safe': [...], 'risky': [...], 'blocked': [...], 'above': [...], 'managed': [...]} (highest role first)"""
    out = {"safe": [], "risky": [], "blocked": [], "above": [], "managed": []}
    for r in sorted(guild.roles, key=lambda x: x.position, reverse=True):
        if r.is_default():
            continue
        if r.managed:
            out["managed"].append(r)
        elif not giveable(guild, r):
            out["above"].append(r)
        else:
            out[risk(r)].append(r)
    return out


def safe_role(guild, role):                       # kept for compatibility
    return giveable(guild, role) and risk(role) == "safe"


def candidates(guild):
    return survey(guild)["safe"]


def hidden_count(guild):
    s = survey(guild)
    return len(s["risky"]) + len(s["blocked"]) + len(s["above"]) + len(s["managed"])


def is_owner(guild, user):
    if user.id == guild.owner_id:
        return True
    try:
        import owner_ai
        return owner_ai.is_owner(guild, user)
    except Exception:
        return False


def allowed_roles(bot, guild):
    """The roles members can claim here: the admin's choice, else the old built-in list (if the server has one)."""
    cfg = (bot.config.get(str(guild.id)) or {})
    g = cfg.get("getrole") or {}
    if g.get("role_ids") is not None:
        ok = set(int(i) for i in g.get("risky_ok") or [])
        out = []
        for i in g["role_ids"]:
            r = guild.get_role(int(i))
            if r is None or not giveable(guild, r):
                continue
            kind = risk(r)
            if kind == "safe" or (kind == "risky" and r.id in ok):
                out.append(r)
        return out
    try:
        import rolesys
        return list(rolesys.giveable_roles(guild, bot.gcfg(guild)))
    except Exception:
        return []


def _stored_emojis(bot, guild):
    """{"<role id>": "<emoji>"} chosen by an admin with /get emoji (may be empty)."""
    cfg = (bot.config.get(str(guild.id)) or {}).get("getrole") or {}
    out = {}
    for k, v in (cfg.get("emojis") or {}).items():
        if isinstance(v, str) and v.strip():
            out[str(k)] = v.strip()
    return out


def _panel_pairs(bot, guild, roles):
    """[(role, emoji)] for the reaction panel, at most REACT_MAX, emojis never repeated.

    An admin-chosen emoji wins; otherwise the next unused default emoji is used.
    A stored emoji already used by an earlier role falls back to a default one.
    """
    stored = _stored_emojis(bot, guild)
    used, pairs, default_i = set(), [], 0
    for role in roles[:REACT_MAX]:
        emoji = stored.get(str(role.id))
        if emoji is None or emoji in used:
            while default_i < len(DEFAULT_EMOJIS) and DEFAULT_EMOJIS[default_i] in used:
                default_i += 1
            emoji = DEFAULT_EMOJIS[default_i] if default_i < len(DEFAULT_EMOJIS) else "✅"
            default_i += 1
        used.add(emoji)
        pairs.append((role, emoji))
    return pairs


_CUSTOM_EMOJI_RE = re.compile(r"^<(?P<animated>a?):(?P<name>[A-Za-z0-9_]{2,32}):(?P<id>\d+)>$")


def parse_emoji(text, guild):
    """Validate an admin's emoji choice. Returns (emoji_str, None) or (None, error)."""
    text = (text or "").strip()
    if not text:
        return None, "Give me an emoji, for example ✅ or a custom server emoji."
    m = _CUSTOM_EMOJI_RE.match(text)
    if m:
        emoji = guild.get_emoji(int(m.group("id")))
        if emoji is None:
            return None, "That custom emoji is not from this server. Use an emoji of this server, or a normal emoji like ✅."
        return (f"<a:{emoji.name}:{emoji.id}>" if emoji.animated else f"<:{emoji.name}:{emoji.id}>"), None
    if text.startswith("<"):
        return None, "That does not look like an emoji. Paste a normal emoji (✅) or a custom one from this server (<:name:123…>)."
    if len(text) > 10 or any(c.isspace() for c in text):
        return None, "Use a single emoji, for example ✅."
    if all(ord(c) < 128 and (c.isalnum() or c in "_-") for c in text):
        return None, "That looks like plain text, not an emoji. Paste a real emoji, for example ✅."
    return text, None


# ---------------------------------------------------------------- member side
async def toggle(bot, interaction, role_ids):
    """Give the roles the member does not have, remove the ones he has. Only roles on the list are touched."""
    guild, member = interaction.guild, interaction.user
    allowed = {r.id: r for r in allowed_roles(bot, guild)}
    added, removed, refused = [], [], []
    for rid in role_ids:
        role = allowed.get(int(rid))
        if role is None or not giveable(guild, role) or risk(role) == "blocked":
            refused.append(str(rid))
            continue
        try:
            if role in member.roles:
                await member.remove_roles(role, reason="/get role self-service")
                removed.append(role.name)
            else:
                await member.add_roles(role, reason="/get role self-service")
                added.append(role.name)
        except discord.HTTPException:
            refused.append(role.name)
    lines = []
    if added:
        lines.append("✅ **Added:** " + ", ".join(added))
    if removed:
        lines.append("➖ **Removed:** " + ", ".join(removed))
    if refused:
        lines.append("⚠️ **Not available any more:** " + ", ".join(refused) + " (ask an admin to run `/get config`).")
    await interaction.response.send_message("\n".join(lines) or "Nothing changed.", ephemeral=True)
    if added or removed:
        try:
            await bot.event_log(guild, "members", "🎭 Self-service roles",
                                f"{member.mention}: " + "; ".join(x for x in (
                                    "+ " + ", ".join(added) if added else "", "- " + ", ".join(removed) if removed else "") if x), 0x9B59B6)
        except Exception:
            pass


def _options(roles, member=None):
    out = []
    for r in roles:
        desc = None
        if member is not None:
            desc = "✅ You have it: select to drop it" if r in member.roles else "Select to get it"
        out.append(discord.SelectOption(label=r.name[:100], value=str(r.id), description=desc))
    return out


def panel_embed(pairs, guild=None):
    """Reaction panel embed: "REACT TO GET YOUR ROLE", one "emoji | @role" line per role.

    pairs: [(role, emoji)] from _panel_pairs(). The HERMANOS COMMUNITY banner is
    attached as an image by post_panel/refresh_panel (attachment://hermanos_banner.png).
    """
    lines = [f"{emoji}  |  {role.mention}" for role, emoji in pairs]
    emb = discord.Embed(title="REACT TO GET YOUR ROLE", color=PANEL_COLOR,
                        description="\n".join(lines) or "None yet.")
    emb.description += ("\n\nReact to get a role — remove your reaction to drop it again.")
    emb.set_footer(text="HERMANOS COMMUNITY • Self-service roles • powered by GOGO")
    if BANNER_FILE.is_file():
        emb.set_image(url="attachment://hermanos_banner.png")
    return emb


class ClaimSelect(discord.ui.Select):
    """One select menu (max 25 roles). Used by the public panel (custom_id) and by /get role (private)."""

    def __init__(self, bot, roles=None, member=None, custom_id=None, index=0, total=1):
        self.bot = bot
        opts = _options(roles, member) if roles else [discord.SelectOption(label="(roles)", value="0")]
        label = "🎭 Choose your roles" + (f" ({index + 1}/{total})" if total > 1 else "")
        extra = {"custom_id": custom_id} if custom_id else {}       # discord.py refuses custom_id=None: leave it out
        super().__init__(placeholder=label, min_values=1, max_values=max(1, len(opts)), options=opts, **extra)

    async def callback(self, interaction):
        await toggle(self.bot, interaction, self.values)


def _selects(bot, roles, member=None, persistent=False):
    chunks = [roles[i:i + PAGE] for i in range(0, min(len(roles), MAX_ROLES), PAGE)] or [[]]
    out = []
    for i, chunk in enumerate(chunks):
        out.append(ClaimSelect(bot, chunk, member, custom_id=f"gogo:get:panel{i}" if persistent else None, index=i, total=len(chunks)))
    return out


class PanelView(discord.ui.View):
    def __init__(self, bot, roles=None):
        super().__init__(timeout=None)
        if roles:
            for s in _selects(bot, roles, persistent=True):
                self.add_item(s)
        else:                                       # the copy registered at start-up: it only needs the 4 custom ids
            for i in range(MAX_ROLES // PAGE):
                self.add_item(ClaimSelect(bot, None, custom_id=f"gogo:get:panel{i}"))


# ---------------------------------------------------------------- admin side
def can_configure(user):
    p = user.guild_permissions
    return p.administrator or p.manage_roles or p.manage_guild


class ConfigView(discord.ui.View):
    def __init__(self, bot, guild, user, selected, page=0):
        super().__init__(timeout=600)
        self.bot, self.guild, self.owner_id, self.page = bot, guild, user.id, page
        self.is_owner = is_owner(guild, user)
        self.survey = survey(guild)
        self.pool = self.survey["safe"] + (self.survey["risky"] if self.is_owner else [])
        self.pool.sort(key=lambda r: r.position, reverse=True)
        risky_ids = {r.id for r in self.survey["risky"]}
        self.selected = set(selected)
        # powerful roles chosen earlier by the owner stay untouched when a normal admin edits the list
        self.locked = set() if self.is_owner else {i for i in self.selected if i in risky_ids}
        self.selected -= self.locked
        self.pages = max(1, (len(self.pool) + PAGE - 1) // PAGE)
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        chunk = self.pool[self.page * PAGE:(self.page + 1) * PAGE]
        risky_ids = {r.id for r in self.survey["risky"]}
        if chunk:
            sel = discord.ui.Select(placeholder=f"Roles members may claim (page {self.page + 1}/{self.pages})", min_values=0,
                                    max_values=len(chunk),
                                    options=[discord.SelectOption(label=r.name[:100], value=str(r.id), default=r.id in self.selected,
                                                                  description="⚠️ Powerful permissions (owner choice)" if r.id in risky_ids else None)
                                             for r in chunk])
            sel.callback = self.on_select
            self.add_item(sel)
        for label, style, cb, disabled in (("◀", discord.ButtonStyle.secondary, self.on_prev, self.page <= 0),
                                           ("▶", discord.ButtonStyle.secondary, self.on_next, self.page >= self.pages - 1),
                                           ("💾 Save", discord.ButtonStyle.success, self.on_save, False),
                                           ("📢 Save & post panel here", discord.ButtonStyle.primary, self.on_post, False),
                                           ("🧹 Clear", discord.ButtonStyle.danger, self.on_clear, False)):
            b = discord.ui.Button(label=label, style=style, disabled=disabled)
            b.callback = cb
            self.add_item(b)

    def text(self):
        s = self.survey
        names = [("⚠️" if r in s["risky"] else "") + r.name for r in self.pool if r.id in self.selected]
        total = sum(len(v) for v in s.values())
        lines = ["**Self-service roles: configuration**",
                 f"I scanned **{total}** role(s) of this server:",
                 f"✅ **{len(s['safe'])}** normal" + (f" · ⚠️ **{len(s['risky'])}** powerful" +
                                                      (" (you can offer them: marked ⚠️)" if self.is_owner else " (only the server owner can offer them)") if s["risky"] else "")]
        if s["above"]:
            lines.append(f"⛔ **{len(s['above'])}** above my role, I cannot give them: " + ", ".join(r.name for r in s["above"][:8])
                         + ("…" if len(s["above"]) > 8 else "") + "\n   ↳ move my role **up** in Server Settings → Roles to see them here.")
        if s["blocked"]:
            lines.append(f"⛔ **{len(s['blocked'])}** Administrator role(s), never offered: " + ", ".join(r.name for r in s["blocked"][:5]))
        if s["managed"]:
            lines.append(f"🤖 **{len(s['managed'])}** bot-managed role(s), skipped.")
        if self.locked:
            lines.append(f"🔒 {len(self.locked)} powerful role(s) set by the owner are kept as they are.")
        lines.append(f"\n**Selected ({len(self.selected) + len(self.locked)}/{MAX_ROLES}):** " + (", ".join(names)[:600] or "*none*"))
        lines.append("\nSet an emoji per role with `/get emoji` — react to get a role, react again to drop it. The panel holds at most 20 roles.")
        return "\n".join(lines)[:1990]

    async def _guard(self, interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the admin who opened this menu can use it.", ephemeral=True)
            return False
        return True

    async def on_select(self, interaction):
        if not await self._guard(interaction):
            return
        chunk_ids = {r.id for r in self.pool[self.page * PAGE:(self.page + 1) * PAGE]}
        picked = {int(v) for v in interaction.data.get("values", []) if str(v).isdigit()} & chunk_ids   # only what this page offers
        self.selected = (self.selected - chunk_ids) | picked
        self.rebuild()
        await interaction.response.edit_message(content=self.text(), view=self)

    async def on_prev(self, interaction):
        if await self._guard(interaction):
            self.page = max(0, self.page - 1)
            self.rebuild()
            await interaction.response.edit_message(content=self.text(), view=self)

    async def on_next(self, interaction):
        if await self._guard(interaction):
            self.page = min(self.pages - 1, self.page + 1)
            self.rebuild()
            await interaction.response.edit_message(content=self.text(), view=self)

    async def on_clear(self, interaction):
        if await self._guard(interaction):
            self.selected = set()
            self.rebuild()
            await interaction.response.edit_message(content=self.text(), view=self)

    def _save(self):
        risky_ids = {r.id for r in self.survey["risky"]}
        total = self.selected | self.locked
        if not self.is_owner:                                    # a normal admin can never add a powerful role
            total = {i for i in total if i not in risky_ids or i in self.locked}
        if len(total) > MAX_ROLES:
            return False
        cfg = self.bot.config.setdefault(str(self.guild.id), {})
        old = cfg.get("getrole") or {}
        risky_ids = {r.id for r in self.survey["risky"]}
        ordered = [r.id for r in sorted(self.guild.roles, key=lambda x: x.position, reverse=True) if r.id in total]
        emojis = {str(k): v for k, v in (old.get("emojis") or {}).items() if int(k) in set(ordered)}
        cfg["getrole"] = {**old, "role_ids": ordered, "risky_ok": [i for i in ordered if i in risky_ids],
                          "emojis": emojis}
        self.bot.persist()
        return True

    async def on_save(self, interaction):
        if not await self._guard(interaction):
            return
        if not self._save():
            await interaction.response.send_message(f"Please choose at most {MAX_ROLES} roles.", ephemeral=True)
            return
        await refresh_panel(self.bot, self.guild)
        done = self.bot.config[str(self.guild.id)]["getrole"].get("message_id")
        await interaction.response.edit_message(content="✅ Saved. Members can now use `/get role`." + (
            " The public panel was updated." if done else
            " Use **Save & post panel here** (or `/get panel`) to add a public menu to a channel."), view=None)

    async def on_post(self, interaction):
        if not await self._guard(interaction):
            return
        if not self._save():
            await interaction.response.send_message(f"Please choose at most {MAX_ROLES} roles.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        msg = await post_panel(self.bot, self.guild, interaction.channel)
        await interaction.edit_original_response(content=msg, view=None)


def _banner():
    """discord.File for the HERMANOS COMMUNITY banner, or None if it is missing."""
    _ensure_banner()
    return discord.File(str(BANNER_FILE), filename="hermanos_banner.png") if BANNER_FILE.is_file() else None


def _ensure_banner():
    """Generate hermanos_banner.png on the server if it is not in the repo.

    The PNG is a binary file, so it is not committed with the code — the bot
    draws it itself the first time a panel is posted (Pillow is already a
    dependency). Gold "HERMANOS COMMUNITY" on a dark purple gradient.
    """
    if BANNER_FILE.is_file():
        return
    try:
        from PIL import Image, ImageDraw, ImageFont
        w, h = 900, 150
        top, bottom = (38, 16, 68), (16, 8, 34)
        img = Image.new("RGB", (w, h))
        px = img.load()
        for y in range(h):
            t = y / max(1, h - 1)
            col = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
            for x in range(w):
                px[x, y] = col
        d = ImageDraw.Draw(img)
        gold = (255, 215, 0)
        d.rectangle([4, 4, w - 5, h - 5], outline=(120, 90, 0), width=2)
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 52)
        except Exception:
            font = ImageFont.load_default()
        text = "HERMANOS COMMUNITY"
        bbox = d.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        x, y = (w - tw) // 2 - bbox[0], (h - th) // 2 - bbox[1] - 6
        d.text((x + 3, y + 3), text, font=font, fill=(0, 0, 0))
        d.text((x, y), text, font=font, fill=gold)
        d.line([(w // 2 - 180, y + th + 12), (w // 2 + 180, y + th + 12)], fill=gold, width=3)
        img.save(str(BANNER_FILE))
    except Exception:
        pass


async def _add_panel_reactions(bot, msg, pairs):
    """Add the panel reactions one by one. Returns [emoji, ...] that failed."""
    failed = []
    for _role, emoji in pairs:
        try:
            await msg.add_reaction(emoji)
        except discord.HTTPException:
            failed.append(emoji)
            bot.log(f"[getroles] could not add reaction {emoji!r} to the panel (bad/unknown emoji?)")
    return failed


async def post_panel(bot, guild, channel):
    """Post the REACTION panel: embed + HERMANOS banner + one reaction per role."""
    roles = allowed_roles(bot, guild)
    if not roles:
        return "⚠️ No roles are selected yet. Run `/get config` first."
    pairs = _panel_pairs(bot, guild, roles)
    banner = _banner()
    try:
        msg = await channel.send(embed=panel_embed(pairs, guild),
                                 file=banner) if banner else await channel.send(embed=panel_embed(pairs, guild))
    except discord.HTTPException as e:
        return f"❌ I could not post in {channel.mention}: {e}"
    failed = await _add_panel_reactions(bot, msg, pairs)
    cfg = bot.config.setdefault(str(guild.id), {}).setdefault("getrole", {})
    old = (cfg.get("channel_id"), cfg.get("message_id"))
    cfg["channel_id"], cfg["message_id"] = channel.id, msg.id
    bot.persist()
    if old[1] and old[0] == channel.id:                                  # replace the previous panel of this channel
        try:
            prev = await channel.fetch_message(old[1])
            await prev.delete()
        except discord.HTTPException:
            pass
    note = ""
    if len(roles) > REACT_MAX:
        note += (f"\n⚠️ Only the first {REACT_MAX} roles fit in a reaction panel (Discord limit). "
                 f"The other {len(roles) - REACT_MAX} role(s) are still available via `/get role`.")
    if failed:
        note += f"\n⚠️ I could not add these reaction(s): {' '.join(failed)} — check them with `/get emoji`."
    return f"✅ Reaction panel posted in {channel.mention}.{note}"


async def refresh_panel(bot, guild):
    """Re-render the panel after /get config or /get emoji: new embed, fresh reactions."""
    cfg = (bot.config.get(str(guild.id)) or {}).get("getrole") or {}
    ch = guild.get_channel(int(cfg["channel_id"])) if cfg.get("channel_id") else None
    if ch is None or not cfg.get("message_id"):
        return
    roles = allowed_roles(bot, guild)
    pairs = _panel_pairs(bot, guild, roles)
    try:
        msg = await ch.fetch_message(int(cfg["message_id"]))
        banner = _banner()
        if banner:
            await msg.edit(embed=panel_embed(pairs, guild), attachments=[banner], view=None)
        else:
            await msg.edit(embed=panel_embed(pairs, guild), view=None)
        try:
            await msg.clear_reactions()
        except discord.HTTPException:
            pass
        await _add_panel_reactions(bot, msg, pairs)
    except discord.HTTPException:
        pass


async def _handle_reaction(bot, payload, adding):
    """React = get the role, remove the reaction = drop it again."""
    if not payload.guild_id:
        return
    guild = bot.get_guild(payload.guild_id)
    if guild is None:
        return
    cfg = (bot.config.get(str(guild.id)) or {}).get("getrole") or {}
    if int(cfg.get("message_id") or 0) != payload.message_id:
        return                                              # not the reaction panel
    if bot.user is not None and payload.user_id == bot.user.id:
        return                                              # the bot's own panel reactions
    pairs = _panel_pairs(bot, guild, allowed_roles(bot, guild))
    role = next((r for r, e in pairs if str(payload.emoji) == e), None)
    if role is None:
        return                                              # reaction is not one of the panel emojis
    member = guild.get_member(payload.user_id)
    if member is None:
        try:
            member = await guild.fetch_member(payload.user_id)
        except discord.HTTPException:
            return
    if member is None or member.bot:
        return
    if not giveable(guild, role) or risk(role) == "blocked":
        return
    try:
        if adding:
            if role in member.roles:
                return
            await member.add_roles(role, reason="/get panel reaction")
            change = f"+ {role.name}"
        else:
            if role not in member.roles:
                return
            await member.remove_roles(role, reason="/get panel reaction removed")
            change = f"- {role.name}"
    except discord.HTTPException:
        return
    try:
        await bot.event_log(guild, "members", "🎭 Self-service roles",
                            f"{member.mention}: {change}", 0x9B59B6, member=member)
    except Exception:
        pass


# ---------------------------------------------------------------- /get emoji
def _sorted_allowed_roles(bot, guild):
    """The self-service roles, highest role first (the order /get config saves them in)."""
    return sorted(allowed_roles(bot, guild), key=lambda r: r.position, reverse=True)


async def role_autocomplete(interaction: discord.Interaction, current: str):
    """Search ALL self-service roles by name, up to 25 (Discord's limit for suggestions).

    Discord's own role picker only shows 10 roles and cannot be searched — and
    discord.py refuses autocomplete on a discord.Role option entirely
    ("autocomplete is only supported for integer, string, or number option
    types"), so /get emoji takes the role as a searchable text field instead:
    typing a name lists every matching role, and the value is the role id.
    """
    guild = interaction.guild
    if guild is None:
        return []
    roles = _sorted_allowed_roles(interaction.client, guild)
    needle = (current or "").strip().lower()
    if needle:
        roles = [r for r in roles if needle in r.name.lower()]
    return [app_commands.Choice(name=r.name[:100], value=str(r.id)) for r in roles[:25]]


def _resolve_role_param(bot, guild, value):
    """Turn the /get emoji role text back into a Role: an id from a suggestion,
    or a role name typed by hand. Returns None if nothing matches."""
    value = (value or "").strip()
    if not value:
        return None
    if value.isdigit():
        role = guild.get_role(int(value))
        if role is not None:
            return role
    lowered = value.lower()
    for role in guild.roles:
        if role.name.lower() == lowered:
            return role
    return None


async def _save_role_emoji(bot, guild, role, emoji_str):
    """Save one role's emoji, persist the config and refresh the panel. Returns the confirmation text."""
    cfg = bot.config.setdefault(str(guild.id), {}).setdefault("getrole", {})
    cfg.setdefault("emojis", {})[str(role.id)] = emoji_str
    bot.persist()
    await refresh_panel(bot, guild)
    panel = bot.config[str(guild.id)]["getrole"].get("message_id")
    return (f"✅ {emoji_str} is now the emoji for {role.mention}." +
            (" The panel was updated." if panel else " Use `/get panel` to post the panel."))


class EmojiModal(discord.ui.Modal):
    """Type the emoji for one role (opened from the /get emoji menu, or from /get emoji <role>)."""

    def __init__(self, bot, guild, role, default_emoji=None):
        super().__init__(title=("Emoji for " + role.name)[:45])
        self.bot, self.guild, self.role = bot, guild, role
        self.emoji_input = discord.ui.TextInput(
            label="Emoji", placeholder="✅ or <:name:123…>",
            default=default_emoji, required=True, max_length=64,
            style=discord.TextStyle.short)
        self.add_item(self.emoji_input)

    async def on_submit(self, interaction: discord.Interaction):
        if not can_configure(interaction.user):
            await interaction.response.send_message("You need the **Manage Roles** permission.", ephemeral=True)
            return
        emoji_str, error = parse_emoji(self.emoji_input.value, self.guild)
        if error:
            await interaction.response.send_message(f"❌ {error}", ephemeral=True)
            return
        await interaction.response.send_message(
            await _save_role_emoji(self.bot, self.guild, self.role, emoji_str), ephemeral=True)


class EmojiRoleView(discord.ui.View):
    """Pick one of ALL self-service roles (25 per page), then a popup asks for the emoji.

    This is the fix for Discord's role picker only showing 10 roles: the bot
    shows the roles itself, paginated, so all ~30 of them are reachable.
    """

    def __init__(self, bot, guild, user_id, default_emoji=None, page=0):
        super().__init__(timeout=300)
        self.bot, self.guild, self.owner_id = bot, guild, user_id
        self.default_emoji = default_emoji
        self.roles = _sorted_allowed_roles(bot, guild)
        self.pages = max(1, (len(self.roles) + PAGE - 1) // PAGE)
        self.page = min(max(0, page), self.pages - 1)
        self.rebuild()

    def text(self):
        return ("🎭 **Choose a role to set its emoji**\n"
                f"All {len(self.roles)} self-service roles are here, 25 per page — pick one, then type its emoji.")

    def rebuild(self):
        self.clear_items()
        chunk = self.roles[self.page * PAGE:(self.page + 1) * PAGE]
        if chunk:
            sel = discord.ui.Select(
                placeholder=f"Choose a role (page {self.page + 1}/{self.pages} — {len(self.roles)} roles)",
                min_values=1, max_values=1,
                options=[discord.SelectOption(label=r.name[:100], value=str(r.id)) for r in chunk])
            sel.callback = self.on_select
            self.add_item(sel)
        for label, cb, disabled in (("◀", self.on_prev, self.page <= 0),
                                    ("▶", self.on_next, self.page >= self.pages - 1)):
            b = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary, disabled=disabled)
            b.callback = cb
            self.add_item(b)

    async def _guard(self, interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the admin who opened this menu can use it.", ephemeral=True)
            return False
        return True

    async def on_select(self, interaction):
        if not await self._guard(interaction):
            return
        values = (interaction.data or {}).get("values") or []
        role = self.guild.get_role(int(values[0])) if values and str(values[0]).isdigit() else None
        if role is None:
            await interaction.response.send_message("❌ That role is gone. Run `/get emoji` again.", ephemeral=True)
            return
        await interaction.response.send_modal(EmojiModal(self.bot, self.guild, role, default_emoji=self.default_emoji))

    async def on_prev(self, interaction):
        if await self._guard(interaction):
            self.page = max(0, self.page - 1)
            self.rebuild()
            await interaction.response.edit_message(content=self.text(), view=self)

    async def on_next(self, interaction):
        if await self._guard(interaction):
            self.page = min(self.pages - 1, self.page + 1)
            self.rebuild()
            await interaction.response.edit_message(content=self.text(), view=self)


def register(bot):
    try:                                                                  # replace the old, server-specific /get role
        bot.tree.remove_command("get")
    except Exception:
        pass
    group = app_commands.Group(name="get", description="Self-service roles", guild_only=True)

    @group.command(name="role", description="Get or drop one of the roles this server offers")
    async def get_role(inter: discord.Interaction):
        roles = allowed_roles(bot, inter.guild)
        if not roles:
            await inter.response.send_message("❌ This server has not chosen any self-service roles yet.\n"
                                              "An admin can set them up with `/get config`.", ephemeral=True)
            return
        view = discord.ui.View(timeout=180)
        for s in _selects(bot, roles, inter.user):
            view.add_item(s)
        await inter.response.send_message("🎭 **Choose your roles**\nSelect a role to get it, or one you already have to drop it.",
                                          view=view, ephemeral=True)

    @group.command(name="config", description="(Admin) Choose which roles members can claim")
    async def get_config(inter: discord.Interaction):
        if not can_configure(inter.user):
            await inter.response.send_message("You need the **Manage Roles** permission.", ephemeral=True)
            return
        current = {r.id for r in allowed_roles(bot, inter.guild)}          # the current choice (or the old built-in list)
        view = ConfigView(bot, inter.guild, inter.user, current)
        if not view.pool:
            await inter.response.send_message(view.text() + "\n\nI have no role I can offer yet. Move my role **above** the roles "
                                              "you want to offer (Server Settings → Roles).", ephemeral=True)
            return
        await inter.response.send_message(view.text(), view=view, ephemeral=True)

    @group.command(name="panel", description="(Admin) Post the public roles panel in this channel")
    async def get_panel(inter: discord.Interaction):
        if not can_configure(inter.user):
            await inter.response.send_message("You need the **Manage Roles** permission.", ephemeral=True)
            return
        await inter.response.defer(ephemeral=True)
        await inter.followup.send(await post_panel(bot, inter.guild, inter.channel), ephemeral=True)

    @group.command(name="emoji", description="(Admin) Set the emoji of one role on the reaction panel")
    @app_commands.describe(role="Type a role name to search it — every self-service role is searchable",
                           emoji="A normal emoji (✅) or a custom server emoji (<:name:123…>)")
    @app_commands.autocomplete(role=role_autocomplete)
    async def get_emoji(inter: discord.Interaction, role: str | None = None, emoji: str | None = None):
        # NOTE: `role` is a searchable text field, not a discord.Role picker:
        # Discord's own role picker only shows 10 roles, and discord.py refuses
        # autocomplete on a Role option. Typing a name lists every matching
        # self-service role (up to 25 suggestions); the value is the role id.
        if not can_configure(inter.user):
            await inter.response.send_message("You need the **Manage Roles** permission.", ephemeral=True)
            return
        if role is not None:
            resolved = _resolve_role_param(bot, inter.guild, role)
            if resolved is None:
                await inter.response.send_message(
                    "❌ I could not find that role among the self-service roles.\n"
                    "Pick one from the suggestions while typing, or run `/get emoji` with no role to see them all.",
                    ephemeral=True)
                return
            current = {r.id for r in allowed_roles(bot, inter.guild)}
            if resolved.id not in current:
                await inter.response.send_message(
                    f"❌ {resolved.mention} is not one of the self-service roles yet.\n"
                    "Select it first with `/get config`, then set its emoji.", ephemeral=True)
                return
            if emoji:
                emoji_str, error = parse_emoji(emoji, inter.guild)
                if error:
                    await inter.response.send_message(f"❌ {error}", ephemeral=True)
                    return
                await inter.response.send_message(
                    await _save_role_emoji(bot, inter.guild, resolved, emoji_str), ephemeral=True)
            else:
                await inter.response.send_modal(EmojiModal(bot, inter.guild, resolved))
            return
        roles = _sorted_allowed_roles(bot, inter.guild)
        if not roles:
            await inter.response.send_message(
                "❌ No self-service roles yet. Select them first with `/get config`.", ephemeral=True)
            return
        view = EmojiRoleView(bot, inter.guild, inter.user.id, default_emoji=emoji)
        await inter.response.send_message(view.text(), view=view, ephemeral=True)

    bot.tree.add_command(group)
    started = {"v": False}
    original_on_ready = bot.on_ready

    async def on_ready():
        await original_on_ready()
        if not started["v"]:
            started["v"] = True
            # old select-menu panels (posted before the reaction panel) keep working
            bot.add_view(PanelView(bot))

    bot.on_ready = on_ready

    # Reaction roles: chain onto the bot's raw-reaction handlers the same way
    # on_ready is wrapped above. bot.py's on_raw_reaction_add runs the starboard
    # handler in extras; we keep it and add the panel handler after it.
    # bot.py has no on_raw_reaction_remove, so ours is installed directly
    # (or chained if another module installed one first).
    _orig_add = bot.on_raw_reaction_add

    async def _on_raw_reaction_add(payload):
        await _orig_add(payload)
        await _handle_reaction(bot, payload, True)

    bot.on_raw_reaction_add = _on_raw_reaction_add
    _orig_remove = getattr(bot, "on_raw_reaction_remove", None)

    async def _on_raw_reaction_remove(payload):
        if _orig_remove is not None:
            await _orig_remove(payload)
        await _handle_reaction(bot, payload, False)

    bot.on_raw_reaction_remove = _on_raw_reaction_remove

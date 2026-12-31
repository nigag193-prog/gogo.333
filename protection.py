"""Server protection for the bot: backup / restore, anti-nuke, lockdown.

  /backup                  OWNER ONLY - saves roles, channels, permissions and members' roles to a file.
                           After the first /backup the bot also saves one automatically every day.
  /restore [backup]        OWNER ONLY - brings back what was DELETED (roles, categories, channels, their
                           permissions and the members' roles). It never deletes or changes what still exists.
  /antinuke on|off|status  OWNER ONLY - anti-nuke is ON by default.
  Protected roles          created by telling GOGO ("sawb rol X w 7miH") - nobody can take such a role away from a
                           member except the owner or a member who has an Owner / Founder role. The bot puts it back.
  /serverlock [reason]     OWNER ONLY - nobody can write in the text channels (staff roles with their own
                           "allow" on a channel can still write). /serverunlock puts everything back exactly as it was.

Anti-nuke: if a member (or another bot) deletes / creates / bans / kicks too much in a few seconds, the bot
punishes him at once and sends a DM to the server owner. The server OWNER is never punished, neither is this
bot. Everybody else is (admins included).

Bot needs: Administrator (or Manage Roles + Manage Channels + Ban/Kick + View Audit Log) and the
Server Members intent. Its role must be ABOVE the roles it has to manage.

.env options (all optional):
    ANTINUKE_LIMIT=3          how many deletes/bans/kicks are allowed inside the window (creations: 2x)
    ANTINUKE_SECONDS=15       the window, in seconds
    ANTINUKE_PUNISH=strip     strip = remove all his roles | kick | ban     (a bot is always kicked)
    ANTINUKE_WHITELIST=       ids (comma separated) of trusted members/bots that are never punished
    BACKUP_HOURS=24           automatic backup every N hours (0 = off)
    BACKUP_KEEP=7             how many backups to keep per server
"""
import asyncio
import json
import os
import random
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord import app_commands

HERE = os.path.dirname(os.path.abspath(__file__))
LOCK_PERMS = ("send_messages", "send_messages_in_threads", "create_public_threads",
              "create_private_threads", "add_reactions")


# ---------------------------------------------------------------- helpers
def _env(name, default=""):
    val = os.environ.get(name, "").strip()
    path = os.path.join(HERE, ".env")
    if not val and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith(name + "="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
    return val or default


def _int(name, default):
    raw = _env(name, str(default))
    return int(raw) if raw.isdigit() else default


def _data_dir():
    return os.environ.get("DATA_DIR") or HERE


def _backup_dir(gid):
    d = os.path.join(_data_dir(), "backups", str(gid))
    os.makedirs(d, exist_ok=True)
    return d


def is_owner(guild, user):
    return user.id == guild.owner_id


async def _owner_only(inter):
    if inter.guild and is_owner(inter.guild, inter.user):
        return True
    await inter.response.send_message("Only the server owner can use this command.", ephemeral=True)
    return False


# ---------------------------------------------------------------- backup
def snapshot(guild):
    roles = []
    for r in sorted(guild.roles, key=lambda r: r.position):
        if r.is_default() or r.managed:
            continue
        roles.append({"id": r.id, "name": r.name, "color": r.color.value, "hoist": r.hoist,
                      "mentionable": r.mentionable, "permissions": r.permissions.value,
                      "position": r.position})
    chans = []
    for c in sorted(guild.channels, key=lambda c: (c.type != discord.ChannelType.category, c.position)):
        if isinstance(c, discord.Thread):
            continue
        ows = []
        for target, ow in c.overwrites.items():
            allow, deny = ow.pair()
            ows.append({"type": "role" if isinstance(target, discord.Role) else "member",
                        "id": target.id, "name": target.name, "allow": allow.value, "deny": deny.value})
        chans.append({"id": c.id, "name": c.name, "type": c.type.name, "position": c.position,
                      "category": c.category_id, "overwrites": ows,
                      "topic": getattr(c, "topic", None), "nsfw": bool(getattr(c, "nsfw", False)),
                      "slowmode": getattr(c, "slowmode_delay", 0) or 0,
                      "bitrate": getattr(c, "bitrate", None), "user_limit": getattr(c, "user_limit", 0) or 0})
    members = {}
    for m in guild.members:
        ids = [r.id for r in m.roles if not r.is_default() and not r.managed]
        members[str(m.id)] = ids   # empty too: raj3 must undo grants to them
    return {"version": 2, "guild_id": guild.id, "guild_name": guild.name,
            "guild_settings": {
                "description": getattr(guild, "description", None),
                "verification_level": getattr(getattr(guild, "verification_level", None), "value", None),
                "icon": getattr(getattr(guild, "icon", None), "url", None),
                "banner": getattr(getattr(guild, "banner", None), "url", None)},
            "emojis": [{"id": e.id, "name": e.name,
                        "url": getattr(e, "url", None),
                        "animated": bool(getattr(e, "animated", False))}
                       for e in getattr(guild, "emojis", [])],
            "stickers": [{"id": st.id, "name": st.name,
                          "url": getattr(st, "url", None)}
                         for st in getattr(guild, "stickers", [])],
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "everyone_permissions": guild.default_role.permissions.value,
            "roles": roles, "channels": chans, "members": members}


def list_backups(gid):
    d = _backup_dir(gid)
    return sorted((f for f in os.listdir(d) if f.endswith(".json")), reverse=True)


def save_backup(guild):
    data = snapshot(guild)
    name = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".json"
    d = _backup_dir(guild.id)
    with open(os.path.join(d, name), "w", encoding="utf-8") as f:
        json.dump(data, f)
    for old in list_backups(guild.id)[max(1, _int("BACKUP_KEEP", 7)):]:
        try:
            os.remove(os.path.join(d, old))
        except OSError:
            pass
    return name, data


def load_backup(gid, name=None):
    files = list_backups(gid)
    if not files:
        return None, None
    name = name if name in files else files[0]
    with open(os.path.join(_backup_dir(gid), name), encoding="utf-8") as f:
        return name, json.load(f)


async def _chunk(guild):
    try:
        if not guild.chunked:
            await guild.chunk()
    except Exception:
        pass


def _overwrites(guild, lst, role_map, by_name):
    out = {}
    for o in lst:
        if o["type"] == "role":
            target = role_map.get(o["id"]) or by_name.get(o["name"])
        else:
            target = guild.get_member(o["id"])
        if target is None:
            continue
        out[target] = discord.PermissionOverwrite.from_pair(discord.Permissions(o["allow"]),
                                                            discord.Permissions(o["deny"]))
    return out


async def _make_channel(guild, cd, parent, ow):
    t, why = cd["type"], "backup restore"
    base = dict(name=cd["name"], overwrites=ow, reason=why)
    if t == "category":
        return await guild.create_category(**base)
    extra = dict(category=parent)
    if t in ("text", "news"):
        extra.update(topic=cd.get("topic") or None, nsfw=cd.get("nsfw", False), slowmode_delay=cd.get("slowmode", 0))
        if t == "news":
            try:
                return await guild.create_text_channel(**base, **extra, news=True)
            except Exception:
                pass
        return await guild.create_text_channel(**base, **extra)
    if t == "voice":
        bitrate = min(cd.get("bitrate") or 64000, guild.bitrate_limit)
        return await guild.create_voice_channel(**base, **extra, bitrate=bitrate, user_limit=cd.get("user_limit", 0))
    if t == "stage_voice":
        if cd.get("topic"):
            extra["topic"] = cd["topic"]
        return await guild.create_stage_channel(**base, **extra)
    if t == "forum":
        extra.update(topic=cd.get("topic") or None, nsfw=cd.get("nsfw", False), slowmode_delay=cd.get("slowmode", 0))
        return await guild.create_forum(**base, **extra)
    return None


async def restore(guild, data):
    stats = {"roles": 0, "channels": 0, "members": 0, "errors": []}
    me = guild.me
    role_map = {guild.id: guild.default_role}
    by_name = {}
    for r in guild.roles:
        by_name.setdefault(r.name, r)
    new_roles = {}

    for rd in data.get("roles", []):                                   # lowest position first
        r = guild.get_role(rd["id"])
        if r is None:
            r = by_name.get(rd["name"])
        if r is None:
            try:
                r = await guild.create_role(name=rd["name"], colour=discord.Colour(rd["color"]),
                                            hoist=rd["hoist"], mentionable=rd["mentionable"],
                                            permissions=discord.Permissions(rd["permissions"]),
                                            reason="backup restore")
                new_roles[rd["id"]] = r
                by_name[r.name] = r
                stats["roles"] += 1
            except discord.HTTPException as e:
                stats["errors"].append(f"role {rd['name']}: {e}")
                continue
        role_map[rd["id"]] = r

    top = me.top_role.position - 1
    for rd in data.get("roles", []):                                   # best effort: put new roles back in order
        r = new_roles.get(rd["id"])
        if r is not None:
            try:
                await r.edit(position=max(1, min(rd["position"], top)), reason="backup restore")
            except discord.HTTPException:
                pass

    chan_map = {}
    chans = data.get("channels", [])
    for cd in [c for c in chans if c["type"] == "category"] + [c for c in chans if c["type"] != "category"]:
        existing = guild.get_channel(cd["id"])
        parent = chan_map.get(cd["category"]) if cd.get("category") else None
        if existing is None:
            for c in guild.channels:                                   # same name + type (+ same category)
                if c.name == cd["name"] and c.type.name == cd["type"] and \
                        (cd["type"] == "category" or getattr(c, "category", None) == parent):
                    existing = c
                    break
        if existing is not None:
            chan_map[cd["id"]] = existing
            continue
        try:
            ow = _overwrites(guild, cd.get("overwrites", []), role_map, by_name)
            ch = await _make_channel(guild, cd, parent, ow)
            if ch is not None:
                chan_map[cd["id"]] = ch
                stats["channels"] += 1
        except discord.HTTPException as e:
            stats["errors"].append(f"channel {cd['name']}: {e}")

    if new_roles:                                                      # give the recreated roles back to the members
        sem = asyncio.Semaphore(4)

        async def give(uid, ids):
            m = guild.get_member(int(uid))
            roles = [new_roles[i] for i in ids if i in new_roles]
            if m is None or not roles:
                return
            async with sem:
                try:
                    await m.add_roles(*roles, reason="backup restore")
                    stats["members"] += 1
                except discord.HTTPException:
                    pass
        await asyncio.gather(*(give(u, ids) for u, ids in data.get("members", {}).items()))
    stats["_chan_map"] = chan_map
    stats["_role_map"] = role_map
    return stats


# ---------------------------------------------------------------- lockdown
_LOCKING = set()      # guild ids where /serverlock is running right now


def _lock_path(gid):
    return os.path.join(_data_dir(), f"lockdown_{gid}.json")


async def do_lockdown(guild, reason):
    everyone, state, failed = guild.default_role, {}, 0
    sem = asyncio.Semaphore(8)

    async def lock(ch):
        nonlocal failed
        ow = ch.overwrites_for(everyone)
        state[str(ch.id)] = {p: getattr(ow, p) for p in LOCK_PERMS}
        for p in LOCK_PERMS:
            setattr(ow, p, False)
        async with sem:
            try:
                await ch.set_permissions(everyone, overwrite=ow, reason=f"lockdown: {reason}")
            except discord.HTTPException:
                failed += 1
                state.pop(str(ch.id), None)
    await asyncio.gather(*(lock(c) for c in guild.text_channels))
    with open(_lock_path(guild.id), "w", encoding="utf-8") as f:
        json.dump(state, f)
    return len(state), failed


async def do_unlock(guild):
    with open(_lock_path(guild.id), encoding="utf-8") as f:
        state = json.load(f)
    everyone, done, failed = guild.default_role, 0, 0
    sem = asyncio.Semaphore(8)

    async def unlock(cid, saved):
        nonlocal done, failed
        ch = guild.get_channel(int(cid))
        if ch is None:
            return
        ow = ch.overwrites_for(everyone)
        for p, v in saved.items():
            setattr(ow, p, v)
        async with sem:
            try:
                await ch.set_permissions(everyone, overwrite=None if ow.is_empty() else ow, reason="unlock")
                done += 1
            except discord.HTTPException:
                failed += 1
    await asyncio.gather(*(unlock(c, s) for c, s in state.items()))
    os.remove(_lock_path(guild.id))
    return done, failed


# ---------------------------------------------------------------- anti-nuke
_hits = defaultdict(deque)
_punished = {}
_ACTIONS = {"channel_delete": discord.AuditLogAction.channel_delete,
            "channel_create": discord.AuditLogAction.channel_create,
            "role_delete": discord.AuditLogAction.role_delete,
            "role_create": discord.AuditLogAction.role_create,
            "ban": discord.AuditLogAction.ban,
            "kick": discord.AuditLogAction.kick}


def _enabled(bot, gid):
    if not isinstance(getattr(bot, "config", None), dict):
        return True
    cfg = bot.config.get(str(gid))
    anti = cfg.get("antinuke") if isinstance(cfg, dict) else None
    return not (isinstance(anti, dict) and anti.get("enabled") is False)


def _exempt(bot, guild, user):
    white = {int(x) for x in _env("ANTINUKE_WHITELIST").replace(" ", "").split(",") if x.isdigit()}
    return user.id == guild.owner_id or (bot.user and user.id == bot.user.id) or user.id in white


async def _executor(guild, kind, target_id):
    # paginated shared audit scan (limit=1000): flooding audit entries
    # cannot push a ban/kick/create entry out of a limit=8 look
    # ban/kick target is a user id, reused on rejoin: a stale entry from
    # adam's earlier kick of the same member must not exempt an attacker
    # kicking/banning them again inside the window (create/delete ids
    # are unique, no min_ts needed there)
    min_ts = time.time() - 5 if kind in ("ban", "kick") else None
    user, _ts, _status = await _audit_lookup(
        guild, _ACTIONS[kind], target_id, window=300, delays=(1.2, 3.0),
        min_ts=min_ts)
    return user


async def _punish(bot, guild, user, kind, count):
    mode = _env("ANTINUKE_PUNISH", "strip").lower()
    member = guild.get_member(user.id)
    result = ""
    try:
        if user.bot or mode == "kick":
            await guild.kick(user, reason=f"anti-nuke: {count}x {kind}")
            result = "kicked"
        elif mode == "ban":
            await guild.ban(user, reason=f"anti-nuke: {count}x {kind}", delete_message_seconds=0)
            result = "banned"
        else:
            roles = [r for r in (member.roles if member else []) if not r.is_default() and not r.managed
                     and r < guild.me.top_role]
            if roles:
                await member.remove_roles(*roles, reason=f"anti-nuke: {count}x {kind}")
            result = f"all his roles were removed ({len(roles)})"
    except discord.HTTPException as e:
        result = f"FAILED ({e}); move my role above his role and give me Administrator"
    bot.log(f"[antinuke] {guild.name}: {user} did {count}x {kind} -> {result}")
    try:
        owner = guild.owner or await guild.fetch_member(guild.owner_id)
        emb = discord.Embed(title="🛡️ Anti-nuke triggered", color=0xE74C3C,
                            description=f"**{user}** (`{user.id}`) did **{count}x {kind.replace('_', ' ')}** "
                                        f"in a few seconds in **{guild.name}**.\nAction: {result}.")
        emb.set_footer(text="Use /restore to bring back what was deleted.")
        await owner.send(embed=emb)
    except Exception:
        pass


async def _record(bot, guild, kind, target_id):
    if not _enabled(bot, guild.id):
        return
    user = await _executor(guild, kind, target_id)
    if user is None or _exempt(bot, guild, user):
        return
    now, window = time.monotonic(), _int("ANTINUKE_SECONDS", 15)
    dq = _hits[(guild.id, user.id, kind)]
    dq.append(now)
    while dq and now - dq[0] > window:
        dq.popleft()
    limit = _int("ANTINUKE_LIMIT", 3) * (2 if kind.endswith("create") else 1)
    key = (guild.id, user.id)
    if len(dq) >= limit and now - _punished.get(key, -999) > 120:
        _punished[key] = now
        await _punish(bot, guild, user, kind, len(dq))


FOUNDER_RE = re.compile(r"(owner|founder|fonder|مؤسس|اونر|أونر)", re.I)
def _is_owner_founder_role(role):
    plain = re.sub(r"[^\w ]", "", re.sub(r"\[.*?\]", "", role.name)).strip().lower()
    plain = re.sub(r"\s+", " ", plain)
    return plain in ("owner", "founder", "fonder", "co owner", "hr owner",
                     "hr founder", "مؤسس", "اونر", "أونر")


def _looks_owner_founder_role(role):
    """Grant/create guard only: a role NAMED like Owner/Founder in any
    styling (Co-Owner, Owner | HERMANOS) must not be handed out by staff.
    Authority checks keep the exact _is_owner_founder_role above, so a
    'Founder Fan' holder gains no power from this wider name match."""
    plain = re.sub(r"[^\w ]", " ", re.sub(r"\[.*?\]", " ", role.name)).strip().lower()
    tokens = set(plain.split())
    return bool(tokens & {"owner", "founder", "fonder", "coowner", "مؤسس", "اونر", "أونر"})


def role_remover_allowed(bot, guild, user):
    """Who may take a protected role away: the owner, the bot itself (= the owner via GOGO), GOGO_ADMIN_IDS
    and members that hold an Owner / Founder role."""
    if user is None:
        return False
    if user.id == guild.owner_id or (bot.user and user.id == bot.user.id):
        return True
    # /giveownerperms = command GOGO only, NOT manual server power.
    member = guild.get_member(user.id)
    return bool(member and any(_is_owner_founder_role(r) for r in member.roles if not r.is_default()))


async def _role_executor(guild, member, removed_ids):
    started = datetime.now(timezone.utc)
    for delay in (1.2, 3.0):                                           # the audit-log entry can be late
        await asyncio.sleep(delay)
        try:
            async for e in guild.audit_logs(limit=100, action=discord.AuditLogAction.member_role_update):
                if (datetime.now(timezone.utc) - e.created_at).total_seconds() > 30:
                    break
                if (started - e.created_at).total_seconds() > 5:
                    continue   # stale: previous grant/remove on same member
                if getattr(e.target, "id", None) != member.id:
                    continue
                changed = {r.id for r in (getattr(e.before, "roles", None) or [])}
                changed |= {r.id for r in (getattr(e.after, "roles", None) or [])}
                if not changed or changed & removed_ids:
                    return e.user
        except discord.HTTPException:
            return None
    return None


def _hook(bot, name, fn):
    orig = getattr(bot, name, None)

    async def wrapper(*args):
        # guard first, in parallel: bot.py's own delete handler sleeps
        # 1.5s for its log line, and the deleter keeps deleting meanwhile
        async def _run():
            try:
                await fn(*args)
            except Exception as e:
                try:
                    bot.log(f"[protection] {name} handler failed: {e!r}")
                except Exception:
                    pass
        asyncio.create_task(_run())
        if orig:
            await orig(*args)
    setattr(bot, name, wrapper)


# ---------------------------------------------------------------- register

# --- channel guard + anti-raid (adam 2026-12-15, Route Himaya 2+3) ---------
# channel_id -> (expiry monotonic, fingerprint of the state GOGO itself
# reverted to). The gateway event for GOGO's own revert can arrive AFTER
# the edit call returns; a plain set discarded in finally lost that race
# and the guard reverted its own revert until Discord 429 (2026-12-28).
# Matching the fingerprint (not just the id) means an attacker's NEW
# change inside the window is still handled, never shielded.
_own_channel_changes = {}
_raid_hits = {}


def _channel_allowed(bot, guild, user):
    return role_remover_allowed(bot, guild, user)

def _delete_exempt(bot, guild, user):
    # adam 2026-12-26: ONLY guild owner account + GOGO exempt from
    # channel/role delete guard. Owner/Founder ROLE holders are NOT:
    # their account could be hacked (mol server bayin, rol owner bayin).
    if user is None:
        return True
    return user.id == guild.owner_id or (bot.user and user.id == bot.user.id)


async def _channel_executor(guild, action, target_id, window=30):
    user, _ts, _status = await _audit_lookup(guild, action, target_id, window=window)
    return user


def _remap_channel_id(obj, old_id, new_id):
    """Point every saved reference to a deleted channel/role at its restored
    clone (adhkar, leaderboard, logs...), else those features keep writing
    to the dead id and silently stop. Snowflake ids are unique across
    types, so an exact match is this channel/role. String ids too: some
    config writers store ids as strings."""
    changed = 0
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            if (isinstance(v, int) and v == old_id) or (isinstance(v, str) and v == str(old_id)):
                obj[k] = new_id if isinstance(v, int) else str(new_id)
                changed += 1
            else:
                changed += _remap_channel_id(v, old_id, new_id)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if (isinstance(v, int) and v == old_id) or (isinstance(v, str) and v == str(old_id)):
                obj[i] = new_id if isinstance(v, int) else str(new_id)
                changed += 1
            else:
                changed += _remap_channel_id(v, old_id, new_id)
    return changed


# adam 2026-12-26: ANY member (small or big role) who deletes a channel
# or a role: FIRST delete already triggers - all his roles removed, NO
# kick, and the channel/role recreated exactly. A later incident (roles
# regained) = strip + kick. Only guild owner account + GOGO exempt,
# Owner/Founder role NOT exempt (hacked-account case).
# Audit 2026-12-26 hardening: unknown executor (no View Audit Log / entry
# never lands) still recreates, just no punish + owner alert; shared
# paginated audit scan so a >100-delete burst cannot push early entries
# out of reach; duplicate gateway events cannot recreate twice;
# category/role id remaps so concurrent category+child / role+channel
# deletes restore into each other; forum/stage/news rebuild as their own
# type; bounded recreate retry; snapshots persisted + startup reconcile
# for deletes while GOGO was offline (only on positive audit evidence).
_chan_snap = {}    # guild_id -> {channel_id: dict}
_role_snap = {}    # guild_id -> {role_id: dict}
_nuke_locks = {}
_recreate_locks = {}   # guild_id -> Lock, serialises clone/role recreate
_guard_inflight = set()  # (guild_id, kind, target_id) being handled now
_guard_done = {}         # (guild_id, kind, target_id) -> ts, handled: a
                         # duplicate event must never recreate a 2nd copy
_cat_remap = {}          # deleted category id -> recreated category id
_role_remap = {}         # deleted role id -> recreated role id
_own_deletes = {}        # (guild_id, kind, target_id) -> ts, GOGO deleted
                         # it itself (temp VC, ticket, owner order...)
_audit_cache = {}        # (guild_id, action) -> (monotonic, {target: (user, ts)}, forbidden)
_audit_locks = {}
_alert_last = {}         # (guild_id, key) -> monotonic, owner-DM throttle
_log_burst = {}          # guild_id -> [monotonic] guard event_log throttle
_hist_fallback = {}      # delete history if bot.config is not a dict
_persist_task = None
_snap_task = None
_AUDIT_DELAYS = (1.5, 3.0, 6.0)   # audit entries can land late
_RECREATE_BACKOFF = (2, 8)        # bounded retry, outside the recreate lock


def _mark_own_delete(kind, guild_id, target_id):
    now = time.time()
    _own_deletes[(guild_id, kind, target_id)] = now
    for k in [k for k, ts in _own_deletes.items() if now - ts > 300]:
        _own_deletes.pop(k, None)


def _is_own_delete(kind, guild_id, target_id):
    ts = _own_deletes.get((guild_id, kind, target_id))
    return bool(ts) and time.time() - ts < 300


def _patch_own_deletes():
    """Record channels/roles GOGO itself deletes, so the guard skips them
    at once instead of waiting on the audit log - and, when View Audit
    Log is missing, does not resurrect GOGO's own temp/ticket channels.
    Recorded BEFORE the call (the gateway event can beat the HTTP reply)
    and removed again if the delete fails, so a failed own-delete cannot
    shield an attacker deleting the same channel afterwards."""
    chan_cls = getattr(getattr(discord, "abc", None), "GuildChannel", None)
    if chan_cls is not None and not getattr(chan_cls, "_gogo_guard_patched", False):
        orig = chan_cls.delete

        async def chan_delete(self, *a, **k):
            _mark_own_delete("channel", self.guild.id, self.id)
            try:
                return await orig(self, *a, **k)
            except Exception:
                _own_deletes.pop((self.guild.id, "channel", self.id), None)
                raise
        chan_cls.delete = chan_delete
        chan_cls._gogo_guard_patched = True
    role_cls = getattr(discord, "Role", None)
    if role_cls is not None and not getattr(role_cls, "_gogo_guard_patched", False):
        orig_r = role_cls.delete

        async def role_delete(self, *a, **k):
            _mark_own_delete("role", self.guild.id, self.id)
            try:
                return await orig_r(self, *a, **k)
            except Exception:
                _own_deletes.pop((self.guild.id, "role", self.id), None)
                raise
        role_cls.delete = role_delete
        role_cls._gogo_guard_patched = True


async def _audit_scan(guild, action, window):
    """One paginated scan of recent audit entries for this action.
    limit=1000: discord.py pages 100 at a time and stops when we break,
    so a single delete costs one page, while a 500-delete burst still
    finds its earliest entries. Shared via _audit_cache: 150 guard tasks
    waking together must not each fetch the audit log (rate limits)."""
    entries, forbidden = {}, False
    try:
        async for e in guild.audit_logs(limit=1000, action=action):
            if (datetime.now(timezone.utc) - e.created_at).total_seconds() > window:
                break
            tid = getattr(e.target, "id", None)
            if tid is not None and e.user is not None:
                entries.setdefault(tid, (e.user, e.created_at.timestamp()))
    except discord.Forbidden:
        forbidden = True          # no View Audit Log: retrying cannot help
    except discord.HTTPException:
        pass                      # transient / partial: keep what we got
    _audit_cache[(guild.id, action)] = (time.monotonic(), entries, forbidden)
    return entries, forbidden


async def _audit_lookup(guild, action, target_id, window=900, delays=None,
                        min_ts=None):
    """(user, entry_ts, status) status: found | forbidden | missing.
    Delete target ids are unique and never reused, so a wide window can
    never blame a stale entry for a different delete. UPDATE targets ARE
    reused: without min_ts, an entry from a previous edit of the same
    channel/role (inside the window) is returned for the new edit while
    its own entry is still landing -- adam edits, attacker edits 30s
    later, guard reads adam's entry, calls it exempt and lets the
    attacker's change stand (or the reverse: reverts adam, blames the
    earlier attacker). min_ts = guard start minus a small gateway skew;
    a stale hit keeps waiting for the fresh entry instead of returning."""
    delays = _AUDIT_DELAYS if delays is None else delays
    started = time.monotonic()
    for i, delay in enumerate(delays):
        if delay:
            await asyncio.sleep(delay)
        key = (guild.id, action)
        cache = _audit_cache.get(key)
        # final look must not reuse a scan from before this delete was
        # even looked up (two deletes in a row, second entry not in it)
        stale = cache is None or time.monotonic() - cache[0] > 1.0 or \
            (i == len(delays) - 1 and cache[0] < started)
        if stale:
            lock = _audit_locks.setdefault(key, asyncio.Lock())
            async with lock:
                cache = _audit_cache.get(key)
                if cache is None or time.monotonic() - cache[0] > 1.0 or \
                        (i == len(delays) - 1 and cache[0] < started):
                    await _audit_scan(guild, action, window)
                    cache = _audit_cache[key]
        _ts, entries, forbidden = cache
        if forbidden:
            return None, None, "forbidden"
        hit = entries.get(target_id)
        if hit and (min_ts is None or hit[1] >= min_ts):
            return hit[0], hit[1], "found"
    return None, None, "missing"


def _missing_perms(guild):
    me = getattr(guild, "me", None)
    if me is None:
        return ["(ma l9itch rassi f server)"]
    p = me.guild_permissions
    if p.administrator:
        return []
    return [name for name, ok in (("View Audit Log", p.view_audit_log),
                                  ("Manage Channels", p.manage_channels),
                                  ("Manage Roles", p.manage_roles),
                                  ("Kick Members", p.kick_members),
                                  ("Move Members", getattr(p, "move_members", False)),
                                  ("Moderate Members", getattr(p, "moderate_members", False)),
                                  ("Manage Guild", getattr(p, "manage_guild", False))) if not ok]


async def _alert_owner(bot, guild, text, key):
    """DM the guild owner, throttled per key: a 150-channel nuke is one
    DM, not 150. The mod log channel may itself be deleted/unset, so the
    guard must not rely on event_log alone to reach adam."""
    now = time.monotonic()
    if now - _alert_last.get((guild.id, key), -9999) < 600:
        return
    _alert_last[(guild.id, key)] = now
    try:
        owner = guild.owner or await guild.fetch_member(guild.owner_id)
        await owner.send(text[:1900])
    except Exception as e:
        bot.log(f"[guard] owner DM failed: {e}")


def _incident_file(gid):
    return os.path.join(_data_dir(), f"incidents_{gid}.jsonl")


_incident_lock = threading.Lock()


def _record_incident_locked(path, entry):
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()[-499:]
    lines.append(json.dumps(entry, ensure_ascii=False) + "\n")
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(lines)
    os.replace(tmp, path)
    return entry


def record_incident(guild, title, desc):
    """Sando9 l-Adilla: one dossier line per guard incident, kept on
    disk (DATA_DIR) so adam can read who/what/result in one place
    instead of hunting logs. Capped, never raises into a guard."""
    try:
        os.makedirs(_data_dir(), exist_ok=True)
        path = _incident_file(guild.id)
        entry = {"ts": time.time(), "title": str(title)[:120],
                 "desc": str(desc)[:1000]}
        with _incident_lock:
            return _record_incident_locked(path, entry)
    except Exception:
        return None


def list_incidents(gid, limit=10):
    try:
        with open(_incident_file(gid), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
        return rows[-limit:]
    except Exception:
        return []


async def _guard_log(bot, guild, title, desc):
    if record_incident(guild, title, desc) is None:
        bot.log(f"[guard] incidents file ma tktebch (DATA_DIR={_data_dir()}), "
                "/incidents ghadi yban khawi")
    now = time.monotonic()
    hits = [h for h in _log_burst.get(guild.id, []) if now - h < 60]
    hits.append(now)
    _log_burst[guild.id] = hits
    if len(hits) > 5:
        return                    # burst: bot.log still has every line
    try:
        await bot.event_log(guild, "mod", title, desc, 0xE74C3C)
    except Exception:
        pass


def _persist_soon(bot):
    """Coalesce config writes: a burst must not rewrite the whole config
    (+ .bak copy) once per deleted channel."""
    global _persist_task
    if _persist_task is not None and not _persist_task.done():
        return

    async def _flush():
        await asyncio.sleep(3)
        try:
            bot.persist()
        except Exception as e:
            bot.log(f"[guard] persist failed: {e}")
    try:
        _persist_task = asyncio.create_task(_flush())
    except RuntimeError:
        pass


def _snap_file():
    return os.path.join(_data_dir(), "delete_guard_snap.json")


_snap_write_lock = threading.Lock()


def _write_snap_file():
    with _snap_write_lock:      # immediate + debounced writes can race
        _write_snap_file_locked()


def _write_snap_file_locked():
    try:
        data = {str(gid): {"ts": time.time(),
                           "channels": {str(k): v for k, v in _chan_snap.get(gid, {}).items()},
                           "roles": {str(k): v for k, v in _role_snap.get(gid, {}).items()}}
                for gid in set(_chan_snap) | set(_role_snap)}
        tmp = f"{_snap_file()}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, _snap_file())
    except Exception:
        pass


def _snap_persist_soon(immediate=False):
    global _snap_task
    if immediate:
        # crash before the debounced write would make startup reconcile
        # recreate this channel/role a second time
        try:
            asyncio.create_task(asyncio.to_thread(_write_snap_file))
        except RuntimeError:
            _write_snap_file()
        return
    if _snap_task is not None and not _snap_task.done():
        return

    async def _flush():
        await asyncio.sleep(10)
        await asyncio.to_thread(_write_snap_file)
    try:
        _snap_task = asyncio.create_task(_flush())
    except RuntimeError:
        pass


def _emoji_snap(emoji):
    if emoji is None:
        return None
    return emoji.id if getattr(emoji, "id", None) else str(emoji)


def _snap_channel(ch):
    try:
        ows = []
        for target, ow in (getattr(ch, "overwrites", {}) or {}).items():
            allow, deny = ow.pair()
            ows.append({"type": "role" if isinstance(target, discord.Role) else "member",
                        "id": target.id, "name": target.name,
                        "allow": allow.value, "deny": deny.value})
        _chan_snap.setdefault(ch.guild.id, {})[ch.id] = {
            "id": ch.id, "name": ch.name, "type": ch.type.name,
            "position": ch.position, "category": getattr(ch, "category_id", None),
            "overwrites": ows, "topic": getattr(ch, "topic", None),
            "nsfw": bool(getattr(ch, "nsfw", False)),
            "slowmode": getattr(ch, "slowmode_delay", 0) or 0,
            "bitrate": getattr(ch, "bitrate", None),
            "user_limit": getattr(ch, "user_limit", 0) or 0,
            "rtc_region": str(ch.rtc_region) if getattr(ch, "rtc_region", None) else None,
            "video_quality": getattr(getattr(ch, "video_quality_mode", None), "value", None),
            "archive": getattr(ch, "default_auto_archive_duration", None),
            "thread_slowmode": getattr(ch, "default_thread_slowmode_delay", 0) or 0,
            "forum_layout": getattr(getattr(ch, "default_forum_layout", None), "value", None),
            "forum_sort": getattr(getattr(ch, "default_sort_order", None), "value", None),
            "forum_reaction": _emoji_snap(getattr(ch, "default_reaction_emoji", None)),
            "forum_tags": [{"name": t.name, "emoji": _emoji_snap(t.emoji),
                            "moderated": bool(t.moderated)}
                           for t in (getattr(ch, "available_tags", None) or [])]}
    except Exception:
        pass


def _snap_role(role):
    try:
        if role.is_default() or role.managed:
            return
        members = [m.id for m in role.members]
        old = _role_snap.get(role.guild.id, {}).get(role.id)
        if old and not getattr(role.guild, "chunked", True):
            # member cache not chunked: role.members is a subset, never
            # let it shrink a fuller snapshot (left members are skipped
            # on restore anyway)
            members = sorted(set(members) | set(old.get("members", [])))
        _role_snap.setdefault(role.guild.id, {})[role.id] = {
            "id": role.id, "name": role.name, "color": role.color.value,
            "hoist": role.hoist, "mentionable": role.mentionable,
            "permissions": role.permissions.value, "position": role.position,
            "unicode_emoji": getattr(role, "unicode_emoji", None),
            "members": members}
    except Exception:
        pass


def snapshot_all(guild, prune=False):
    for ch in guild.channels:
        _snap_channel(ch)
    for r in guild.roles:
        _snap_role(r)
    if prune:
        live_c = {c.id for c in guild.channels}
        live_r = {r.id for r in guild.roles}
        for cid in [c for c in _chan_snap.get(guild.id, {})
                    if c not in live_c and (guild.id, "channel", c) not in _guard_inflight]:
            _chan_snap[guild.id].pop(cid, None)
        for rid in [r for r in _role_snap.get(guild.id, {})
                    if r not in live_r and (guild.id, "role", r) not in _guard_inflight]:
            _role_snap[guild.id].pop(rid, None)


_FIRST_LINES = [
    "thaydo lik roles kamlin a sahbi, hadi mara lwla bla kick, ila 3awdti ghadi ttkika 😡",
    "roles mchaw lik kamlin, had lmera gha indar, tani mera kick nichan 🤬",
    "msahti w rja3 dakchi, roles thaydo lik, 3awdha w ghadi tkhroj mn server 👊",
    "hadi lwla a zamel, roles thaydo w ma kayn kick, ila rja3ti tmsah ghadi ttkika 💢",
]
_SECOND_LINES = [
    "3awdtiha a sahbi w ana 3andi dakira, roles thaydo w tkikiti 😡",
    "golt lik tani mera kick, ha nta khrajti, dakira dyali ma katnsach 🤬",
    "rja3o lik roles w 3awdti tmsah, safi kick nichan 👊",
    "mara lwla samahna lik bla kick, hadi tanya w salina m3ak 💢",
]


def _delete_history(bot, guild):
    if not isinstance(getattr(bot, "config", None), dict):
        return _hist_fallback.setdefault(guild.id, {})
    cfg = bot.config.get(str(guild.id))
    if cfg is None:
        cfg = {}
        bot.config[str(guild.id)] = cfg
    if not isinstance(cfg, dict):
        return _hist_fallback.setdefault(guild.id, {})   # never clobber config
    hist = cfg.get("delete_guard_history")
    if not isinstance(hist, dict):
        hist = {}
        cfg["delete_guard_history"] = hist
    return hist


async def _voice_disconnect(bot, guild, member, what):
    """(disconnected, failed, muted_fallback): adam 2026-12-26 - a
    deleter sitting in voice gets thrown out of voice too, on the
    first strip and on the repeat kick, even when his roles are above
    GOGO and the strip/kick fail. Disconnect also ends screen share
    and stage speaking. Guild owner + GOGO itself are never
    disconnected. A failure (no Move Members, hierarchy, race where
    he already left voice) falls back to server mute (+ stage
    suppress), is logged and reported, never blocks the punish.
    Nothing can stop his screen share except the disconnect itself."""
    if member is None or member.id == guild.owner_id:
        return False, False, False
    if getattr(bot, "user", None) is not None and member.id == bot.user.id:
        return False, False, False
    if getattr(guild, "me", None) is not None and member.id == guild.me.id:
        return False, False, False
    voice = getattr(member, "voice", None)
    if voice is None or getattr(voice, "channel", None) is None:
        return False, False, False
    try:
        await member.move_to(None, reason=f"channel/role guard: deleted {what}")
        bot.log(f"[guard] voice disconnected {member} (deleted {what})")
        return True, False, False
    except Exception as e:
        bot.log(f"[guard] voice disconnect {member} failed: {e}")
        try:
            kw = {"mute": True}
            if getattr(voice.channel, "type", None) == discord.ChannelType.stage_voice:
                kw["suppress"] = True
            await member.edit(reason=f"channel/role guard: deleted {what}", **kw)
            bot.log(f"[guard] voice mute fallback on {member}")
            return False, True, True
        except Exception as e2:
            bot.log(f"[guard] voice mute fallback {member} failed: {e2}")
            return False, True, False


async def _timeout_deleter(bot, guild, member, what):
    """(applied, failed): strip alone leaves @everyone chat/voice, so
    a 24h timeout makes him unable to write, react, join voice or
    speak in threads until adam decides. Auto-expires; adam can lift
    it early. Bots cannot be timed out. A longer existing timeout is
    kept, never shortened."""
    if member is None or getattr(member, "bot", False) \
            or member.id == guild.owner_id:
        return False, False
    if getattr(bot, "user", None) is not None and member.id == bot.user.id:
        return False, False
    until = getattr(member, "timed_out_until", None)
    if until is not None and until > datetime.now(timezone.utc) + timedelta(hours=24):
        return True, False
    try:
        await member.timeout(timedelta(hours=24),
                             reason=f"channel/role guard: deleted {what}")
        bot.log(f"[guard] timeout 24h on {member} (deleted {what})")
        return True, False
    except Exception as e:
        bot.log(f"[guard] timeout {member} failed: {e}")
        return False, True


async def _remove_from_threads(bot, guild, member, what):
    """(removed, failed): active threads he is cached as a member of.
    Archived threads and uncached memberships are not scanned (that
    would be a fetch per thread during a nuke)."""
    removed = failed = 0
    if member is None:
        return removed, failed
    for thread in list(getattr(guild, "threads", None) or []):
        if removed + failed >= 50:
            break
        ids = {getattr(m, "id", None)
               for m in (getattr(thread, "members", None) or [])}
        if member.id not in ids:
            continue
        try:
            await thread.remove_user(member)
            removed += 1
        except Exception as e:
            failed += 1
            bot.log(f"[guard] thread remove {member} from {thread} failed: {e}")
    if removed:
        bot.log(f"[guard] removed {member} from {removed} thread(s)")
    return removed, failed


async def _dm_deleter(bot, guild, who, what, will_kick, timeout_ok=False):
    """Tell him what happened and what is next, once per incident,
    before any kick (after a kick there may be no shared server and
    the DM cannot land). Closed DMs are logged, never urgent."""
    if who is None or getattr(who, "bot", False):
        return False
    if will_kick:
        text = (f"🛡️ F **{guild.name}** 3awdti tmsah **{what}** w ana 3andi "
                f"dakira, roles thaydo lik w ghadi ttkika daba 😡")
    else:
        text = (f"🛡️ F **{guild.name}** msahti **{what}**, roles thaydo lik "
                f"kamlin{' w timeout 24h' if timeout_ok else ''}, hadi mara "
                f"lwla bla kick 😡 Ila 3awdti tmsah ghadi ttkika, ila ghlat "
                f"hdar m3a mol server")
    try:
        await who.send(text)
        return True
    except Exception as e:
        bot.log(f"[guard] DM to deleter {who} failed: {e}")
        return False


async def _revoke_invites(bot, guild, who, what):
    """(revoked, failed): on a kick incident his own invites die with
    him, so he and his alts cannot walk back in on a link he made.
    Other members' invites are untouched."""
    revoked = 0
    try:
        invites = await guild.invites()
    except Exception as e:
        bot.log(f"[guard] invite list failed: {e}")
        return 0, True
    failed = False
    for inv in invites:
        inviter = getattr(inv, "inviter", None)
        if inviter is None or inviter.id != who.id:
            continue
        try:
            await inv.delete(reason=f"channel/role guard: deleted {what}")
            revoked += 1
        except Exception as e:
            failed = True
            bot.log(f"[guard] invite revoke {getattr(inv, 'code', '?')} failed: {e}")
    if revoked:
        bot.log(f"[guard] revoked {revoked} invite(s) of {who}")
    return revoked, failed


async def _delete_punish(bot, guild, who, what, event_ts=None):
    """First incident = strip all roles, NO kick. Same burst (<120s
    between deletes) counts once. Later incident = strip + kick. A bot
    deleter is kicked on the first incident: its managed role often
    cannot be stripped, so strip-only would leave it deleting.
    Returns (line, flags)."""
    key = (guild.id, who.id)
    lock = _nuke_locks.setdefault(key, asyncio.Lock())
    async with lock:
        # burst judged on DELETE time, not punish time: audit waits and
        # the per-user lock queue a big burst, and punish-time judging
        # would turn one nuke into a second incident + kick.
        now = float(event_ts or time.time())
        hist = _delete_history(bot, guild)
        rec = hist.get(str(who.id))
        if not isinstance(rec, dict):
            rec = {"count": 0, "last_ts": 0, "incidents": []}
        try:
            rec["count"] = int(rec.get("count", 0))
            last = float(rec.get("last_ts") or 0)
        except (TypeError, ValueError):
            rec["count"], last = 0, 0
        if not isinstance(rec.get("incidents"), list):
            rec["incidents"] = []
        if last > now + 300:
            last = 0              # future timestamp: never burst-locked
        # Roles regained since the strip = a NEW incident, even inside
        # 120s: adam re-roles his alt and deletes again to test the
        # kick, and time alone called that "same incident" (no kick).
        # Only strippable roles prove regain: a managed (booster) or
        # above-GOGO role was never removed, so its presence proves
        # nothing. A strip that failed also lands here: he still has
        # his roles and kept deleting, so escalate to kick.
        member = guild.get_member(who.id)
        regained = bool(member is not None and guild.me is not None and any(
            not r.is_default() and not r.managed and r < guild.me.top_role
            for r in member.roles))
        burst = bool(last) and now - last < 120 and not regained
        rec["burst_n"] = int(rec.get("burst_n") or 0) + 1 if burst else 1
        if not burst:
            rec["count"] += 1
            rec["incidents"].append({"ts": int(now), "what": what})
            del rec["incidents"][:-20]
        rec["last_ts"] = max(last, now)   # sliding: burst = deletes <120s apart
        hist[str(who.id)] = rec
        if burst:
            _persist_soon(bot)
        else:
            try:
                bot.persist()
            except Exception as e:
                bot.log(f"[guard] history persist failed: {e}")
        count = int(rec.get("count", 1))
        member = guild.get_member(who.id)
        removed, above, strip_failed = 0, False, False
        if member is not None and guild.me is not None:
            above = bool(member.roles and member.top_role >= guild.me.top_role)
            roles = [r for r in member.roles if not r.is_default()
                     and not r.managed and r < guild.me.top_role]
            if roles:
                try:
                    await member.remove_roles(*roles, reason=f"channel/role guard: deleted {what}")
                    removed = len(roles)
                except discord.HTTPException as e:
                    strip_failed = True
                    bot.log(f"[guard] strip {who} failed: {e}")
        voice_out, voice_failed, voice_muted = \
            await _voice_disconnect(bot, guild, member, what)
        # timeout + threads once per incident (not per burst delete),
        # refreshed if a burst keeps going past 10/50 deletes
        escalate = not burst or rec["burst_n"] in (10, 50)
        timeout_ok = timeout_failed = False
        threads_out = threads_failed = 0
        if escalate:
            timeout_ok, timeout_failed = \
                await _timeout_deleter(bot, guild, member, what)
            threads_out, threads_failed = \
                await _remove_from_threads(bot, guild, member, what)
        will_kick = member is not None and \
            (count >= 2 or getattr(who, "bot", False))
        dm_sent = False
        invites_out, invites_failed = 0, False
        if not burst and member is not None:
            if will_kick:
                invites_out, invites_failed = \
                    await _revoke_invites(bot, guild, who, what)
            dm_sent = await _dm_deleter(bot, guild, who, what, will_kick,
                                        timeout_ok)
        flags = {"count": count, "burst": burst, "burst_n": rec["burst_n"],
                 "above": above,
                 "member_missing": member is None, "kick_failed": False,
                 "strip_failed": strip_failed, "removed": removed,
                 "voice_disconnected": voice_out,
                 "voice_disconnect_failed": voice_failed,
                 "voice_muted_fallback": voice_muted,
                 "timeout_applied": timeout_ok,
                 "timeout_failed": timeout_failed,
                 "threads_removed": threads_out,
                 "threads_failed": threads_failed,
                 "dm_sent": dm_sent,
                 "invites_revoked": invites_out,
                 "invites_failed": invites_failed}
        extra = " Role dyalo fou9 dyali, chi roles ma thaydoch." if above else ""
        if voice_out:
            extra += " Khrajto mn voice."
        elif voice_muted:
            extra += " Ma 9dartch nkhrajto mn voice, muteito."
        elif voice_failed:
            extra += " Ma 9dartch nkhrajto mn voice."
        if timeout_ok:
            extra += " Timeout 24h."
        elif timeout_failed:
            extra += " Ma 9dartch ndir lih timeout."
        if threads_out:
            extra += f" Khrajto mn {threads_out} thread."
        if invites_out:
            extra += f" Msaaht {invites_out} invite dyalo."
        if count < 2 and not getattr(who, "bot", False):
            line = ("ba9i nafs lincident a sahbi, roles thaydo w bla kick, "
                    "ila 3awdti mora hadchi ghadi ttkika 😡" if burst
                    else random.choice(_FIRST_LINES))
            if member is None:
                line += " Howa deja khraj mn server."
            return f"{line} (thaydo {removed} roles, incident {count}){extra}", flags
        if member is None:
            return (f"{random.choice(_SECOND_LINES)} Howa deja khraj mn server. "
                    f"(incident {count}){extra}"), flags
        try:
            await guild.kick(who, reason=f"channel/role guard: repeat delete {what}")
            return f"{random.choice(_SECOND_LINES)} (thaydo {removed} roles, incident {count}){extra}", flags
        except discord.HTTPException as e:
            flags["kick_failed"] = True
            return (f"{random.choice(_SECOND_LINES)} Walakin kick ma khdamch ({e}), "
                    f"role dyali khas ykon fou9 dyalo w Kick Members. "
                    f"(thaydo {removed} roles, incident {count}){extra}"), flags


# back compat name
_strip_and_kick = _delete_punish


def _guard_begin(key):
    now = time.time()
    for k in [k for k, ts in _guard_done.items() if now - ts > 3600]:
        _guard_done.pop(k, None)
    if key in _guard_inflight or key in _guard_done:
        return False
    _guard_inflight.add(key)
    return True


def _guard_end(key):
    _guard_inflight.discard(key)
    _guard_done[key] = time.time()


async def _punish_or_unknown(bot, guild, who, what, event_ts, status):
    """(line, flags): punish a known deleter; an unknown one (no View
    Audit Log / entry never landed) still gets the channel/role back,
    just no punish - silently doing nothing was the old hole."""
    if who is not None:
        return await _delete_punish(bot, guild, who, what, event_ts)
    missing = _missing_perms(guild)
    why = ("ma 3andich View Audit Log, ma 3raftch chkoun msa7"
           if status == "forbidden" else "audit log ma ban fih chkoun msa7")
    line = f"{why}, rja3t dakchi w ma 3a9abt hadd."
    if missing:
        line += f" Permissions na9sin: {', '.join(missing)}."
    return line, {"count": 0, "burst": False, "above": False, "unknown": True,
                  "member_missing": False, "kick_failed": False,
                  "strip_failed": False, "removed": 0,
                  "voice_disconnected": False,
                  "voice_disconnect_failed": False,
                  "voice_muted_fallback": False,
                  "timeout_applied": False, "timeout_failed": False,
                  "threads_removed": 0, "threads_failed": 0,
                  "dm_sent": False,
                  "invites_revoked": 0, "invites_failed": False}


async def _after_guard(bot, guild, who, what, line, flags, result, ok):
    bot.log(f"[guard] {who or '?'} deleted {what}: {line}; {result}")
    await _guard_log(bot, guild, "🛡️ Delete guard",
                     f"{who.mention if who else '?'} msa7 **{what}**. {line} {result}")
    urgent = (not ok or flags.get("unknown") or flags.get("above")
              or flags.get("kick_failed") or flags.get("strip_failed")
              or flags.get("voice_disconnect_failed")
              or flags.get("timeout_failed") or flags.get("invites_failed")
              or flags.get("burst_n", 0) in (10, 50))
    if urgent or not flags.get("burst"):
        missing = _missing_perms(guild)
        text = (f"🛡️ Delete guard f **{guild.name}**: {who or '?'} msa7 **{what}**.\n"
                f"{line}\n{result}")
        if missing:
            text += f"\nPermissions na9sin 3andi: {', '.join(missing)}."
        if flags.get("burst_n", 0) >= 10:
            text += f"\n⚠️ Ba9i kay-msa7 ({flags['burst_n']} deletes f nafs lincident): strip ma wa9foch."
        if flags.get("above"):
            text += "\n⚠️ Role dyalo fou9 dyali: ma 9dartch n-hayad lih kolchi wla n-kikih, dakhal nta daba."
        await _alert_owner(bot, guild, text,
                           "urgent" if urgent else f"incident-{who.id if who else 0}")


async def role_delete_guard(bot, role):
    """Deleted role comes back exactly + members get it back, deleter
    stripped on first, kicked on repeat. Only guild owner + GOGO exempt.
    @everyone cannot be deleted in Discord at all; managed (bot/integration)
    roles cannot be recreated and are left alone."""
    guild = role.guild
    if not _enabled(bot, guild.id) or role.is_default() or role.managed:
        return
    if _is_own_delete("role", guild.id, role.id):
        _role_snap.get(guild.id, {}).pop(role.id, None)
        return
    key = (guild.id, "role", role.id)
    if not _guard_begin(key):
        return
    try:
        snap = _role_snap.get(guild.id, {}).get(role.id)
        had_snap = snap is not None
        if not had_snap:
            # deleted before any snapshot (startup race): role object still
            # has name/colour/perms, but members list is already empty
            snap = {"name": role.name, "color": role.color.value,
                    "hoist": role.hoist, "mentionable": role.mentionable,
                    "permissions": role.permissions.value,
                    "position": role.position, "members": []}
        who, entry_ts, status = await _audit_lookup(
            guild, discord.AuditLogAction.role_delete, role.id)
        if not _enabled(bot, guild.id):
            return
        if who is not None and _delete_exempt(bot, guild, who):
            _role_snap.get(guild.id, {}).pop(role.id, None)
            return
        await _role_guard_core(bot, guild, role.id, role.name, snap, who,
                               entry_ts or time.time(), had_snap, status)
    finally:
        _guard_end(key)


async def _role_guard_core(bot, guild, old_id, name, snap, who, event_ts,
                           had_snap=True, status="found"):
    line, flags = await _punish_or_unknown(bot, guild, who, f"role {name}",
                                           event_ts, status)
    result, ok, new_ch = "", False, None
    for attempt in range(3):
        lock = _recreate_locks.setdefault(guild.id, asyncio.Lock())
        try:
            async with lock:
                # a non-admin bot cannot grant permissions it does not
                # hold; asking fails the WHOLE recreate, so mask to ours
                perms = int(snap["permissions"])
                if guild.me is not None and not guild.me.guild_permissions.administrator:
                    perms &= guild.me.guild_permissions.value
                kw = {}
                if snap.get("unicode_emoji"):
                    kw["unicode_emoji"] = snap["unicode_emoji"]
                new = await guild.create_role(
                    name=snap["name"], colour=discord.Colour(snap["color"]),
                    hoist=snap["hoist"], mentionable=snap["mentionable"],
                    permissions=discord.Permissions(perms),
                    reason=f"role guard: {who or '?'} deleted it", **kw)
                _role_remap[old_id] = new.id
                if guild.me is not None:
                    try:
                        await new.edit(position=max(1, min(
                            snap["position"], guild.me.top_role.position - 1)),
                            reason="role guard: position")
                    except discord.HTTPException:
                        pass
                for cid, cs in list(_chan_snap.get(guild.id, {}).items()):
                    for o in cs.get("overwrites", []):
                        if o["type"] == "role" and o["id"] == old_id:
                            ch = guild.get_channel(cid)
                            if ch is not None:
                                try:
                                    await ch.set_permissions(
                                        new, overwrite=discord.PermissionOverwrite.from_pair(
                                            discord.Permissions(o["allow"]),
                                            discord.Permissions(o["deny"])),
                                        reason="role guard: overwrites")
                                except discord.HTTPException:
                                    pass
                            o["id"] = new.id
                sem = asyncio.Semaphore(4)
                given = [0]

                async def give(uid):
                    m = guild.get_member(uid)
                    if m is None or (who is not None and m.id == who.id):
                        return
                    async with sem:
                        try:
                            await m.add_roles(new, reason="role guard: give back")
                            given[0] += 1
                        except discord.HTTPException:
                            pass
                await asyncio.gather(*(give(u) for u in snap.get("members", [])))
                cfg = bot.config.get(str(guild.id)) if isinstance(
                    getattr(bot, "config", None), dict) else None
                if isinstance(cfg, dict) and _remap_channel_id(cfg, old_id, new.id):
                    if flags.get("burst"):
                        _persist_soon(bot)
                    else:
                        try:
                            bot.persist()
                        except Exception:
                            _persist_soon(bot)
                _role_snap.setdefault(guild.id, {})[new.id] = dict(snap, id=new.id)
                _role_snap[guild.id].pop(old_id, None)
                _snap_persist_soon(immediate=not flags.get("burst"))
                result = f"role rja3 bhal ma kan, t3ta l {given[0]} members"
                if not had_snap:
                    result += " (members ma kanouch msajlin, ma rja3 lihomch)"
                ok = True
            break
        except discord.Forbidden as e:
            result = f"ma 9dartch n-rja3 role ({e})"
            break                 # missing permission will not heal in seconds
        except Exception as e:
            result = f"ma 9dartch n-rja3 role ({e})"
            if attempt < 2:
                await asyncio.sleep(_RECREATE_BACKOFF[attempt])
    await _after_guard(bot, guild, who, f"role {name}", line, flags, result, ok)


def _resolve_emoji(guild, value):
    if value is None:
        return None
    if isinstance(value, int):
        return guild.get_emoji(value)
    return value


async def _recreate_channel(bot, guild, ch, snap, who):
    """Clone first (exact); if clone fails (category gone, overwrite
    target gone, type limits) rebuild from snapshot as the SAME type:
    news/forum/stage must not come back as plain text."""
    clone_err = None
    if ch is not None:
        try:
            return await ch.clone(reason=f"channel guard: {who or '?'} deleted it")
        except Exception as e:
            clone_err = e
            bot.log(f"[channelguard] clone #{ch.name} failed ({e}), rebuilding from snapshot")
    if not snap:
        raise clone_err or RuntimeError("no snapshot to rebuild from")
    ows = {}
    for o in snap.get("overwrites", []):
        oid = _role_remap.get(o["id"], o["id"]) if o["type"] == "role" else o["id"]
        target = (guild.get_role(oid) if o["type"] == "role"
                  else guild.get_member(oid))
        if target is not None:
            ows[target] = discord.PermissionOverwrite.from_pair(
                discord.Permissions(o["allow"]), discord.Permissions(o["deny"]))
    cat_id = _cat_remap.get(snap.get("category"), snap.get("category"))
    cat = guild.get_channel(cat_id) if cat_id else None
    if not isinstance(cat, discord.CategoryChannel):
        cat = None
    kind, why = snap.get("type"), "channel guard: rebuild"
    if kind == "category":
        return await guild.create_category(snap["name"], overwrites=ows, reason=why)
    if kind == "voice":
        bitrate = min(snap.get("bitrate") or 64000,
                      getattr(guild, "bitrate_limit", 64000) or 64000)
        kw = {}
        if snap.get("rtc_region"):
            kw["rtc_region"] = snap["rtc_region"]
        if snap.get("video_quality") is not None and hasattr(discord, "VideoQualityMode"):
            kw["video_quality_mode"] = discord.VideoQualityMode(snap["video_quality"])
        return await guild.create_voice_channel(
            snap["name"], overwrites=ows, category=cat, bitrate=bitrate,
            user_limit=snap.get("user_limit") or 0, reason=why, **kw)
    if kind == "stage_voice":
        return await guild.create_stage_channel(
            snap["name"], overwrites=ows, category=cat,
            topic=snap.get("topic") or None, reason=why)
    if kind == "forum":
        kw = {}
        if snap.get("forum_layout") is not None and hasattr(discord, "ForumLayoutType"):
            kw["default_forum_layout"] = discord.ForumLayoutType(snap["forum_layout"])
        if snap.get("forum_sort") is not None and hasattr(discord, "SortOrderType"):
            kw["default_sort_order"] = discord.SortOrderType(snap["forum_sort"])
        reaction = _resolve_emoji(guild, snap.get("forum_reaction"))
        if reaction is not None:
            kw["default_reaction_emoji"] = reaction
        tags = []
        for t in snap.get("forum_tags", []):
            try:
                tags.append(discord.ForumTag(
                    name=t["name"], emoji=_resolve_emoji(guild, t.get("emoji")),
                    moderated=bool(t.get("moderated"))))
            except Exception:
                pass
        if tags:
            kw["available_tags"] = tags
        return await guild.create_forum(
            snap["name"], overwrites=ows, category=cat, topic=snap.get("topic"),
            nsfw=bool(snap.get("nsfw")), slowmode_delay=snap.get("slowmode") or 0,
            default_thread_slowmode_delay=snap.get("thread_slowmode") or 0,
            reason=why, **kw)
    # text + news (announcement): followers/webhooks are gone for good,
    # but the type itself must come back
    kw = {}
    if snap.get("archive"):
        kw["default_auto_archive_duration"] = snap["archive"]
    if kind == "news":
        try:
            return await guild.create_text_channel(
                snap["name"], overwrites=ows, category=cat, topic=snap.get("topic"),
                nsfw=bool(snap.get("nsfw")), slowmode_delay=snap.get("slowmode") or 0,
                news=True, reason=why, **kw)
        except Exception as e:
            bot.log(f"[channelguard] news rebuild failed ({e}), plain text instead")
    return await guild.create_text_channel(
        snap["name"], overwrites=ows, category=cat, topic=snap.get("topic"),
        nsfw=bool(snap.get("nsfw")), slowmode_delay=snap.get("slowmode") or 0,
        reason=why, **kw)


async def _repost_panels(bot, guild, old_id, new):
    """adam 2026-12-26: recreated channel comes back EMPTY - messages do
    not return, so a deleted #verify lost its Verify me button and new
    members were stuck. Repost known panels whose saved channel_id was
    just remapped to this clone (verify / get-rol / assistant), plus
    tickets by name (its config stores no channel_id). Leaderboard
    self-heals in invites.refresh_leaderboard. Each failure logged,
    never blocks the guard."""
    cfg = bot.config.get(str(guild.id)) if isinstance(
        getattr(bot, "config", None), dict) else None
    if not isinstance(cfg, dict) or not hasattr(new, "send"):
        return
    name = (getattr(new, "name", "") or "").casefold()
    def _is(block):
        cid = (cfg.get(block) or {}).get("channel_id")
        return cid is not None and str(cid) == str(new.id)
    # verify: config match, or name fallback when channel_id was never
    # saved (then save the new id so the gate points here from now on)
    ver = cfg.get("verification") or {}
    if ver and (_is("verification") or "verify" in name):
        try:
            from modules import VerifyPanel
            await new.send(
                ver.get("text") or "Press the button to verify yourself and unlock the server.",
                view=VerifyPanel(ver.get("button_label") or "Verify me"))
            if str(ver.get("channel_id")) != str(new.id):
                ver["channel_id"] = new.id
                cfg["verification"] = ver
                bot.persist()
            bot.log(f"[guard] verify panel reposted in #{new.name}")
        except Exception as e:
            bot.log(f"[guard] verify panel repost failed in #{new.name}: {e}")
    if _is("getrole"):
        try:
            import getroles
            msg = await getroles.post_panel(bot, guild, new)
            bot.log(f"[guard] get-rol panel repost in #{new.name}: {msg}")
        except Exception as e:
            bot.log(f"[guard] get-rol panel repost failed in #{new.name}: {e}")
    if _is("assistant") or "ask-gogo" in name:
        try:
            import assistant as _asst
            await new.send("🤖 **GOGO Assistant**\ndghat 3la zrar bach tsawel GOGO nichan a sahbi.\n"
                           "t9dar hta tktab soualek hna 3adi 😎", view=_asst.GogoPanel())
            bot.log(f"[guard] Start Chat panel reposted in #{new.name}")
        except Exception as e:
            bot.log(f"[guard] Start Chat repost failed in #{new.name}: {e}")
    if cfg.get("tickets") and "ticket" in name:
        try:
            from modules import TicketPanel
            await new.send("Need help? Press the button to open a private ticket.",
                           view=TicketPanel())
            bot.log(f"[guard] ticket panel reposted in #{new.name}")
        except Exception as e:
            bot.log(f"[guard] ticket panel repost failed in #{new.name}: {e}")

async def channel_delete_guard(bot, ch):
    """Deleted channel comes back unless guild owner account or GOGO did it."""
    guild = ch.guild
    if not _enabled(bot, guild.id):
        return
    if _is_own_delete("channel", guild.id, ch.id):
        _chan_snap.get(guild.id, {}).pop(ch.id, None)
        return
    key = (guild.id, "channel", ch.id)
    if not _guard_begin(key):
        return
    try:
        snap = _chan_snap.get(guild.id, {}).get(ch.id)
        who, entry_ts, status = await _audit_lookup(
            guild, discord.AuditLogAction.channel_delete, ch.id)
        if not _enabled(bot, guild.id):
            return                # owner turned it off mid-burst: stop
        if who is not None and _delete_exempt(bot, guild, who):
            _chan_snap.get(guild.id, {}).pop(ch.id, None)
            return
        await _channel_guard_core(bot, guild, ch, ch.id, ch.name, ch.position,
                                  snap, who, entry_ts or time.time(), status)
    finally:
        _guard_end(key)


async def _channel_guard_core(bot, guild, ch, old_id, name, position, snap,
                              who, event_ts, status="found"):
    line, flags = await _punish_or_unknown(bot, guild, who, f"channel #{name}",
                                           event_ts, status)
    result, ok = "", False
    for attempt in range(3):
        lock = _recreate_locks.setdefault(guild.id, asyncio.Lock())
        try:
            async with lock:
                new = await _recreate_channel(bot, guild, ch, snap, who)
                # category: clone of a child whose category also died
                # lands uncategorised; move it into the recreated
                # category if that already exists, else the category
                # guard moves it when the category comes back (its snap
                # still points at the old category id below)
                want_cat = None
                if snap and snap.get("type") != "category" and snap.get("category"):
                    want_cat = guild.get_channel(
                        _cat_remap.get(snap["category"], snap["category"]))
                    if not isinstance(want_cat, discord.CategoryChannel):
                        want_cat = None
                try:
                    if want_cat is not None and getattr(new, "category_id", None) != want_cat.id:
                        await new.edit(position=position, category=want_cat,
                                       reason="channel guard: position+category")
                    else:
                        await new.edit(position=position, reason="channel guard: position")
                except discord.HTTPException:
                    pass
                if snap:
                    # clone drops overwrites whose role was deleted too;
                    # reapply any snap overwrite now resolvable + missing
                    for o in snap.get("overwrites", []):
                        oid = _role_remap.get(o["id"], o["id"]) if o["type"] == "role" else o["id"]
                        target = (guild.get_role(oid) if o["type"] == "role"
                                  else guild.get_member(oid))
                        if target is None:
                            continue
                        cur = (getattr(new, "overwrites", {}) or {}).get(target)
                        if cur is not None:
                            allow, deny = cur.pair()
                            if allow.value == o["allow"] and deny.value == o["deny"]:
                                continue
                        try:
                            await new.set_permissions(
                                target, overwrite=discord.PermissionOverwrite.from_pair(
                                    discord.Permissions(o["allow"]),
                                    discord.Permissions(o["deny"])),
                                reason="channel guard: overwrites")
                        except discord.HTTPException:
                            pass
                if snap and snap.get("type") == "category":
                    _cat_remap[old_id] = new.id
                    for cid, cs in list(_chan_snap.get(guild.id, {}).items()):
                        if cs.get("category") == old_id:
                            child = guild.get_channel(cid)
                            if child is not None:
                                try:
                                    await child.edit(
                                        category=new, position=cs.get("position", child.position),
                                        reason="channel guard: category back")
                                except discord.HTTPException:
                                    pass
                            cs["category"] = new.id
                if snap:
                    stored = dict(snap, id=new.id)
                    if want_cat is not None:
                        stored["category"] = want_cat.id
                    _chan_snap.setdefault(guild.id, {})[new.id] = stored
                else:
                    _snap_channel(new)
                _chan_snap.get(guild.id, {}).pop(old_id, None)
                cfg = bot.config.get(str(guild.id)) if isinstance(
                    getattr(bot, "config", None), dict) else None
                if isinstance(cfg, dict) and _remap_channel_id(cfg, old_id, new.id):
                    if flags.get("burst"):
                        _persist_soon(bot)
                    else:
                        try:
                            bot.persist()
                        except Exception:
                            _persist_soon(bot)
                _snap_persist_soon(immediate=not flags.get("burst"))
                new_ch = new
                result = f"rja3to: {new.mention}."
                if snap and getattr(new.type, "name", None) != snap.get("type"):
                    result += f" (type rja3 {new.type.name} machi {snap.get('type')})"
                ok = True
            break
        except discord.Forbidden as e:
            result = f"ma 9dartch n-rja3o ({e})."
            break
        except Exception as e:
            result = f"ma 9dartch n-rja3o ({e})."
            if attempt < 2:
                await asyncio.sleep(_RECREATE_BACKOFF[attempt])
    if ok and new_ch is not None:
        await _repost_panels(bot, guild, old_id, new_ch)
    await _after_guard(bot, guild, who, f"#{name}", line, flags, result, ok)


async def reconcile_offline(bot, guild):
    """Deletes while GOGO was offline fire no event. On startup, compare
    the persisted snapshot with the guild and act ONLY where the audit
    log positively names a non-exempt deleter (snapshot <=7 days old):
    owner/GOGO/unknown deletes are dropped, never resurrected blind."""
    try:
        with open(_snap_file(), encoding="utf-8") as f:
            data = json.load(f)
        saved = data.get(str(guild.id)) if isinstance(data, dict) else None
    except (OSError, ValueError):
        return
    if not isinstance(saved, dict) or time.time() - float(saved.get("ts") or 0) > 7 * 86400:
        return
    if not _enabled(bot, guild.id):
        return
    done = 0
    for kind, action in (("channel", discord.AuditLogAction.channel_delete),
                         ("role", discord.AuditLogAction.role_delete)):
        snaps = saved.get("channels" if kind == "channel" else "roles")
        if not isinstance(snaps, dict):
            continue
        for sid, snap in list(snaps.items())[:500]:
            if done >= 500 or not isinstance(snap, dict):
                break
            try:
                old_id = int(sid)
            except (TypeError, ValueError):
                continue
            live = (guild.get_channel(old_id) if kind == "channel"
                    else guild.get_role(old_id))
            if live is not None:
                continue
            key = (guild.id, kind, old_id)
            if not _guard_begin(key):
                continue
            try:
                who, entry_ts, status = await _audit_lookup(
                    guild, action, old_id, window=7 * 86400, delays=(0,))
                if who is None or _delete_exempt(bot, guild, who) \
                        or _is_own_delete(kind, guild.id, old_id):
                    continue
                bot.log(f"[guard] offline delete found: {kind} {snap.get('name')} by {who}")
                if kind == "channel":
                    _chan_snap.setdefault(guild.id, {})[old_id] = snap
                    await _channel_guard_core(
                        bot, guild, None, old_id, snap.get("name", "?"),
                        snap.get("position", 0), snap, who,
                        entry_ts or time.time(), status)
                else:
                    _role_snap.setdefault(guild.id, {})[old_id] = snap
                    await _role_guard_core(
                        bot, guild, old_id, snap.get("name", "?"), snap, who,
                        entry_ts or time.time(), True, status)
                done += 1
                await asyncio.to_thread(_write_snap_file)
            finally:
                _guard_end(key)
    if done:
        bot.log(f"[guard] offline reconcile restored {done} in {guild.name}")


_CHANNEL_FIELDS = ("name", "topic", "nsfw", "slowmode_delay", "bitrate",
                   "user_limit", "position", "category_id")


def _channel_fingerprint(ch):
    ows = []
    for target, ow in (getattr(ch, "overwrites", {}) or {}).items():
        try:
            allow, deny = ow.pair()
            ows.append((target.id, allow.value, deny.value))
        except Exception:
            ows.append((getattr(target, "id", 0), repr(ow), ""))
    return (tuple(getattr(ch, f, None) for f in _CHANNEL_FIELDS),
            tuple(sorted(ows)))


async def channel_update_guard(bot, before, after):
    """Renamed / re-permissioned / moved channel is put back unless
    guild-owner account or GOGO (Owner/Founder role can be hacked).

    Unknown executor splits two ways (adam 2026-12-28, "kifach
    mayraja3ch"): audit log FORBIDDEN (no View Audit Log) = leave it
    and alert, reverting blind would also undo adam's own renames.
    Audit log readable but entry MISSING after the lookup delays =
    revert once; the revert's own gateway event is recognised by the
    fingerprint of the restored state, so it cannot loop into 429,
    while a different new change is still handled."""
    guild = after.guild
    if not _enabled(bot, guild.id):
        return
    own = _own_channel_changes.get(after.id)
    if own is not None:
        if time.monotonic() > own[0]:
            _own_channel_changes.pop(after.id, None)
        elif _channel_fingerprint(after) == own[1]:
            return                      # GOGO's own revert landing
    if before.overwrites == after.overwrites and all(
            getattr(before, f, None) == getattr(after, f, None)
            for f in _CHANNEL_FIELDS):
        return
    who, status = None, "missing"
    _event_ts = time.time()
    for _act_name in ("channel_update", "overwrite_create",
                      "overwrite_update", "overwrite_delete"):
        _act = getattr(discord.AuditLogAction, _act_name, None)
        if _act is None:
            continue
        who, _ts, status = await _audit_lookup(
            guild, _act, after.id, window=60, min_ts=_event_ts - 5)
        if who is not None or status == "forbidden":
            break
    if who is not None and _delete_exempt(bot, guild, who):
        return
    if who is None and status == "forbidden":
        bot.log(f"[channelguard] ? changed #{before.name}: "
                f"no View Audit Log, left as is")
        await _alert_owner(bot, guild,
                           f"🛡️ Channel **#{before.name}** tbadal w ma "
                           f"3andich View Audit Log bach na3raf chkoun, "
                           f"khallito kima howa. 3ti GOGO View Audit Log "
                           f"bach yrja3 tbadilat li machi dyalek.",
                           "channel-unknown")
        return
    _own_channel_changes[after.id] = (time.monotonic() + 120,
                                      _channel_fingerprint(before))
    try:
        kw = {"name": before.name, "overwrites": before.overwrites,
              "position": before.position}
        for f in ("topic", "nsfw", "slowmode_delay", "bitrate", "user_limit"):
            if hasattr(before, f):
                kw[f] = getattr(before, f)
        if getattr(before, "category_id", None) != getattr(after, "category_id", None):
            kw["category"] = guild.get_channel(before.category_id) \
                if before.category_id else None
        await after.edit(reason=f"channel guard: {who or '?'} changed it",
                         **kw)
        result = "rja3to kima kan."
    except Exception as e:
        _own_channel_changes.pop(after.id, None)
        result = f"ma 9dartch n-rja3o ({e})"
    if before.overwrites != after.overwrites:
        await _perm_punish(bot, guild, who)
    bot.log(f"[channelguard] {who or '?'} changed #{before.name}: {result}")
    await _guard_log(bot, guild, "🛡️ Channel guard",
                     f"{who.mention if who else '?'} badal **#{before.name}**. {result}")
    if who is None:
        await _alert_owner(bot, guild,
                           f"🛡️ Channel **#{before.name}** tbadal w ma 3raftch "
                           f"chkoun (audit log ma gal walou). {result}",
                           "channel-unknown")


async def check_raid(bot, message):
    """Anti-raid: brand-new account (<7 days) spamming or posting links is
    stopped at once (delete + 1h timeout + owner alert). Old members and
    staff are never touched."""
    guild, author = message.guild, message.author
    if not guild or author.bot or not _enabled(bot, guild.id):
        return False
    member = guild.get_member(author.id) or author
    if _channel_allowed(bot, guild, member):
        return False
    if getattr(member, "guild_permissions", None) and member.guild_permissions.manage_messages:
        return False
    age_days = (datetime.now(timezone.utc) - author.created_at).days
    if age_days >= 7:
        return False
    text = message.content or ""
    # Discord invite links follow adam warn/kick rule, not antiraid.
    _no_invite = re.sub(r"(?:https?://)?(?:(?:www|canary|ptb)\.)?(?:discord\.gg/|discord(?:app)?\.com/invite/)[\w-]+", "", text, flags=re.I)
    has_link = bool(re.search(r"https?://|www\.", _no_invite, re.I))
    now = time.monotonic()
    hits = [h for h in _raid_hits.get((guild.id, author.id), []) if now - h < 10]
    hits.append(now)
    _raid_hits[(guild.id, author.id)] = hits
    if not has_link and len(hits) < 5:
        return False
    try:
        await message.delete()
    except discord.HTTPException:
        pass
    try:
        await member.timeout(timedelta(hours=1), reason="anti-raid: new account spam/links")
    except discord.HTTPException:
        pass
    bot.log(f"[antiraid] {author} (account {age_days}d) stopped in {guild.name}")
    try:
        await message.channel.send(
            f"🚨 {member.mention} compte jdid w spam/links: t-wa9afti 1h. "
            "Ila nta member ha9i9i, tsanna w hdar m3a staff.", delete_after=15)
        await bot.event_log(guild, "mod", "🚨 Anti-raid",
                            f"{member.mention} (compte {age_days} nhar) t-wa9af 1h: spam/links.",
                            0xE74C3C)
    except Exception:
        pass
    return True



# --- staff watch + absent-member DM (adam 2026-12-15, ideas 11+13) ----------
_staff_hits = {}
_ABSENT_LINES = [
    "Salam {name} 👋 Ghayab 3lina simana, fin kenti? HERMANOS kay-tsannak, rja3 hdar m3ana chwia.",
    "Ahla {name}, ma banch lik atar had simana 😄 Kolchi mzyan? Server na9so hdartek, rja3.",
    "{name} fin ghbarti a sahbi? Simana bla bik f HERMANOS, rja3 ghir salam w sir 😂",
    "Salam {name} 🌙 GOGO tfakrek: ghayab simana. Ila kolchi mzyan, douz l server goul salam.",
]


async def staff_watch(bot, guild, user, kind):
    """Idea 11: staff abusing permissions (many bans/kicks fast) is stopped:
    dangerous roles below GOGO are removed and adam is alerted. Only
    guild-owner account + GOGO exempt (Owner/Founder role can be hacked)."""
    if user is None or _delete_exempt(bot, guild, user):
        return
    now = time.monotonic()
    hits = [h for h in _staff_hits.get((guild.id, user.id), []) if now - h < 600]
    hits.append(now)
    _staff_hits[(guild.id, user.id)] = hits
    long_key = (guild.id, user.id, "day")
    long_hits = [h for h in _redteam_hits.get(long_key, [])
                 if now - h < 86400]
    long_hits.append(now)
    _redteam_hits[long_key] = long_hits
    if len(long_hits) == 3:
        await _alert_owner(
            bot, guild,
            f"👀 {user} dar 3 ban/kick/prune/unban/timeout f nhar f "
            f"**{guild.name}**. Chouf wach normal.",
            f"staffslow:{user.id}")
    if len(hits) < 5 and len(long_hits) < 8:
        return
    hits = hits if len(hits) >= 5 else long_hits
    _staff_hits[(guild.id, user.id)] = []
    member = guild.get_member(user.id)
    removed = []
    if member:
        dangerous = [r for r in member.roles if not r.is_default() and not r.managed
                     and r < guild.me.top_role and any(
                         getattr(r.permissions, perm, False) for perm in (
                             "administrator", "ban_members", "kick_members",
                             "manage_guild", "manage_roles", "manage_channels"))]
        if dangerous:
            try:
                await member.remove_roles(*dangerous, reason="staff watch: permission abuse")
                removed = [r.name for r in dangerous]
            except discord.HTTPException:
                pass
    bot.log(f"[staffwatch] {user} did {len(hits)}x {kind} in {guild.name}, removed {removed}")
    try:
        await bot.event_log(guild, "mod", "👀 Staff watch",
                            f"{user.mention} dar **{len(hits)} {kind}** f 10 d9aya9. "
                            f"Hayadt lih roles: {', '.join(removed) or 'walou (role dyalo fou9i)'}.",
                            0xE74C3C)
        owner = guild.owner or await guild.fetch_member(guild.owner_id)
        await owner.send(f"👀 Staff watch f **{guild.name}**: {user} dar {len(hits)} {kind} "
                         f"f 10 d9aya9. Roles li thaydo: {', '.join(removed) or 'walou'}.")
    except Exception:
        pass


async def absent_dm_loop(bot):
    """Idea 13: member silent for a week gets one friendly DM from GOGO.
    Once per absence, max 5 per day, never bots or Owner/Founder."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            conn = bot.db.conn
            conn.execute("CREATE TABLE IF NOT EXISTS absent_dm("
                         "guild INTEGER, user INTEGER, last_seen REAL, ts REAL, "
                         "PRIMARY KEY(guild, user))")
            conn.commit()
            sent_today = conn.execute(
                "SELECT COUNT(*) FROM absent_dm WHERE ts > ?",
                (time.time() - 86400,)).fetchone()[0]
            for guild in bot.guilds:
                if sent_today >= 5:
                    break
                try:
                    rows = conn.execute(
                        "SELECT user, last_seen FROM brain_style WHERE guild=? "
                        "AND last_seen > 0 AND last_seen < ? AND last_seen > ?",
                        (guild.id, time.time() - 7 * 86400,
                         time.time() - 21 * 86400)).fetchall()
                except Exception:
                    continue
                for uid, last_seen in rows:
                    if sent_today >= 5:
                        break
                    member = guild.get_member(uid)
                    if not member or member.bot or _channel_allowed(bot, guild, member):
                        continue
                    prev = conn.execute(
                        "SELECT last_seen FROM absent_dm WHERE guild=? AND user=?",
                        (guild.id, uid)).fetchone()
                    if prev and prev[0] >= last_seen:
                        continue          # already DM'd for this absence
                    line = _ABSENT_LINES[uid % len(_ABSENT_LINES)].format(
                        name=member.display_name)
                    try:
                        await member.send(line)
                    except discord.HTTPException:
                        continue
                    conn.execute(
                        "INSERT OR REPLACE INTO absent_dm VALUES(?,?,?,?)",
                        (guild.id, uid, last_seen, time.time()))
                    conn.commit()
                    sent_today += 1
                    bot.log(f"[absent] DM sent to {member} in {guild.name}")
        except Exception as e:
            bot.log(f"[absent] loop error: {e}")
        await asyncio.sleep(12 * 3600)


# --- red team 2026-12-26: attacker who does NOT delete -------------------
# Delete guard stops channel/role deletes, but a hacked staff/Owner-role
# account could still rename everything, grant itself Administrator,
# change server settings, plant a webhook, purge messages, add a bot,
# delete emojis/stickers/threads/invites, or ban slowly. Same rule as
# deletes: only guild-owner account + GOGO exempt (Owner/Founder ROLE
# can be hacked). Destructive changes are reverted where Discord allows;
# permission escalation / webhook plant / bulk purge / bot-add also
# strip + timeout the actor via the delete-incident punish (memory:
# second incident kicks). Legit staff edits by non-owner will revert:
# adam choice if staff should keep rename/settings rights.
_DANGEROUS_PERMS = ("administrator", "manage_guild")
_own_redteam = {}       # (guild_id, kind, target_id) -> ts, GOGO reverting
_webhook_snap = {}      # guild_id -> {webhook_id: dict}
_redteam_hits = {}      # (guild_id, user_id, kind) -> [monotonic]


def _own_mark(kind, guild_id, target_id, fingerprint=None):
    _own_redteam[(guild_id, kind, target_id)] = (time.time(), fingerprint)


def _own_recent(kind, guild_id, target_id):
    entry = _own_redteam.get((guild_id, kind, target_id))
    if not entry:
        return False
    ts = entry[0] if isinstance(entry, tuple) else entry
    return time.time() - ts < 120


def _own_is_own_event(kind, guild_id, target_id, fingerprint):
    """True only for the gateway event of GOGO's own revert landing
    (state == the restored fingerprint). A plain 120s id window also
    shielded an attacker who re-changed the same role/guild/thread
    right after GOGO reverted it: the second change stood forever
    (audit 2026-12-28, same pattern channel guard fixed that morning).
    A different new state is never shielded."""
    entry = _own_redteam.get((guild_id, kind, target_id))
    if not entry or not isinstance(entry, tuple):
        return False
    ts, stored = entry
    if time.time() - ts >= 120:
        _own_redteam.pop((guild_id, kind, target_id), None)
        return False
    return stored is not None and fingerprint == stored


def _role_fingerprint(role):
    return (getattr(role, "name", None), getattr(role, "hoist", None),
            getattr(role, "mentionable", None),
            getattr(role, "position", None),
            getattr(getattr(role, "permissions", None), "value", None),
            getattr(getattr(role, "color", None), "value", None))


_GUILD_SIMPLE = ("name", "description", "verification_level",
                 "explicit_content_filter", "default_notifications",
                 "afk_timeout", "preferred_locale", "mfa_level")
_GUILD_CHANNELS = ("afk_channel", "system_channel", "rules_channel",
                   "public_updates_channel")
_GUILD_ASSETS = ("icon", "banner", "splash", "discovery_splash")


def _guild_fingerprint(guild):
    return (tuple(getattr(guild, f, None) for f in _GUILD_SIMPLE),
            tuple(getattr(getattr(guild, f, None), "id", None)
                  for f in _GUILD_CHANNELS),
            tuple(getattr(getattr(guild, f, None), "key", None)
                  for f in _GUILD_ASSETS))


def _thread_fingerprint(thread):
    return (getattr(thread, "name", None),
            getattr(thread, "archived", None),
            getattr(thread, "locked", None))


async def _redteam_executor(guild, action_name, target_id, window=120):
    action = getattr(discord.AuditLogAction, action_name, None)
    if action is None:
        return None, "missing"
    # reused targets, not only *_update: purge targets a channel, ban/
    # kick/unban/bot_add/prune target a user who can rejoin -- a stale
    # entry by adam inside the window would exempt the attacker (or
    # blame adam for a voluntary leave after his earlier kick)
    reused = action_name.endswith("_update") or action_name in (
        "message_bulk_delete", "ban", "kick", "unban", "bot_add",
        "member_prune")
    min_ts = time.time() - 5 if reused else None
    user, _ts, status = await _audit_lookup(guild, action, target_id,
                                            window=window, min_ts=min_ts)
    return user, status


async def _unknown_actor_alert(bot, guild, what):
    """Audit log unreadable / entry never landed: NEVER revert blind
    (it could be adam himself or GOGO on his order), but never stay
    silent either -- a dangerous grant/creation standing with no
    alert is how an attacker wins when View Audit Log is missing.
    Alert only; adam decides. DM is throttled inside _alert_owner."""
    await _redteam_alert(
        bot, guild, None, what,
        "khallito kima howa: ma 3raftch chkoun darha (audit log ma "
        "gal walou wla ma 3andich View Audit Log). Chouf b yadek a "
        "adam: ila ma kntich nta w ma amertich GOGO, haydo b yadek.")


async def _redteam_alert(bot, guild, who, what, result):
    bot.log(f"[redteam] {who or '?'} {what}: {result}")
    await _guard_log(bot, guild, "🛡️ Red-team guard",
                     f"{who.mention if who else '?'} {what}. {result}")
    await _alert_owner(bot, guild,
                       f"🛡️ Red-team guard f **{guild.name}**: "
                       f"{who or '?'} {what}.\n{result}",
                       f"redteam:{what[:40]}")


_perm_punish_last = {}

async def _perm_punish(bot, guild, who, what="permissions"):
    if who is None or _delete_exempt(bot, guild, who):
        return
    # Moving one role shifts the position of every role between, and
    # Discord fires an update for each: without this, one move = strip
    # + big DM repeated for every shifted role.
    key = (guild.id, who.id)
    if time.monotonic() - _perm_punish_last.get(key, -9999) < 120:
        return
    _perm_punish_last[key] = time.monotonic()
    member = guild.get_member(who.id)
    if member is None:
        return
    def _plain(r):
        return re.sub(r"\s+", " ", re.sub(r"[^\w ]", " ",
                      re.sub(r"\[.*?\]", " ", r.name))).strip().lower()
    keep = [r for r in member.roles if r.is_default()
            or _plain(r) in ("member", "hr member", "legend", "hr legend")]
    # Filter roles at/above GOGO: one such role fails the whole
    # remove_roles call, so even removable roles stayed (silent except).
    remove = [r for r in member.roles if r not in keep and not r.managed
              and r < guild.me.top_role]
    stuck = [r for r in member.roles if r not in keep and not r.managed
             and r >= guild.me.top_role]
    if stuck:
        bot.log(f"[permguard] ma 9dartch nhayad roles fo9 GOGO l {member}: "
                f"{', '.join(r.name for r in stuck)}")
    try:
        if remove:
            await member.remove_roles(*remove, reason="GOGO: permission modify")
    except Exception as e:
        bot.log(f"[permguard] strip {member} fchal: {e}")
    try:
        embed = discord.Embed(title=f"🛡️ Ma thawlch t9arb l {what}", description=f"# Mathawlch t9arb l {what} dyal server.", color=0xE74C3C)
        await member.send(embed=embed)
    except Exception:
        pass


async def _redteam_punish(bot, guild, who, what):
    if who is None or _delete_exempt(bot, guild, who):
        return ""
    line, _flags = await _delete_punish(bot, guild, who, what)
    return line


def _perm_names(perms):
    return {p for p in _DANGEROUS_PERMS if getattr(perms, p, False)}


async def role_update_guard(bot, before, after):
    guild = after.guild
    if not _enabled(bot, guild.id):
        return
    if _own_is_own_event("role", guild.id, after.id,
                         _role_fingerprint(after)):
        return                      # GOGO's own revert landing
    fields = ("name", "hoist", "mentionable", "position")
    changed = [f for f in fields
               if getattr(before, f, None) != getattr(after, f, None)]
    perm_before = getattr(getattr(before, "permissions", None), "value", None)
    perm_after = getattr(getattr(after, "permissions", None), "value", None)
    if perm_before != perm_after:
        changed.append("permissions")
    if getattr(getattr(before, "color", None), "value", None) != \
            getattr(getattr(after, "color", None), "value", None):
        changed.append("color")
    if not changed:
        return
    who, status = await _redteam_executor(guild, "role_update", after.id)
    if who is not None and _delete_exempt(bot, guild, who):
        return
    if who is None and status == "forbidden":
        # No View Audit Log: reverting blind would undo adam's own role
        # edits too. Leave it, but never silently (was: silent return,
        # so even a permission escalation stood with no alert).
        await _redteam_alert(
            bot, guild, None,
            f"badal role **{before.name}** ({', '.join(changed)})",
            "khallito kima howa: ma 3andich View Audit Log bach "
            "na3raf chkoun. 3ti GOGO View Audit Log.")
        return
    # who None + audit readable but entry missing: revert once, like
    # channel guard; the fingerprint stops GOGO's own event looping.
    escalated = _perm_names(after.permissions) - _perm_names(before.permissions)
    kw = {}
    if "name" in changed and not after.is_default():
        kw["name"] = before.name
    if "permissions" in changed:
        kw["permissions"] = before.permissions
    if "color" in changed:
        kw["colour"] = before.color
    if "hoist" in changed:
        kw["hoist"] = before.hoist
    if "mentionable" in changed:
        kw["mentionable"] = before.mentionable
    _own_mark("role", guild.id, after.id, _role_fingerprint(before))
    result = "rja3t role kima kan."
    try:
        if kw:
            await after.edit(reason=f"role guard: {who or '?'} changed it", **kw)
        if "position" in changed and guild.me is not None and \
                not after.is_default():
            if after < guild.me.top_role:
                await after.edit(position=max(1, min(before.position,
                                                     guild.me.top_role.position - 1)),
                                 reason=f"role guard: {who or '?'} moved it")
            else:
                # Discord forbids editing a role at/above GOGO's top
                # role: say so instead of claiming it was put back.
                result = (f"role **{after.name}** wlla fou9 GOGO, "
                          "ma 9dartch nrj3o. Harak role dyal GOGO l fou9 "
                          "w rja3 role b yadek.")
    except Exception as e:
        result = f"ma 9dartch nrja3 role ({e})."
    if "permissions" in changed or "position" in changed:
        await _perm_punish(bot, guild, who,
                           "permissions" if "permissions" in changed
                           else "position dyal roles")
    # adam 2026-12-29: permission modify = strip only, no timeout/ban
    await _redteam_alert(bot, guild, who,
                         f"badal role **{before.name}** ({', '.join(changed)})",
                         result)


async def guild_update_guard(bot, before, after):
    if not _enabled(bot, after.id):
        return
    if _own_is_own_event("guild", after.id, after.id,
                         _guild_fingerprint(after)):
        return                      # GOGO's own revert landing
    simple = _GUILD_SIMPLE
    changed = [f for f in simple
               if getattr(before, f, None) != getattr(after, f, None)]
    for f in _GUILD_CHANNELS:
        if getattr(getattr(before, f, None), "id", None) != \
                getattr(getattr(after, f, None), "id", None):
            changed.append(f)
    for f in _GUILD_ASSETS:
        if getattr(getattr(before, f, None), "key", None) != \
                getattr(getattr(after, f, None), "key", None):
            changed.append(f)
    if not changed:
        return
    who, status = await _redteam_executor(after, "guild_update", after.id)
    if who is None and status == "forbidden":
        # Was: blind revert even with no View Audit Log, undoing adam's
        # own settings changes. Leave + alert, like channel guard.
        await _redteam_alert(
            bot, after, None,
            f"badal server settings ({', '.join(changed)})",
            "khallithom kima homa: ma 3andich View Audit Log bach "
            "na3raf chkoun. 3ti GOGO View Audit Log.")
        return
    if who is not None and _delete_exempt(bot, after, who):
        if who.id == after.owner_id:
            # hacked guild-owner cannot be stopped by any bot; make it
            # visible to staff log at least (adam choice: panic mode)
            await _guard_log(bot, after, "👑 Server settings",
                             f"mol server badal settings ({', '.join(changed)}).")
        return
    kw = {}
    for f in simple:
        if f in changed and f != "mfa_level":
            kw[f] = getattr(before, f, None)
    for f in ("afk_channel", "system_channel", "rules_channel",
              "public_updates_channel"):
        if f in changed:
            kw[f] = getattr(before, f, None)
    for f in ("icon", "banner", "splash", "discovery_splash"):
        if f in changed:
            asset = getattr(before, f, None)
            try:
                kw[f] = await asset.read() if asset is not None else None
            except Exception:
                pass
    _own_mark("guild", after.id, after.id, _guild_fingerprint(before))
    result = "rja3t settings kima kano."
    _failed = []
    try:
        # One edit = one gateway event, recognised by fingerprint.
        # Per-field edits each fired an intermediate event that did
        # not match the restored state.
        if kw:
            await after.edit(
                reason=f"guild guard: {who or '?'} changed settings", **kw)
    except Exception:
        for _k, _v in kw.items():
            try:
                await after.edit(
                    reason=f"guild guard: {who or '?'} changed settings",
                    **{_k: _v})
            except Exception:
                _failed.append(_k)
    if _failed:
        result = f"rja3t settings, gha {', '.join(_failed)} ma trja3ch."
    if "mfa_level" in changed:
        result += " MFA level ma kaytrja3ch b bot, choufo b yadek."
    await _perm_punish(bot, after, who, "server settings")
    await _redteam_alert(bot, after, who,
                         f"badal server settings ({', '.join(changed)})",
                         result)


async def _asset_bytes(obj):
    try:
        return await obj.read()
    except Exception:
        return None


async def emojis_update_guard(bot, guild, before, after):
    if not _enabled(bot, guild.id):
        return
    before_map = {e.id: e for e in before}
    after_map = {e.id: e for e in after}
    for eid, emoji in before_map.items():
        if eid not in after_map:
            who, _s = await _redteam_executor(guild, "emoji_delete", eid)
            if who is None or _delete_exempt(bot, guild, who):
                continue
            data = await _asset_bytes(emoji)
            result = "ma 9dartch nrja3 emoji (image mchat)."
            if data:
                try:
                    await guild.create_custom_emoji(
                        name=emoji.name, image=data,
                        reason=f"emoji guard: {who} deleted it")
                    result = "rja3t emoji."
                except Exception as e:
                    result = f"ma 9dartch nrja3 emoji ({e})."
            await _redteam_alert(bot, guild, who,
                                 f"msa7 emoji **:{emoji.name}:**", result)
        elif after_map[eid].name != emoji.name and \
                not _own_is_own_event("emoji", guild.id, eid,
                                      after_map[eid].name):
            who, status = await _redteam_executor(guild, "emoji_update", eid)
            if who is not None and _delete_exempt(bot, guild, who):
                continue
            if who is None and status == "forbidden":
                await _redteam_alert(
                    bot, guild, None,
                    f"badal smiyat emoji **:{emoji.name}:**",
                    "khallitha kima hiya: ma 3andich View Audit Log "
                    "bach na3raf chkoun. 3ti GOGO View Audit Log.")
                continue
            _own_mark("emoji", guild.id, eid, emoji.name)
            try:
                await after_map[eid].edit(
                    name=emoji.name,
                    reason=f"emoji guard: {who or '?'} renamed it")
                result = "rja3t smiya."
            except Exception as e:
                result = f"ma 9dartch nrja3 smiya ({e})."
            await _redteam_alert(bot, guild, who,
                                 f"badal smiyat emoji **:{emoji.name}:**", result)


async def stickers_update_guard(bot, guild, before, after):
    if not _enabled(bot, guild.id):
        return
    after_ids = {s.id for s in after}
    for sticker in before:
        if sticker.id in after_ids:
            continue
        who, _s = await _redteam_executor(guild, "sticker_delete", sticker.id)
        if who is None or _delete_exempt(bot, guild, who):
            continue
        result = "ma 9dartch nrja3 sticker."
        data = await _asset_bytes(sticker)
        create = getattr(guild, "create_sticker", None)
        if data and create is not None:
            try:
                import io as _io
                await create(name=sticker.name,
                             description=getattr(sticker, "description", "") or sticker.name,
                             emoji=getattr(sticker, "emoji", "⭐"),
                             file=discord.File(_io.BytesIO(data),
                                               filename=f"{sticker.name}.png"),
                             reason=f"sticker guard: {who} deleted it")
                result = "rja3t sticker."
            except Exception as e:
                result = f"ma 9dartch nrja3 sticker ({e})."
        await _redteam_alert(bot, guild, who,
                             f"msa7 sticker **{sticker.name}**", result)


async def _snapshot_webhooks(guild):
    try:
        hooks = await guild.webhooks()
    except Exception:
        return None
    snap = {}
    for h in hooks:
        snap[h.id] = {"name": h.name, "channel_id": getattr(h, "channel_id", None),
                      "avatar": getattr(getattr(h, "avatar", None), "key", None)}
    _webhook_snap[guild.id] = snap
    return snap


async def webhooks_update_guard(bot, channel):
    guild = channel.guild
    if not _enabled(bot, guild.id):
        return
    old = _webhook_snap.get(guild.id)
    try:
        hooks = await channel.webhooks()
    except Exception:
        return
    if old is None:
        await _snapshot_webhooks(guild)
        return
    for hook in hooks:
        if hook.id not in old and not _own_recent("webhook", guild.id, hook.id):
            who, _s = await _redteam_executor(guild, "webhook_create", hook.id)
            if who is None:
                await _unknown_actor_alert(
                    bot, guild,
                    f"sawb webhook **{hook.name}** f #{channel.name}")
            elif not _delete_exempt(bot, guild, who):
                try:
                    await hook.delete(reason=f"webhook guard: {who} planted it")
                    result = "msaaht webhook."
                except Exception as e:
                    result = f"ma 9dartch nmsah webhook ({e})."
                result += " " + await _redteam_punish(
                    bot, guild, who, f"sawb webhook f #{channel.name}")
                await _redteam_alert(bot, guild, who,
                                     f"sawb webhook **{hook.name}** f #{channel.name}",
                                     result)
    # deleted known webhook in this channel: recreate (new token)
    live_ids = {h.id for h in hooks}
    for wid, info in list(old.items()):
        if info.get("channel_id") == channel.id and wid not in live_ids:
            who, _s = await _redteam_executor(guild, "webhook_delete", wid)
            if who is None or _delete_exempt(bot, guild, who):
                continue
            result = "ma 9dartch nrja3 webhook."
            create = getattr(channel, "create_webhook", None)
            if create is not None:
                try:
                    new = await create(name=info.get("name") or "webhook",
                                       reason=f"webhook guard: {who} deleted it")
                    _own_mark("webhook", guild.id, new.id)
                    result = "rja3t webhook (token jdid, l9dim mat)."
                except Exception as e:
                    result = f"ma 9dartch nrja3 webhook ({e})."
            await _redteam_alert(bot, guild, who,
                                 f"msa7 webhook **{info.get('name')}** f #{channel.name}",
                                 result)
    await _snapshot_webhooks(guild)


async def thread_delete_guard(bot, thread):
    guild = thread.guild
    if not _enabled(bot, guild.id) or _own_recent("thread", guild.id, thread.id):
        return
    who, _s = await _redteam_executor(guild, "thread_delete", thread.id)
    if who is None or _delete_exempt(bot, guild, who):
        return
    result = "messages dyal thread ma kayrj3ouch."
    parent = getattr(thread, "parent", None)
    create = getattr(parent, "create_thread", None)
    if create is not None:
        try:
            new = await create(name=thread.name,
                               reason=f"thread guard: {who} deleted it")
            _own_mark("thread", guild.id, new.id)
            result = "rja3t thread khawi, messages ma kayrj3ouch."
        except Exception as e:
            result = f"ma 9dartch nrja3 thread ({e})."
    await _redteam_alert(bot, guild, who, f"msa7 thread **{thread.name}**", result)


async def thread_update_guard(bot, before, after):
    guild = after.guild
    if not _enabled(bot, guild.id):
        return
    if _own_is_own_event("thread", guild.id, after.id,
                         _thread_fingerprint(after)):
        return                      # GOGO's own revert landing
    changed = []
    if before.name != after.name:
        changed.append("name")
    if not before.archived and after.archived:
        changed.append("archived")
    if not before.locked and after.locked:
        changed.append("locked")
    if not changed:
        return
    who, status = await _redteam_executor(guild, "thread_update", after.id)
    if who is not None and _delete_exempt(bot, guild, who):
        return
    if who is None and status == "forbidden":
        await _redteam_alert(
            bot, guild, None,
            f"badal thread **{before.name}** ({', '.join(changed)})",
            "khallito kima howa: ma 3andich View Audit Log bach "
            "na3raf chkoun. 3ti GOGO View Audit Log.")
        return
    _own_mark("thread", guild.id, after.id, _thread_fingerprint(before))
    kw = {}
    if "name" in changed:
        kw["name"] = before.name
    if "archived" in changed:
        kw["archived"] = False
    if "locked" in changed:
        kw["locked"] = False
    try:
        await after.edit(reason=f"thread guard: {who or '?'} changed it", **kw)
        result = "rja3t thread kima kan."
    except Exception as e:
        result = f"ma 9dartch nrja3 thread ({e})."
    await _redteam_alert(bot, guild, who,
                         f"badal thread **{before.name}** ({', '.join(changed)})",
                         result)


async def bulk_delete_guard(bot, payload):
    guild = bot.get_guild(getattr(payload, "guild_id", 0) or 0)
    if guild is None or not _enabled(bot, guild.id):
        return
    channel_id = getattr(payload, "channel_id", None)
    count = len(getattr(payload, "message_ids", []) or [])
    who, _s = await _redteam_executor(guild, "message_bulk_delete", channel_id)
    if who is None or _delete_exempt(bot, guild, who):
        return
    result = "messages ma kayrj3ouch. " + await _redteam_punish(
        bot, guild, who, f"msa7 {count} messages f da9a wahda")
    await _redteam_alert(bot, guild, who,
                         f"purge **{count} messages** f <#{channel_id}>", result)


async def invite_create_guard(bot, invite):
    guild = getattr(invite, "guild", None)
    if guild is None or not _enabled(bot, guild.id):
        return
    inviter = getattr(invite, "inviter", None)
    if inviter is None or _delete_exempt(bot, guild, inviter):
        return
    # permanent unlimited invite by non-owner = raid door left open
    if not getattr(invite, "max_age", 0) and not getattr(invite, "max_uses", 0):
        try:
            await invite.delete(reason=f"invite guard: permanent invite by {inviter}")
            result = "msaaht invite daim bla limit."
        except Exception as e:
            result = f"ma 9dartch nmsah invite ({e})."
        await _redteam_alert(bot, guild, inviter,
                             f"sawb invite daim **{invite.code}**", result)


async def invite_delete_guard(bot, invite):
    guild = getattr(invite, "guild", None)
    if guild is None or not _enabled(bot, guild.id):
        return
    who, _s = await _redteam_executor(guild, "invite_delete",
                                      getattr(invite, "id", None) or 0)
    if who is None or _delete_exempt(bot, guild, who):
        return
    channel = getattr(invite, "channel", None)
    result = "code l9dim ma kayrja3ch."
    create = getattr(channel, "create_invite", None)
    if create is not None:
        try:
            new = await create(max_age=getattr(invite, "max_age", 0) or 0,
                               max_uses=getattr(invite, "max_uses", 0) or 0,
                               unique=True,
                               reason=f"invite guard: {who} deleted invite")
            result = f"sawbt invite jdid **{new.code}**, l9dim mat."
        except Exception as e:
            result = f"ma 9dartch nsawb invite jdid ({e})."
    await _redteam_alert(bot, guild, who,
                         f"msa7 invite **{getattr(invite, 'code', '?')}**", result)


async def bot_add_guard(bot, member):
    guild = member.guild
    if not member.bot or not _enabled(bot, guild.id):
        return
    if getattr(bot, "user", None) is not None and member.id == bot.user.id:
        return
    who, _s = await _redteam_executor(guild, "bot_add", member.id)
    if who is None:
        await _unknown_actor_alert(bot, guild, f"dkhal bot jdid **{member}**")
        return
    if _delete_exempt(bot, guild, who):
        return
    try:
        await guild.kick(member, reason=f"bot guard: added by {who}, not owner")
        result = "kikit bot jdid, gha mol server ydkhal bots."
    except Exception as e:
        result = f"ma 9dartch nkiki bot jdid ({e})."
    await _redteam_alert(bot, guild, who,
                         f"dkhal bot jdid **{member}**", result)


async def automod_guard(bot, rule, kind):
    guild = getattr(rule, "guild", None)
    if guild is None or not _enabled(bot, guild.id):
        return
    action = {"create": "automod_rule_create", "update": "automod_rule_update",
              "delete": "automod_rule_delete"}[kind]
    who, _s = await _redteam_executor(guild, action, rule.id)
    if who is None or _delete_exempt(bot, guild, who):
        return
    await _redteam_alert(bot, guild, who,
                         f"{kind} automod rule **{getattr(rule, 'name', rule.id)}**",
                         "chouf automod settings b yadek, ma rja3tch rule bohdi.")


async def integration_guard(bot, integration, kind):
    guild = getattr(integration, "guild", None)
    if guild is None or not _enabled(bot, guild.id):
        return
    action = "integration_create" if kind == "create" else "integration_update"
    who, _s = await _redteam_executor(guild, action, integration.id)
    if who is None or _delete_exempt(bot, guild, who):
        return
    await _redteam_alert(bot, guild, who,
                         f"{kind} integration **{getattr(integration, 'name', integration.id)}**",
                         "chouf integrations b yadek.")


async def scheduled_event_guard(bot, event, kind):
    guild = getattr(event, "guild", None)
    if guild is None or not _enabled(bot, guild.id):
        return
    action = {"create": "scheduled_event_create",
              "update": "scheduled_event_update",
              "delete": "scheduled_event_delete"}[kind]
    who, _s = await _redteam_executor(guild, action, event.id)
    if who is None or _delete_exempt(bot, guild, who):
        return
    await _redteam_alert(bot, guild, who,
                         f"{kind} event **{getattr(event, 'name', event.id)}**",
                         "event ma kayrja3ch bohdo.")




async def _tell_creator(bot, guild, who, what):
    """adam 2026-12-27: li sawb channel/role ytgalo ma3andoch lha9.
    DM lih howa, machi gha log l owner."""
    if who is None or getattr(who, "bot", False):
        return
    try:
        await who.send(
            f"Ma3andekch lha9 tsawb {what} f **{guild.name}**, "
            f"gha mol server w GOGO. Msaahto.")
    except Exception as e:
        bot.log(f"[creation-guard] DM l {who} ma wsaltch: {e}")

async def role_create_guard(bot, role):
    guild = role.guild
    if not _enabled(bot, guild.id) or role.managed or role.is_default():
        return
    who, _s = await _redteam_executor(guild, "role_create", role.id)
    if who is None:
        await _unknown_actor_alert(bot, guild, f"sawb role **{role.name}**")
        return
    if _delete_exempt(bot, guild, who):
        return
    _own_mark("role", guild.id, role.id)
    _mark_own_delete("role", guild.id, role.id)
    try:
        await role.delete(reason=f"role guard: dangerous role by {who}")
        result = "msaahto. Ma3andekch lha9 tsawb role, gha mol server w GOGO."
    except Exception as e:
        result = f"ma 9dartch nmsah role ({e})."
    await _tell_creator(bot, guild, who, f"role **{role.name}**")
    await _redteam_alert(bot, guild, who,
                         f"sawb role **{role.name}**", result)


async def soundboard_guard(bot, sound, kind):
    guild = getattr(sound, "guild", None)
    if guild is None or not _enabled(bot, guild.id):
        return
    who, _s = await _redteam_executor(
        guild, f"soundboard_sound_{kind}", sound.id)
    if who is None or _delete_exempt(bot, guild, who):
        return
    await _redteam_alert(bot, guild, who,
                         f"{kind} soundboard **{getattr(sound, 'name', sound.id)}**",
                         "sound ma kayrja3ch bohdo.")


_soundboard_hits = {}
_soundboard_punishing = set()
_soundboard_locks = {}


async def soundboard_spam_guard(bot, effect):
    member = getattr(effect, "member", None)
    guild = getattr(effect, "guild", None)
    if member is None or guild is None or member.bot:
        return
    if getattr(effect, "sound", None) is None:
        return
    if not _enabled(bot, guild.id):
        return
    if _delete_exempt(bot, guild, member):
        return
    if member.id in _soundboard_punishing:
        return  # deja kayt3a9ab: ma tbdach 3i9ab tani fou9 l-awwal
    now = time.time()
    hits = [t for t in _soundboard_hits.get(member.id, []) if now - t < 60]
    hits.append(now)
    _soundboard_hits[member.id] = hits
    if len(hits) > 3:
        _soundboard_hits[member.id] = []
        _soundboard_punishing.add(member.id)
        asyncio.create_task(_soundboard_punish(bot, guild, member))


async def _soundboard_punish(bot, guild, member):
    # Wahd 3i9ab f lwa9t f guild: jouj ghadi yt9atlo 3la voice_client wahd.
    lock = _soundboard_locks.setdefault(guild.id, asyncio.Lock())
    try:
        async with lock:
            await _soundboard_punish_locked(bot, guild, member)
    finally:
        _soundboard_punishing.discard(member.id)


async def _soundboard_punish_locked(bot, guild, member):
    if member.voice is None or member.voice.channel is None:
        bot.log(f"[soundboard] {member} khraj mn voice, 3i9ab twa9af")
        return
    origin = member.voice.channel
    try:
        import voiceprank as _vp
        _vp._busy.add(guild.id)  # /stay watchdog must not drag GOGO home mid-punish
    except Exception:
        _vp = None
    afk = getattr(guild, "afk_channel", None)
    me = getattr(guild, "me", None)

    def usable(c):
        if afk is not None and c.id == afk.id:
            return False
        if [m for m in c.members if not m.bot]:
            return False
        if me is not None:
            perms = c.permissions_for(me)
            if not (perms.connect and perms.speak
                    and getattr(perms, "use_soundboard", True)):
                return False
        return c.permissions_for(member).connect

    cells = sorted((c for c in guild.voice_channels if usable(c)),
                   key=lambda c: c.position)
    if not cells:
        bot.log(f"[soundboard] {member} dar ktar mn 3, walakin ma kayn "
                f"hta voice khawi GOGO y9dar ydkhol lih w ytla9 fih")
        if _vp is not None:
            _vp._busy.discard(guild.id)
        return
    cell = cells[0]
    sounds = [x for x in (getattr(guild, "soundboard_sounds", []) or [])
              if getattr(x, "available", True) is not False]
    if not sounds:
        try:
            sounds = [x for x in await guild.fetch_soundboard_sounds()
                      if getattr(x, "available", True) is not False]
        except Exception as e:
            bot.log(f"[soundboard] ma 9dartch njib sounds: {e}")
            sounds = []
    if not sounds:
        bot.log("[soundboard] server ma fih ta sound, 3i9ab ma bda")
        if _vp is not None:
            _vp._busy.discard(guild.id)
        return
    try:
        await member.move_to(cell, reason="GOGO: soundboard punishment")
    except Exception as e:
        bot.log(f"[soundboard] ma 9dartch njar {member} l {cell.name}: {e}")
        if _vp is not None:
            _vp._busy.discard(guild.id)
        return
    vc = guild.voice_client
    home = vc.channel if vc is not None else None
    played = 0
    try:
        if vc is None:
            vc = await cell.connect(timeout=15)
        elif vc.channel.id != cell.id:
            await vc.move_to(cell)
        try:
            await guild.change_voice_state(channel=cell, self_mute=False,
                                           self_deaf=False)
        except Exception:
            pass
        await asyncio.sleep(1)
        bot.log(f"[soundboard] 3i9ab {member} f {cell.name}: "
                f"{len(sounds)} sounds")
        returns = 0
        for snd in sounds:
            while True:
                if member.voice is None or member.voice.channel is None:
                    bot.log(f"[soundboard] {member} disconnecta kamel, "
                            f"GOGO ma y9darch yrja3o b force")
                    return
                if member.voice.channel.id == cell.id:
                    break
                if returns >= 3:
                    bot.log(f"[soundboard] {member} mcha 3 marrat, "
                            f"GOGO khallih")
                    return
                returns += 1
                try:
                    await member.move_to(
                        cell, reason="GOGO: soundboard punishment return")
                except Exception as e:
                    bot.log(f"[soundboard] return {returns} l {member} "
                            f"fchal: {e}")
                    return
                await asyncio.sleep(1)
            try:
                await cell.send_sound(snd)
                played += 1
            except Exception as e:
                bot.log(f"[soundboard] sound "
                        f"{getattr(snd, 'name', snd)} fchal: {e}")
                if played == 0:
                    break  # nafs lmochkil ghadi ytih 3la kolchi
            await asyncio.sleep(4)
    except Exception as e:
        bot.log(f"[soundboard] 3i9ab {member} fchal: {e}")
        if played == 0 and member.voice is not None \
                and member.voice.channel is not None \
                and member.voice.channel.id == cell.id:
            try:
                await member.move_to(origin,
                                     reason="GOGO: soundboard punish failed")
            except Exception:
                pass
    finally:
        if _vp is not None:
            _vp._busy.discard(guild.id)
        vc = guild.voice_client
        # Gha ila baqi f cell: ila adam harrak GOGO l blasa akhra
        # wast l3i9ab, ma nrja3ouch b force.
        if vc is not None and vc.channel is not None \
                and vc.channel.id == cell.id:
            try:
                if home is None:
                    await vc.disconnect(force=True)
                elif home.id != cell.id:
                    await vc.move_to(home)
            except Exception as e:
                bot.log(f"[soundboard] rjou3 GOGO mn {cell.name} fchal: {e}")
    bot.log(f"[soundboard] 3i9ab {member} sala: {played}/{len(sounds)} sounds")


async def member_update_redteam(bot, before, after):
    """Mass timeout / nickname impersonation by one executor."""
    guild = after.guild
    if not _enabled(bot, guild.id) or before.id == guild.owner_id:
        return
    kind = None
    if getattr(before, "timed_out_until", None) != getattr(after, "timed_out_until", None):
        kind = "timeout"
    elif getattr(before, "nick", None) != getattr(after, "nick", None):
        kind = "nick"
    if kind is None:
        return
    who, _s = await _redteam_executor(guild, "member_update", after.id,
                                      window=120)
    if who is None or who.id == after.id or _delete_exempt(bot, guild, who):
        return
    now = time.monotonic()
    key = (guild.id, who.id, kind)
    hits = [h for h in _redteam_hits.get(key, []) if now - h < 3600]
    hits.append(now)
    _redteam_hits[key] = hits
    target_staff = bool(_perm_names(getattr(after, "guild_permissions", None)
                                    or discord.Permissions()))
    if kind == "nick" and (target_staff or len(hits) >= 3):
        try:
            await after.edit(nick=before.nick,
                             reason=f"nick guard: {who} renamed")
            result = "rja3t nickname."
        except Exception as e:
            result = f"ma 9dartch nrja3 nickname ({e})."
        await _redteam_alert(bot, guild, who,
                             f"badal nickname dyal {after.mention} ({len(hits)}/sa3a)",
                             result)
    elif kind == "timeout" and len(hits) >= 3:
        await _redteam_alert(bot, guild, who,
                             f"timeout/un-timeout {len(hits)} marrat f sa3a",
                             "chouf wach kaysta3mal timeout b sah.")
        await staff_watch(bot, guild, who, "timeout")


async def member_unban_guard(bot, guild, user):
    if not _enabled(bot, guild.id):
        return
    who, _s = await _redteam_executor(guild, "unban", user.id, window=300)
    if who is None or _delete_exempt(bot, guild, who):
        return
    await _redteam_alert(bot, guild, who, f"hayad ban 3la **{user}**",
                         "ila ma bghitich yrja3, banih b yadek.")
    await staff_watch(bot, guild, who, "unban")


# --- Tajribat l-Hakika / Bouton r-Rjou3 (adam 2026-12-30) -------------------
async def guard_selftest(bot, guild):
    """Replay-style check WITHOUT touching the server: would the guards
    actually be able to act right now? Returns Darija lines. This checks
    readiness only - it does NOT fire a guard, so a green line is not
    proof a guard triggers (adam's alt test is)."""
    lines = []
    lines.append(("✅" if _enabled(bot, guild.id) else "❌") +
                 " Anti-nuke " + ("khdam" if _enabled(bot, guild.id) else "tfi, guards ma ghadi ykhdmoch"))
    missing = _missing_perms(guild)
    me = guild.me
    if me is not None and not me.guild_permissions.administrator:
        p = me.guild_permissions
        missing += [n for n, ok in (("Ban Members", p.ban_members),
                                    ("Manage Webhooks", p.manage_webhooks),
                                    ("Manage Threads", getattr(p, "manage_threads", False)),
                                    ("Manage Expressions", getattr(p, "manage_expressions", False)))
                    if not ok]
    lines.append(("✅ Permissions kamlin" if not missing else
                  "❌ Permissions na9sin: " + ", ".join(missing)))
    above = []
    if me is not None:
        above = [r.name for r in guild.roles if not r.is_default()
                 and r > me.top_role and r not in me.roles
                 and _perm_names(r.permissions)]
    lines.append(("✅ Role dyal GOGO fou9 roles lkhatira" if not above else
                  "❌ Roles khatira fou9 GOGO (ma y9darch ystripihom wla yrja3hom): "
                  + ", ".join(above[:8])))
    try:
        async for _e in guild.audit_logs(limit=1):
            break
        lines.append("✅ View Audit Log khdam, GOGO y9dar ya3raf chkoun dar l action")
    except discord.Forbidden:
        lines.append("❌ Ma kaynch View Audit Log, guards ma ghadi ya3rfo chkoun")
    except Exception as e:
        lines.append(f"⚠️ Audit log ma t2akadtch mno: {e}")
    nch = len(_chan_snap.get(guild.id) or {})
    nro = len(_role_snap.get(guild.id) or {})
    lines.append((f"✅ Snapshot channels/roles wajad ({nch} channel, {nro} role)"
                  if nch and nro else
                  f"⚠️ Snapshot na9s ({nch} channel, {nro} role), delete guard y9dar ma yrja3ch kolchi"))
    # incidents + plan snapshots live in DATA_DIR: if it is read-only both
    # features fail silently, so probe writability for real.
    try:
        os.makedirs(_data_dir(), exist_ok=True)
        probe = os.path.join(_data_dir(), ".guardtest_probe")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        lines.append("✅ DATA_DIR kaytkteb: incidents w snapshot dyal plan ghadi ytsajlo")
    except Exception as e:
        lines.append(f"❌ DATA_DIR ma kaytktebch ({e}): /incidents w raj3 plan "
                     "ma ghadi ykhdmoch hta ytsalla7")
    try:
        backups = list_backups(guild.id)
    except Exception:
        backups = []
    lines.append(("✅ Backup kayn: " + backups[0] if backups
                  else "⚠️ Ma kayn ta backup, dir /backup"))
    _p, _d = latest_plan_snapshot(guild.id)
    lines.append("↩️ Snapshot dyal akher plan kayn, raj3 plan wajad" if _d
                 else "↩️ Ma kayn ta snapshot dyal plan daba (kaytkhad 9bal ay plan t2akkad)")
    lines.append(f"📦 Dossiers incidents: {len(list_incidents(guild.id, 500))}")
    return lines


def _plan_snap_dir():
    d = os.path.join(_data_dir(), "plan_snapshots")
    os.makedirs(d, exist_ok=True)
    return d


def save_plan_snapshot(guild, label=""):
    """Bouton r-Rjou3: snapshot channels/roles/members BEFORE an owner
    plan runs, kept 24h (newest 20 per guild). Returns (path, data)."""
    data = snapshot(guild)
    data["plan_label"] = str(label)[:300]
    data["plan_ts"] = time.time()
    d = _plan_snap_dir()
    path = os.path.join(d, f"{guild.id}-{int(data['plan_ts'] * 1000)}.json")
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)
    mine = sorted((f for f in os.listdir(d) if f.startswith(f"{guild.id}-")),
                  reverse=True)
    for name in mine[20:]:
        try:
            os.remove(os.path.join(d, name))
        except OSError:
            pass
    for name in os.listdir(d):
        p = os.path.join(d, name)
        try:
            if time.time() - os.path.getmtime(p) > 86400:
                os.remove(p)
        except OSError:
            pass
    return path, data


def latest_plan_snapshot(gid):
    try:
        files = sorted((f for f in os.listdir(_plan_snap_dir())
                        if f.startswith(f"{gid}-") and f.endswith(".json")),
                       reverse=True)
    except Exception:
        return None, None
    for name in files:
        path = os.path.join(_plan_snap_dir(), name)
        try:
            if time.time() - os.path.getmtime(path) > 86400:
                continue
            with open(path, encoding="utf-8") as f:
                return path, json.load(f)
        except Exception:
            continue          # corrupt newest must not hide an older good one
    return None, None


async def restore_plan_snapshot(guild, data):
    """Put existing roles/channels/member-roles back as in the snapshot
    and recreate deleted ones (restore()). Best effort, errors listed -
    including what it CANNOT put back (roles above GOGO, channels/roles
    the plan created, departed members). Messages, bans/kicks, DMs,
    purges and mass DMs from the plan cannot come back."""
    stats = await restore(guild, data)
    errors = list(stats.get("errors") or [])
    chan_map = stats.get("_chan_map") or {}
    top = guild.me.top_role.position - 1 if guild.me else 0
    by_name = {r.name: r for r in guild.roles}
    role_map = {guild.id: guild.default_role}
    # @everyone permissions are in the snapshot too
    ev = data.get("everyone_permissions")
    if ev is not None and guild.default_role.permissions.value != ev:
        try:
            await guild.default_role.edit(
                permissions=discord.Permissions(ev), reason="GOGO: raj3 plan")
        except Exception as e:
            errors.append(f"@everyone permissions: {e}")
    for rd in data.get("roles", []):
        r = guild.get_role(rd["id"]) or by_name.get(rd["name"])
        if r is None:
            continue
        role_map[rd["id"]] = r
        if r.managed:
            continue
        if r.position > top:
            errors.append(f"role {rd['name']} fou9 GOGO, ma rja3tch "
                          "permissions dyalo b yadi")
            continue
        try:
            await r.edit(name=rd["name"], colour=discord.Colour(rd["color"]),
                         hoist=rd["hoist"], mentionable=rd["mentionable"],
                         permissions=discord.Permissions(rd["permissions"]),
                         reason="GOGO: raj3 plan")
        except Exception as e:
            errors.append(f"role {rd['name']}: {e}")
    for cd in data.get("channels", []):
        ch = guild.get_channel(cd["id"]) or chan_map.get(cd["id"])
        if ch is None:
            errors.append(f"channel {cd['name']}: ma l9itouch w ma trja3ch")
            continue
        try:
            kw = {"name": cd["name"],
                  "overwrites": _overwrites(guild, cd.get("overwrites", []),
                                            role_map, by_name)}
            if hasattr(ch, "topic"):
                kw["topic"] = cd.get("topic")
            if hasattr(ch, "slowmode_delay"):
                kw["slowmode_delay"] = cd.get("slowmode", 0)
            if hasattr(ch, "nsfw"):
                kw["nsfw"] = bool(cd.get("nsfw", False))
            if hasattr(ch, "bitrate") and cd.get("bitrate"):
                kw["bitrate"] = min(cd["bitrate"], guild.bitrate_limit)
            if hasattr(ch, "user_limit"):
                kw["user_limit"] = cd.get("user_limit", 0) or 0
            if cd["type"] != "category":
                parent = None
                if cd.get("category"):
                    parent = (guild.get_channel(cd["category"])
                              or chan_map.get(cd["category"]))
                    if parent is None:
                        errors.append(f"channel {cd['name']}: category dyalo "
                                      "ma trj3atch, khallito bla category")
                kw["category"] = parent
            await ch.edit(reason="GOGO: raj3 plan", **kw)
        except Exception as e:
            errors.append(f"channel {cd['name']}: {e}")
    departed = 0
    for uid, ids in (data.get("members") or {}).items():
        m = guild.get_member(int(uid))
        if m is None:
            departed += 1
            continue
        want = {role_map[i] for i in ids if i in role_map
                and not role_map[i].managed and role_map[i].position <= top}
        have = {r for r in m.roles if not r.is_default() and not r.managed
                and r.position <= top}
        above = [r.name for r in m.roles if not r.is_default()
                 and not r.managed and r.position > top
                 and r.id not in set(ids)]
        if above:
            errors.append(f"member {m.display_name}: roles fou9 GOGO "
                          f"({', '.join(above[:3])}) ma hayadthomch")
        try:
            if want - have:
                await m.add_roles(*(want - have), reason="GOGO: raj3 plan")
            if have - want:
                await m.remove_roles(*(have - want), reason="GOGO: raj3 plan")
        except Exception as e:
            errors.append(f"member {uid}: {e}")
    if departed:
        errors.append(f"{departed} member(s) ma ba9awch f server, roles "
                      "dyalhom ma trj3ouch")
    snap_ch = {c["id"] for c in data.get("channels", [])}
    snap_ro = {r["id"] for r in data.get("roles", [])}
    new_ch = [c.name for c in guild.channels if c.id not in snap_ch
              and c.id not in {x.id for x in chan_map.values()}]
    new_ro = [r.name for r in guild.roles if not r.is_default()
              and not r.managed and r.id not in snap_ro
              and r.id not in {x.id for x in role_map.values()}]
    if new_ch:
        errors.append("channels tsawbo ba3d snapshot, ma msaa7thomch: "
                      + ", ".join(new_ch[:5]))
    if new_ro:
        errors.append("roles tsawbo ba3d snapshot, ma msaa7thomch: "
                      + ", ".join(new_ro[:5]))
    return {"roles": stats.get("roles", 0), "channels": stats.get("channels", 0),
            "errors": errors[:12]}


def register(bot):
    """Adds the commands, the anti-nuke listeners and the daily backup (call once, before bot.run)."""

    def _cmd(name, **kw):
        """Like bot.tree.command, but if the bot already has a command with this name it is left alone
        (our version is skipped and a line is written in the log)."""
        if bot.tree.get_command(name) is not None:
            bot.log(f"[protection] /{name} already exists in the bot: the one from protection.py was skipped")
            return lambda fn: fn
        return bot.tree.command(name=name, **kw)

    async def _backup_autocomplete(inter: discord.Interaction, current: str):
        out = []
        for f in list_backups(inter.guild_id):
            try:
                label = datetime.strptime(f[:-5], "%Y%m%d-%H%M%S").strftime("%Y-%m-%d %H:%M UTC")
            except ValueError:
                label = f
            if current.lower() in label.lower():
                out.append(app_commands.Choice(name=label, value=f))
        return out[:25]

    @_cmd("backup", description="Owner only: save roles, channels and permissions of this server")
    @app_commands.guild_only()
    async def backup_cmd(inter: discord.Interaction):
        if not await _owner_only(inter):
            return
        await inter.response.defer(ephemeral=True)
        await _chunk(inter.guild)
        name, data = await asyncio.to_thread(save_backup, inter.guild)
        cfg = bot.config.setdefault(str(inter.guild_id), {})
        cfg["backup"] = {"auto": True}
        bot.persist()
        await inter.followup.send(f"✅ Backup saved: **{len(data['roles'])}** roles, **{len(data['channels'])}** "
                                  f"channels, **{len(data['members'])}** members with roles.\n"
                                  "A new one is saved automatically every day. Use /restore if something gets deleted.",
                                  ephemeral=True)

    @_cmd("restore", description="Owner only: bring back deleted roles and channels from a backup")
    @app_commands.describe(backup="Which backup (empty = the newest)")
    @app_commands.autocomplete(backup=_backup_autocomplete)
    @app_commands.guild_only()
    async def restore_cmd(inter: discord.Interaction, backup: Optional[str] = None):
        if not await _owner_only(inter):
            return
        await inter.response.defer(ephemeral=True)
        name, data = await asyncio.to_thread(load_backup, inter.guild_id, backup)
        if data is None:
            await inter.followup.send("There is no backup yet. Use /backup first.", ephemeral=True)
            return
        await _chunk(inter.guild)
        st = await restore(inter.guild, data)
        msg = (f"✅ Restore finished (backup of {data.get('created', name)}): **{st['roles']}** roles and "
               f"**{st['channels']}** channels were recreated, roles given back to **{st['members']}** members.\n"
               "What still existed was not touched.")
        if st["errors"]:
            msg += "\n⚠️ Problems:\n" + "\n".join(st["errors"][:8]) + "\n(Give the bot Administrator and put its role on top.)"
        await inter.followup.send(msg, ephemeral=True)

    @_cmd("antinuke", description="Owner only: turn the anti-nuke protection on or off")
    @app_commands.describe(mode="on / off / status")
    @app_commands.choices(mode=[app_commands.Choice(name="status", value="status"),
                                app_commands.Choice(name="on", value="on"),
                                app_commands.Choice(name="off", value="off")])
    @app_commands.guild_only()
    async def antinuke_cmd(inter: discord.Interaction, mode: str = "status"):
        if not await _owner_only(inter):
            return
        if mode in ("on", "off"):
            cfg = bot.config.setdefault(str(inter.guild_id), {})
            cfg["antinuke"] = {"enabled": mode == "on"}
            bot.persist()
        state = "ON 🟢" if _enabled(bot, inter.guild_id) else "OFF 🔴"
        await inter.response.send_message(
            f"Anti-nuke is **{state}**. Limit: {_int('ANTINUKE_LIMIT', 3)} actions in "
            f"{_int('ANTINUKE_SECONDS', 15)} s, punishment: {_env('ANTINUKE_PUNISH', 'strip')}. "
            "The owner is never punished.", ephemeral=True)

    @_cmd("guardtest", description="Owner only: Tajribat l-Hakika, test guards bla ma n9iso server")
    @app_commands.guild_only()
    async def guardtest_cmd(inter: discord.Interaction):
        if not await _owner_only(inter):
            return
        await inter.response.defer(ephemeral=True)
        lines = await guard_selftest(bot, inter.guild)
        await inter.followup.send("🛡️ **Tajribat l-Hakika**\n" + "\n".join(lines),
                                  ephemeral=True,
                                  allowed_mentions=discord.AllowedMentions.none())

    @_cmd("incidents", description="Owner only: Sando9 l-Adilla, akher incidents")
    @app_commands.guild_only()
    async def incidents_cmd(inter: discord.Interaction):
        if not await _owner_only(inter):
            return
        rows = list_incidents(inter.guild_id, 10)
        if not rows:
            await inter.response.send_message("📦 Ma kayn ta incident daba.",
                                              ephemeral=True)
            return
        out = []
        for r in rows:
            when = datetime.fromtimestamp(r.get("ts", 0)).strftime("%d/%m %H:%M")
            out.append(f"• {when} **{r.get('title', '')}** {r.get('desc', '')}")
        await inter.response.send_message(
            ("📦 **Sando9 l-Adilla**\n" + "\n".join(out))[:1900], ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())

    @_cmd("serverlock", description="Owner only: nobody can write in the text channels")
    @app_commands.describe(reason="Why (optional)")
    @app_commands.guild_only()
    async def lockdown_cmd(inter: discord.Interaction, reason: Optional[str] = "lockdown"):
        if not await _owner_only(inter):
            return
        if os.path.exists(_lock_path(inter.guild_id)) or inter.guild_id in _LOCKING:
            await inter.response.send_message("The server is already locked. Use /serverunlock.", ephemeral=True)
            return
        _LOCKING.add(inter.guild_id)          # set BEFORE any await: a second run can never start
        try:
            await inter.response.defer(ephemeral=True)
            done, failed = await do_lockdown(inter.guild, reason or "lockdown")
        finally:
            _LOCKING.discard(inter.guild_id)
        await inter.followup.send(f"🔒 Lockdown ON: **{done}** channels locked"
                                  + (f", {failed} failed (check my permissions)" if failed else "")
                                  + ". Use /serverunlock to open them again.", ephemeral=True)

    @_cmd("serverunlock", description="Owner only: end the lockdown")
    @app_commands.guild_only()
    async def unlock_cmd(inter: discord.Interaction):
        if not await _owner_only(inter):
            return
        if not os.path.exists(_lock_path(inter.guild_id)):
            await inter.response.send_message("The server is not locked.", ephemeral=True)
            return
        await inter.response.defer(ephemeral=True)
        done, failed = await do_unlock(inter.guild)
        await inter.followup.send(f"🔓 Lockdown OFF: **{done}** channels back to normal"
                                  + (f", {failed} failed" if failed else "") + ".", ephemeral=True)

    # --- anti-nuke listeners --------------------------------------------------------
    async def ch_delete(ch):
        await channel_delete_guard(bot, ch)

    async def ch_update(before, after):
        await channel_update_guard(bot, before, after)
        _snap_channel(after)

    async def ch_create(ch):
        await _record(bot, ch.guild, "channel_create", ch.id)
        if _enabled(bot, ch.guild.id):
            who, _s = await _redteam_executor(ch.guild, "channel_create", ch.id)
            if who is None:
                await _unknown_actor_alert(
                    bot, ch.guild, f"sawb channel **{ch.name}**")
            elif not _delete_exempt(bot, ch.guild, who):
                _own_mark("channel", ch.guild.id, ch.id)
                _mark_own_delete("channel", ch.guild.id, ch.id)
                try:
                    await ch.delete(reason=f"channel guard: created by {who}")
                    result = "msaahto. Ma3andekch lha9 tsawb channel, gha mol server w GOGO."
                except Exception as e:
                    result = f"ma 9dartch nmsah channel ({e})."
                await _tell_creator(bot, ch.guild, who,
                                    f"channel **{ch.name}**")
                await _redteam_alert(bot, ch.guild, who,
                                     f"sawb channel **{ch.name}**", result)
                return
        _snap_channel(ch)

    async def role_delete(role):
        await role_delete_guard(bot, role)

    async def role_update(before, after):
        await role_update_guard(bot, before, after)
        _snap_role(after)

    async def role_create(role):
        _snap_role(role)
        await _record(bot, role.guild, "role_create", role.id)
        await role_create_guard(bot, role)

    async def member_join(member):
        for r in member.roles:
            _snap_role(r)
        await bot_add_guard(bot, member)

    def _bankick_allowed(guild, who):
        if who is None:
            return None            # unknown executor: caller decides
        if _delete_exempt(bot, guild, who):
            return True
        m = guild.get_member(who.id)
        if m is None:
            return False
        # Exact name only, decorations stripped: "Founder Fan" or
        # "Admin Helper" containing the word must NOT be allowed.
        for r in m.roles:
            plain = re.sub(r"[^\w ]", "", re.sub(r"\[.*?\]", "", r.name))
            if plain.strip().lower() in ("owner", "founder", "admin"):
                return True
        return False

    async def member_ban(guild, user):
        # Rejoined = fresh start (adam): a banned member must not say
        # 'smahli ababa gogo' after unban and get pre-ban roles back.
        try:
            import rolesys
            rolesys.clear_apology_record(bot, guild, user.id)
        except Exception as e:
            bot.log(f"[roleguard] apology record clear failed for {user}: {e}")
        await _record(bot, guild, "ban", user.id)
        who, status = await _redteam_executor(guild, "ban", user.id, window=300)
        allowed = _bankick_allowed(guild, who)
        if allowed is False:
            try:
                await guild.unban(user, reason="GOGO: ban not allowed")
            except Exception:
                pass
            await _perm_punish(bot, guild, who, "ban w kick")
            await _redteam_alert(bot, guild, who,
                                 f"bana **{user}** bla idn",
                                 "hayadt lban, w strip l li banah.")
        elif allowed is None and status == "missing":
            # Audit readable, entry never landed after both lookups:
            # adam's rule is a ban passes this security first, so an
            # unverifiable ban does not stand. (forbidden = no View
            # Audit Log: cannot tell adam/GOGO from an attacker, so
            # leave it and alert instead of undoing adam's own ban.)
            try:
                await guild.unban(user, reason="GOGO: ban unverified")
            except Exception:
                pass
            await _alert_owner(bot, guild,
                               f"🛡️ Ban dyal **{user}** ma t2akadtch chkoun "
                               "darah (audit log ma gal walou), hayadt "
                               "lban. Ila knti nta, 3awd banih.",
                               "bankick-unknown")
        elif allowed is None:
            await _alert_owner(bot, guild,
                               f"🛡️ Ban dyal **{user}** ma 3raftch chkoun "
                               "darah: ma 3andich View Audit Log. "
                               "Khallito kima howa.",
                               "bankick-unknown")
        await staff_watch(bot, guild, who, "ban")

    async def member_remove(member):
        for r in member.roles:
            _snap_role(r)
        await _record(bot, member.guild, "kick", member.id)           # only counts if the audit log says "kick"
        who, _s = await _redteam_executor(member.guild, "kick", member.id, window=300)
        if who is None:
            who, _s = await _redteam_executor(
                member.guild, "member_prune", member.id, window=300)
            if who is not None:
                await staff_watch(bot, member.guild, who, "prune")
                return
        if who is not None and _bankick_allowed(member.guild, who) is False:
            # A kick cannot be undone by a bot: strip + alert only,
            # the member has to rejoin with an invite.
            await _perm_punish(bot, member.guild, who, "ban w kick")
            await _redteam_alert(bot, member.guild, who,
                                 f"kicka **{member}** bla idn",
                                 "kick ma kaytrja3ch b bot, strip l li "
                                 "kickah; member khaso invite bach yrja3.")
        await staff_watch(bot, member.guild, who, "kick")

    async def role_guard(before, after):
        for r in list(before.roles) + list(after.roles):
            _snap_role(r)          # keep role->members snapshot fresh
        guild = after.guild
        cfg = bot.config.get(str(guild.id))
        prot = set((cfg or {}).get("protected_roles") or []) if isinstance(cfg, dict) else set()
        added = [r for r in after.roles if r not in before.roles
                 and not r.is_default() and not r.managed]
        dangerous_added = [r for r in added
                           if _perm_names(r.permissions)
                           or _looks_owner_founder_role(r)]
        if dangerous_added and _enabled(bot, guild.id):
            who = await _role_executor(guild, after,
                                       {r.id for r in dangerous_added})
            if who is not None and who.id != after.id:
                # adam configured role permissions himself: Discord decides
                # who may grant; only Owner/Founder roles stay blocked
                dangerous_added = [r for r in dangerous_added
                                   if _looks_owner_founder_role(r)]
            if dangerous_added and who is None:
                # Unknown giver: removing blind could undo adam's own
                # grant, keeping silent lets an attacker keep Owner.
                # Alert (Owner/Founder-named only, so ordinary staff
                # grants of perm roles do not spam adam on audit lag).
                scary = [r for r in dangerous_added
                         if _looks_owner_founder_role(r)]
                if scary:
                    await _unknown_actor_alert(
                        bot, guild,
                        f"3ta **{', '.join(r.name for r in scary)}** "
                        f"l {after.mention}")
                else:
                    bot.log(f"[roleguard] dangerous role(s) "
                            f"{', '.join(r.name for r in dangerous_added)} "
                            f"given to {after}, giver unknown (audit log)")
            elif dangerous_added and not _delete_exempt(bot, guild, who):
                try:
                    await after.remove_roles(
                        *dangerous_added,
                        reason=f"grant guard: {who} gave dangerous role")
                    result = "hayadt role lkhatir."
                except Exception as e:
                    result = f"ma 9dartch nhayad role lkhatir ({e})."
                if who.id == after.id:
                    result += " " + await _redteam_punish(
                        bot, guild, who,
                        f"3ta raso role {dangerous_added[0].name}")
                await _redteam_alert(
                    bot, guild, who,
                    f"3ta **{', '.join(r.name for r in dangerous_added)}** "
                    f"l {after.mention}", result)
        if not prot:
            return
        removed = [r for r in before.roles if r.id in prot and r not in after.roles]
        if not removed:
            return
        who = await _role_executor(guild, after, {r.id for r in removed})
        if who is None or role_remover_allowed(bot, guild, who):
            return                                                    # unknown executor: do not guess
        try:
            await after.add_roles(*removed, reason=f"protected role: {who} is not allowed to remove it")
            result = "I put it back."
        except discord.HTTPException as e:
            result = f"I could not put it back ({e}); move my role above it."
        bot.log(f"[roleguard] {who} tried to remove {', '.join(r.name for r in removed)} from {after}: {result}")
        try:
            await bot.event_log(guild, "mod", "🔒 Protected role",
                                f"{who.mention} tried to remove **{', '.join(r.name for r in removed)}** from "
                                f"{after.mention}. {result}", 0xE74C3C)
        except Exception:
            pass

    for name, fn in (("on_member_update", role_guard), ("on_guild_channel_delete", ch_delete), ("on_guild_channel_create", ch_create),
                     ("on_guild_role_delete", role_delete), ("on_guild_role_create", role_create),
                     ("on_member_ban", member_ban), ("on_member_remove", member_remove),
                     ("on_member_join", member_join),
                     ("on_guild_channel_update", ch_update), ("on_guild_role_update", role_update)):
        _hook(bot, name, fn)

    async def _listen(fn):
        async def _run(*args):
            try:
                await fn(*args)
            except Exception as e:
                bot.log(f"[redteam] {fn.__name__} failed: {e!r}")
        return _run

    _extra = (
        ("on_guild_update", lambda b, a: guild_update_guard(bot, b, a)),
        ("on_guild_emojis_update", lambda g, b, a: emojis_update_guard(bot, g, b, a)),
        ("on_guild_stickers_update", lambda g, b, a: stickers_update_guard(bot, g, b, a)),
        ("on_webhooks_update", lambda c: webhooks_update_guard(bot, c)),
        ("on_thread_delete", lambda t: thread_delete_guard(bot, t)),
        ("on_thread_update", lambda b, a: thread_update_guard(bot, b, a)),
        ("on_raw_bulk_message_delete", lambda p: bulk_delete_guard(bot, p)),
        ("on_invite_create", lambda i: invite_create_guard(bot, i)),
        ("on_invite_delete", lambda i: invite_delete_guard(bot, i)),
        ("on_automod_rule_create", lambda r: automod_guard(bot, r, "create")),
        ("on_automod_rule_update", lambda r: automod_guard(bot, r, "update")),
        ("on_automod_rule_delete", lambda r: automod_guard(bot, r, "delete")),
        ("on_integration_create", lambda i: integration_guard(bot, i, "create")),
        ("on_integration_update", lambda i: integration_guard(bot, i, "update")),
        ("on_scheduled_event_create", lambda e: scheduled_event_guard(bot, e, "create")),
        ("on_scheduled_event_update", lambda e: scheduled_event_guard(bot, e, "update")),
        ("on_scheduled_event_delete", lambda e: scheduled_event_guard(bot, e, "delete")),
        ("on_soundboard_sound_create", lambda x: soundboard_guard(bot, x, "create")),
        ("on_soundboard_sound_update", lambda b, a: soundboard_guard(bot, a, "update")),
        ("on_soundboard_sound_delete", lambda x: soundboard_guard(bot, x, "delete")),
        ("on_member_update", lambda b, a: member_update_redteam(bot, b, a)),
        ("on_member_unban", lambda g, u: member_unban_guard(bot, g, u)),
        ("on_voice_channel_effect", lambda e: soundboard_spam_guard(bot, e)),
    )
    add_listener = getattr(bot, "add_listener", None)
    for _name, _fn in _extra:
        if add_listener is not None:
            add_listener(_listen(_fn), _name)
        else:
            _hook(bot, _name, _fn)

    # --- daily automatic backup ---------------------------------------------------
    async def backup_loop():
        await bot.wait_until_ready()
        hours = _int("BACKUP_HOURS", 24)
        if not hours:
            return
        while not bot.is_closed():
            await asyncio.sleep(hours * 3600)
            for gid, cfg in list(bot.config.items()):
                try:
                    if isinstance(cfg, dict) and (cfg.get("backup") or {}).get("auto") and gid.isdigit():
                        guild = bot.get_guild(int(gid))
                        if guild:
                            await _chunk(guild)
                            await asyncio.to_thread(save_backup, guild)
                            bot.log(f"[protection] auto backup saved for {guild.name}")
                except Exception as e:
                    bot.log(f"[protection] backup error: {e}")

    _patch_own_deletes()
    started = {"v": False}
    original_on_ready = bot.on_ready

    async def snap_loop():
        # keep snapshots fresh even if gateway events were missed, and
        # persisted so deletes while offline can be reconciled at startup
        while not bot.is_closed():
            await asyncio.sleep(600)
            for g in list(bot.guilds):
                try:
                    snapshot_all(g, prune=True)
                except Exception as e:
                    bot.log(f"[guard] snapshot refresh failed: {e}")
            await asyncio.to_thread(_write_snap_file)

    async def on_ready():
        await original_on_ready()
        for g in bot.guilds:
            await _chunk(g)       # role.members is a subset until chunked
            snapshot_all(g)
            await _snapshot_webhooks(g)
            _missing = _missing_perms(g)
            _above = []
            if g.me is not None:
                _above = [r.name for r in g.roles
                          if not r.is_default() and r > g.me.top_role
                          and r not in g.me.roles
                          and _perm_names(r.permissions)]
            if _missing or _above:
                await _alert_owner(
                    bot, g,
                    f"🛡️ GOGO ma y9darch y7mi **{g.name}** kamel. "
                    f"Permissions na9sin: {', '.join(_missing) or 'walou'}. "
                    f"Roles fou9 GOGO w 3andhom permissions khatira: "
                    f"{', '.join(_above[:10]) or 'walou'}. "
                    f"Hat role dyal GOGO fou9 kolchi w 3tih View Audit Log.",
                    "selfcheck")
        if not started["v"]:
            started["v"] = True
            asyncio.create_task(backup_loop())
            asyncio.create_task(absent_dm_loop(bot))
            asyncio.create_task(snap_loop())

            async def _reconcile():
                for g in list(bot.guilds):
                    try:
                        await reconcile_offline(bot, g)
                    except Exception as e:
                        bot.log(f"[guard] offline reconcile failed: {e!r}")
                    snapshot_all(g, prune=True)
                await asyncio.to_thread(_write_snap_file)
            asyncio.create_task(_reconcile())

    bot.on_ready = on_ready
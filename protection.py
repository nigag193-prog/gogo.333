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
        if ids:
            members[str(m.id)] = ids
    return {"version": 1, "guild_id": guild.id, "guild_name": guild.name,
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
    cfg = bot.config.get(str(gid))
    return not (isinstance(cfg, dict) and (cfg.get("antinuke") or {}).get("enabled") is False)


def _exempt(bot, guild, user):
    white = {int(x) for x in _env("ANTINUKE_WHITELIST").replace(" ", "").split(",") if x.isdigit()}
    return user.id == guild.owner_id or (bot.user and user.id == bot.user.id) or user.id in white


async def _executor(guild, kind, target_id):
    await asyncio.sleep(1.2)                                           # let Discord write the audit-log entry
    try:
        async for e in guild.audit_logs(limit=8, action=_ACTIONS[kind]):
            if (datetime.now(timezone.utc) - e.created_at).total_seconds() > 20:
                break
            if getattr(e.target, "id", None) == target_id:
                return e.user
    except discord.HTTPException:
        pass
    return None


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
    for delay in (1.2, 3.0):                                           # the audit-log entry can be late
        await asyncio.sleep(delay)
        try:
            async for e in guild.audit_logs(limit=10, action=discord.AuditLogAction.member_role_update):
                if (datetime.now(timezone.utc) - e.created_at).total_seconds() > 30:
                    break
                if getattr(e.target, "id", None) != member.id:
                    continue
                gone = {r.id for r in (getattr(e.before, "roles", None) or [])}
                if not gone or gone & removed_ids:
                    return e.user
        except discord.HTTPException:
            return None
    return None


def _hook(bot, name, fn):
    orig = getattr(bot, name, None)

    async def wrapper(*args):
        try:
            if orig:
                await orig(*args)
        finally:
            async def _run():
                try:
                    await fn(*args)
                except Exception as e:
                    try:
                        bot.log(f"[protection] {name} handler failed: {e!r}")
                    except Exception:
                        pass
            asyncio.create_task(_run())
    setattr(bot, name, wrapper)


# ---------------------------------------------------------------- register

# --- channel guard + anti-raid (adam 2026-12-15, Route Himaya 2+3) ---------
_own_channel_changes = set()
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


async def _channel_executor(guild, action, target_id, window=180):
    # audit entries can land late (same lesson as leaderboard protection):
    # one 1.5s look misses the deleter and the guard silently does nothing.
    # Delete target ids are unique and never reused, so a wide window is
    # safe there; updates pass a small window (stale entry = wrong person).
    # limit=100: a nuke deleting >25 channels pushes early entries out of
    # a limit=25 look and those channels would never come back.
    for delay in (1.5, 3.0, 6.0):
        await asyncio.sleep(delay)
        try:
            async for e in guild.audit_logs(limit=100, action=action):
                if (datetime.now(timezone.utc) - e.created_at).total_seconds() > window:
                    break
                if getattr(e.target, "id", None) == target_id and e.user is not None:
                    return e.user
        except discord.Forbidden:
            return None          # no View Audit Log: retrying cannot help
        except discord.HTTPException:
            continue             # transient: try again on next delay
    return None


def _remap_channel_id(obj, old_id, new_id):
    """Point every saved reference to a deleted channel at its restored
    clone (adhkar, leaderboard, logs...), else those features keep writing
    to the dead id and silently stop. Snowflake ids are unique across
    types, so an exact int match is this channel."""
    changed = 0
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            if isinstance(v, int) and v == old_id:
                obj[k] = new_id
                changed += 1
            else:
                changed += _remap_channel_id(v, old_id, new_id)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if isinstance(v, int) and v == old_id:
                obj[i] = new_id
                changed += 1
            else:
                changed += _remap_channel_id(v, old_id, new_id)
    return changed


# adam 2026-12-26: ANY member (small or big role) who deletes a channel
# or a role: FIRST delete already triggers - all his roles removed, then
# kicked, and the channel/role recreated exactly. Only guild owner account + GOGO exempt, Owner/Founder role NOT.
_chan_snap = {}    # guild_id -> {channel_id: dict}
_role_snap = {}    # guild_id -> {role_id: dict}
_nuke_locks = {}
_nuke_done = {}    # (guild_id, user_id) -> monotonic ts, punish once per burst
_recreate_locks = {}   # guild_id -> Lock, serialises clone/role recreate
_guard_inflight = set()  # (guild_id, kind, target_id) duplicate-event guard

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
            "user_limit": getattr(ch, "user_limit", 0) or 0}
    except Exception:
        pass

def _snap_role(role):
    try:
        if role.is_default() or role.managed:
            return
        _role_snap.setdefault(role.guild.id, {})[role.id] = {
            "id": role.id, "name": role.name, "color": role.color.value,
            "hoist": role.hoist, "mentionable": role.mentionable,
            "permissions": role.permissions.value, "position": role.position,
            "members": [m.id for m in role.members]}
    except Exception:
        pass

def snapshot_all(guild):
    for ch in guild.channels:
        _snap_channel(ch)
    for r in guild.roles:
        _snap_role(r)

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
    cfg = bot.config.setdefault(str(guild.id), {})
    if not isinstance(cfg, dict):
        cfg = {}
        bot.config[str(guild.id)] = cfg
    hist = cfg.get("delete_guard_history")
    if not isinstance(hist, dict):
        hist = {}
        cfg["delete_guard_history"] = hist
    return hist

async def _delete_punish(bot, guild, who, what, event_ts=None):
    """adam 2026-12-26: first delete incident = strip all roles, NO kick.
    Memory persisted in config. Same burst (<120s) counts once.
    Later incident (roles regained) = strip + kick."""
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
        burst = bool(last) and now - last < 120
        if not burst:
            rec["count"] += 1
            rec["incidents"].append({"ts": int(now), "what": what})
            del rec["incidents"][:-20]
        rec["last_ts"] = max(last, now)   # sliding: burst = deletes <120s apart
        hist[str(who.id)] = rec
        try:
            bot.persist()
        except Exception as e:
            bot.log(f"[guard] history persist failed: {e}")
        count = int(rec.get("count", 1))
        member = guild.get_member(who.id)
        removed = 0
        above = False
        if member is not None and guild.me is not None:
            above = bool(member.roles and member.top_role >= guild.me.top_role)
            roles = [r for r in member.roles if not r.is_default()
                     and not r.managed and r < guild.me.top_role]
            if roles:
                try:
                    await member.remove_roles(*roles, reason=f"channel/role guard: deleted {what}")
                    removed = len(roles)
                except discord.HTTPException as e:
                    bot.log(f"[guard] strip {who} failed: {e}")
        if count < 2:
            line = ("ba9i nafs lincident a sahbi, roles thaydo w bla kick, "
                    "ila 3awdti mora hadchi ghadi ttkika 😡" if burst
                    else random.choice(_FIRST_LINES))
            extra = " Role dyalo fou9 dyali, chi roles ma thaydoch." if above else ""
            return f"{line} (thaydo {removed} roles, incident {count}){extra}"
        if member is None:
            return (f"{random.choice(_SECOND_LINES)} Howa deja khraj mn server. "
                    f"(incident {count})")
        try:
            await guild.kick(who, reason=f"channel/role guard: repeat delete {what}")
            return f"{random.choice(_SECOND_LINES)} (thaydo {removed} roles, incident {count})"
        except discord.HTTPException as e:
            return (f"{random.choice(_SECOND_LINES)} Walakin kick ma khdamch ({e}), "
                    f"role dyali khas ykon fou9 dyalo. (thaydo {removed} roles, incident {count})")

# back compat name
_strip_and_kick = _delete_punish

async def role_delete_guard(bot, role):
    """Deleted role comes back exactly + members get it back, deleter
    stripped on first, kicked on repeat. Only guild owner + GOGO exempt."""
    guild = role.guild
    if not _enabled(bot, guild.id) or role.is_default() or role.managed:
        return
    event_ts = time.time()
    key = (guild.id, "role", role.id)
    if key in _guard_inflight:
        return
    _guard_inflight.add(key)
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
        who = await _channel_executor(guild, discord.AuditLogAction.role_delete, role.id)
        if who is None or _delete_exempt(bot, guild, who):
            _role_snap.get(guild.id, {}).pop(role.id, None)
            return
        punish = await _delete_punish(bot, guild, who, f"role {role.name}", event_ts)
        result = ""
        lock = _recreate_locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            try:
                # a non-admin bot cannot grant permissions it does not
                # hold; asking fails the WHOLE recreate, so mask to ours
                perms = int(snap["permissions"])
                if guild.me is not None and not guild.me.guild_permissions.administrator:
                    perms &= guild.me.guild_permissions.value
                new = await guild.create_role(
                    name=snap["name"], colour=discord.Colour(snap["color"]),
                    hoist=snap["hoist"], mentionable=snap["mentionable"],
                    permissions=discord.Permissions(perms),
                    reason=f"role guard: {who} deleted it")
                if guild.me is not None:
                    try:
                        await new.edit(position=max(1, min(
                            snap["position"], guild.me.top_role.position - 1)),
                            reason="role guard: position")
                    except discord.HTTPException:
                        pass
                for cid, cs in list(_chan_snap.get(guild.id, {}).items()):
                    for o in cs.get("overwrites", []):
                        if o["type"] == "role" and o["id"] == role.id:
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
                given = 0
                for uid in snap.get("members", []):
                    m = guild.get_member(uid)
                    if m is not None and m.id != who.id:
                        try:
                            await m.add_roles(new, reason="role guard: give back")
                            given += 1
                        except discord.HTTPException:
                            pass
                cfg = bot.config.get(str(guild.id))
                if isinstance(cfg, dict) and _remap_channel_id(cfg, role.id, new.id):
                    try:
                        bot.persist()
                    except Exception as e:
                        bot.log(f"[roleguard] persist failed: {e}")
                _role_snap.setdefault(guild.id, {})[new.id] = dict(snap, id=new.id)
                _role_snap[guild.id].pop(role.id, None)
                result = f"role rja3 bhal ma kan, t3ta l {given} members"
                if not had_snap:
                    result += " (members ma kanouch msajlin, ma rja3 lihomch)"
            except Exception as e:
                result = f"ma 9dartch n-rja3 role ({e})"
        bot.log(f"[roleguard] {who} deleted role {role.name}: {punish}; {result}")
        try:
            await bot.event_log(guild, "mod", "🛡️ Role guard",
                                f"{who.mention} msa7 role **{role.name}**. {punish}. {result}",
                                0xE74C3C)
        except Exception:
            pass
    finally:
        _guard_inflight.discard(key)


async def _recreate_channel(bot, guild, ch, snap, who):
    """Clone first (exact); if clone fails (category gone, overwrite
    target gone, type limits) rebuild from snapshot what we can."""
    try:
        return await ch.clone(reason=f"channel guard: {who} deleted it")
    except Exception as e:
        bot.log(f"[channelguard] clone #{ch.name} failed ({e}), rebuilding from snapshot")
    if not snap:
        raise
    ows = {}
    for o in snap.get("overwrites", []):
        target = (guild.get_role(o["id"]) if o["type"] == "role"
                  else guild.get_member(o["id"]))
        if target is not None:
            ows[target] = discord.PermissionOverwrite.from_pair(
                discord.Permissions(o["allow"]), discord.Permissions(o["deny"]))
    cat = guild.get_channel(snap["category"]) if snap.get("category") else None
    if not isinstance(cat, discord.CategoryChannel):
        cat = None
    kind = snap.get("type")
    if kind == "category":
        return await guild.create_category(snap["name"], overwrites=ows,
                                           reason="channel guard: rebuild")
    if kind == "voice":
        return await guild.create_voice_channel(
            snap["name"], overwrites=ows, category=cat,
            bitrate=snap.get("bitrate") or 64000,
            user_limit=snap.get("user_limit") or 0,
            reason="channel guard: rebuild")
    return await guild.create_text_channel(
        snap["name"], overwrites=ows, category=cat,
        topic=snap.get("topic"), nsfw=bool(snap.get("nsfw")),
        slowmode_delay=snap.get("slowmode") or 0,
        reason="channel guard: rebuild")


async def channel_delete_guard(bot, ch):
    """Deleted channel comes back unless guild owner account or GOGO did it."""
    guild = ch.guild
    if not _enabled(bot, guild.id):
        return
    event_ts = time.time()
    key = (guild.id, "channel", ch.id)
    if key in _guard_inflight:
        return
    _guard_inflight.add(key)
    try:
        snap = _chan_snap.get(guild.id, {}).get(ch.id)
        who = await _channel_executor(guild, discord.AuditLogAction.channel_delete, ch.id)
        if who is None or _delete_exempt(bot, guild, who):
            _chan_snap.get(guild.id, {}).pop(ch.id, None)
            return
        punish = await _delete_punish(bot, guild, who, f"channel #{ch.name}", event_ts)
        lock = _recreate_locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            try:
                new = await _recreate_channel(bot, guild, ch, snap, who)
                try:
                    await new.edit(position=ch.position, reason="channel guard: position")
                except discord.HTTPException:
                    pass
                if snap and snap.get("type") == "category":
                    for cid, cs in list(_chan_snap.get(guild.id, {}).items()):
                        if cs.get("category") == ch.id:
                            child = guild.get_channel(cid)
                            if child is not None:
                                try:
                                    await child.edit(category=new,
                                                     reason="channel guard: category back")
                                except discord.HTTPException:
                                    pass
                            cs["category"] = new.id
                if snap:
                    _chan_snap.setdefault(guild.id, {})[new.id] = dict(snap, id=new.id)
                else:
                    _snap_channel(new)
                _chan_snap.get(guild.id, {}).pop(ch.id, None)
                cfg = bot.config.get(str(guild.id))
                if isinstance(cfg, dict) and _remap_channel_id(cfg, ch.id, new.id):
                    try:
                        bot.persist()
                    except Exception as e:
                        bot.log(f"[channelguard] persist failed: {e}")
                result = f"rja3to: {new.mention}. {punish}"
            except Exception as e:
                result = f"ma 9dartch n-rja3o ({e}). {punish}"
        bot.log(f"[channelguard] {who} deleted #{ch.name}: {result}")
        try:
            await bot.event_log(guild, "mod", "🛡️ Channel guard",
                                f"{who.mention} msa7 **#{ch.name}**. {result}", 0xE74C3C)
        except Exception:
            pass
    finally:
        _guard_inflight.discard(key)


async def channel_update_guard(bot, before, after):
    """Renamed / re-permissioned channel is put back unless Owner/Founder."""
    guild = after.guild
    if not _enabled(bot, guild.id) or after.id in _own_channel_changes:
        return
    if (before.name == after.name and getattr(before, "topic", None) == getattr(after, "topic", None)
            and before.overwrites == after.overwrites):
        return
    who = await _channel_executor(guild, discord.AuditLogAction.channel_update, after.id, window=30)
    if who is None or _channel_allowed(bot, guild, who):
        return
    _own_channel_changes.add(after.id)
    try:
        await after.edit(name=before.name, topic=getattr(before, "topic", None),
                         overwrites=before.overwrites,
                         reason=f"channel guard: {who} changed it")
        result = "rja3to kima kan."
    except discord.HTTPException as e:
        result = f"ma 9dartch n-rja3o ({e})"
    finally:
        _own_channel_changes.discard(after.id)
    bot.log(f"[channelguard] {who} changed #{before.name}: {result}")
    try:
        await bot.event_log(guild, "mod", "🛡️ Channel guard",
                            f"{who.mention} badal **#{before.name}**. {result}", 0xE74C3C)
    except Exception:
        pass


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
    _no_invite = re.sub(r"(?:https?://)?(?:www\.)?(?:discord\.gg/|discord(?:app)?\.com/invite/)[\w-]+", "", text, flags=re.I)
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
    dangerous roles below GOGO are removed and adam is alerted. Owner and
    Founder are never touched."""
    if user is None or user.bot or _channel_allowed(bot, guild, user):
        return
    now = time.monotonic()
    hits = [h for h in _staff_hits.get((guild.id, user.id), []) if now - h < 600]
    hits.append(now)
    _staff_hits[(guild.id, user.id)] = hits
    if len(hits) < 5:
        return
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
        _snap_channel(after)
        await channel_update_guard(bot, before, after)

    async def ch_create(ch):
        _snap_channel(ch)
        await _record(bot, ch.guild, "channel_create", ch.id)

    async def role_delete(role):
        await role_delete_guard(bot, role)

    async def role_update(before, after):
        _snap_role(after)

    async def role_create(role):
        _snap_role(role)
        await _record(bot, role.guild, "role_create", role.id)

    async def member_join(member):
        for r in member.roles:
            _snap_role(r)

    async def member_ban(guild, user):
        await _record(bot, guild, "ban", user.id)
        who = await _executor(guild, "ban", user.id)
        await staff_watch(bot, guild, who, "ban")

    async def member_remove(member):
        for r in member.roles:
            _snap_role(r)
        await _record(bot, member.guild, "kick", member.id)           # only counts if the audit log says "kick"
        who = await _executor(member.guild, "kick", member.id)
        await staff_watch(bot, member.guild, who, "kick")

    async def role_guard(before, after):
        for r in list(before.roles) + list(after.roles):
            _snap_role(r)          # keep role->members snapshot fresh
        guild = after.guild
        cfg = bot.config.get(str(guild.id))
        prot = set((cfg or {}).get("protected_roles") or []) if isinstance(cfg, dict) else set()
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

    started = {"v": False}
    original_on_ready = bot.on_ready

    async def on_ready():
        await original_on_ready()
        for g in bot.guilds:
            snapshot_all(g)
        if not started["v"]:
            started["v"] = True
            asyncio.create_task(backup_loop())
            asyncio.create_task(absent_dm_loop(bot))

    bot.on_ready = on_ready
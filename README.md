# GOGO.333 — Discord Bot (HERMANOS)

All-in-one Discord bot in Python (`discord.py`) for the HERMANOS server: AI assistant, moderation, protection, levels/economy, voice, and info panels (weather, prayer, football, currency, free games, deals, live streams).

## Run the bot (server / VPS)

```bash
git clone https://github.com/nigag193-prog/gogo.333.git
cd gogo.333
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # 3emmer DISCORD_TOKEN o GEMINI_API_KEY, ma t-pushi-ch .env
python3 run_bot.py
```

`run_bot.py` is the 24/7 entry point: it reads `.env`, builds `guild_config.json` from `make_config.json` + `servers/*.json`, and registers all modules. Each module is optional — if one fails to load, the bot logs the error and keeps running.

`main.py` is a separate desktop GUI (CustomTkinter) — "AI Server Builder" — to generate a server blueprint with AI and build it on Discord. It is not the bot itself.

## Setup

- Discord Developer Portal: enable the **Server Members** and **Message Content** intents for your bot, then invite it with the permissions it needs.
- Copy `.env.example` to `.env` and fill in at least `DISCORD_TOKEN` and `GEMINI_API_KEY`.
- Optional: `gemini_keys.txt` (one Gemini key per line) gives each server its own key; `FOOTBALL_DATA_KEY`, Twitch/Kick keys are only needed for football/live panels.
- `guild_config.json` in this repo is a blueprint/snapshot of the HERMANOS server (identical to `make_config.json`). At runtime `run_bot.py` rewrites it in per-guild format — `make_config.json` is the real blueprint, do not delete it.

## Deploy on a VPS (systemd)

```bash
sudo cp hermanos-bot.service /etc/systemd/system/
# Beddel WorkingDirectory/ExecStart f l-file l-path dyal repo f VPS dyalek.
sudo systemctl daemon-reload
sudo systemctl enable --now hermanos-bot
sudo journalctl -u hermanos-bot -f
```

On bot-hosting / panel hosts without systemd, set the start command to `python3 run_bot.py`, install `requirements.txt`, and put `.env` + keys on the server (never in the repo).

## Main systems

- **Ask GOGO (`assistant.py`)** — multilingual AI assistant in `#ask-gogo`, per-member threads, custom voice channels (`/vc`), `/faq`.
- **Owner AI (`owner_ai.py`)** — owner-only commands in Darija: warn/kick/ban/mute, roles, channels, announcements, `undo` (24h). Dangerous actions ask for confirmation.
- **Moderation/protection** — `modules.py`, `protection.py` (backup/restore, anti-nuke, server lock), `antispam_guard.py` (SpamShield), `smartmod.py` (AI moderation, off by default), `rolesys.py` (insult filter, Warn 1/2/3).
- **Levels/economy (`extras.py`, `bot.py`)** — XP, coins, `/daily` (24h), `/shop`, LFG, starboard.
- **Roles (`getroles.py`, `rolecard.py`)** — `/get role/config/panel`, animated role cards.
- **Profile (`profile.py`)** — `/profile` image card (avatar, level/XP bar, rank, coins, invites, voice time) and level-up cards posted to `/levelup-setup` channel.
- **Invites & stats (`invites.py`, `serverstats.py`)** — invite tracker (who invited whom, `/invites`, `/invite-leaderboard` image card with avatars, join announcements with pictures; needs Manage Server), 📊 Server Stats counter channels (`/stats-setup`) and an auto-updating dashboard card (`/stats-panel`).

## Reaction roles panel

1. `/get config` — choose which roles members can claim (max 100).
2. `/get emoji` (optional) — set the emoji of one role. A normal emoji, or a custom emoji from this server (`<:name:123…>`). Run it with no role to open a menu with **all** self-service roles (25 per page) — pick one, then type its emoji in a popup. Or type a role name: the role field is searchable, so typing lists every matching role. (Discord's own role picker only shows 10 roles and cannot be searched, so the bot shows them itself.) `/get emoji role:Team emoji:✅` still works as before, and `/get emoji role:Team` with no emoji opens the popup directly. Without a chosen emoji, a default one is used.
3. `/get panel` — posts the **REACT TO GET YOUR ROLE** panel: one line per role (`emoji | @role`), the gold HERMANOS COMMUNITY banner (`hermanos_banner.png`), and one reaction per role.

React to get a role, remove your reaction to drop it again. The panel holds at most **20 roles** (Discord reaction limit); any extra roles stay available via the private `/get role` menu. Custom emojis must be from this server.

## XP, voice time and level roles

- **Messages:** 15–25 XP per message (60s cooldown). **Voice:** 20 XP per 10 minutes in a voice channel (AFK time does not count, bots do not count). Level = `sqrt(XP / 100)` (Level 1 = 100 XP, Level 5 = 2,500 XP, Level 10 = 10,000 XP).
- **Ladder roles:** on every level-up the bot auto-creates (if missing) and gives the role **⭐ Level 1** … **⭐ Level 10** (gradient purple → gold, hoisted), and removes the lower ladder roles, so only the highest one shows. Above level 10 you keep ⭐ Level 10.
- **⭐ HR XP:** awarded when a member reaches **60 total minutes in voice** or **Level 10**. On award, the member gets a **DM** ("Mabrouk, you earned ⭐ HR XP…") and a gold log in the members log channel ("⭐ HR XP role awarded", with Level / Total XP / Voice minutes / Reason). Every level-up also sends a short DM + a "⬆️ Level up" log.
- **Protection:** only the **Owner** and a **Founder** (role name containing "founder", e.g. 💫 [HR] Founder) may remove ⭐ HR XP or a ⭐ Level role. If anyone else removes one, the bot puts it back immediately and logs "🛡️ Protected role removal blocked" in the mod log. The bot itself is allowed (it swaps ladder roles on level-up).
- **Setup:** roles are created automatically when the bot starts (after `git pull` + restart) and with `/setup-xp-roles` (Manage Roles). `/setup-xp-roles` turns levels ON for the server itself — if it used to say "Levels are off", just run it again and it will enable levels and create the roles. If it says another bot (MEE6 / ProBot) handles levels, turn that bot's Levels off in its dashboard (or remove it) first, then run `/setup-xp-roles` again. If roles still don't appear, check 1) `git pull` + restart done on the VPS, 2) bot role is above the XP roles in Server Settings → Roles. If `levels` is disabled in the config, message XP, voice XP, ladder roles and HR XP all stop. A bot restart loses the voice session in progress (only the minutes since the last join are lost, not the saved total).
- **Voice** — `voice247.py` (`/stay` / `/unstay`: the bot sits in a voice channel 24/7), voice XP in `bot.py`. Music and Quran radio were removed; `/cleanup` deletes their leftover channels.
- **Info panels** — `weather.py`, `prayer.py`, `currency.py`, `football.py`, `freegames.py`, `deals.py`, `live.py` (each: `/x setup #channel` + update loop).
- **Server builder** — `builder.py` (AI blueprint from text/screenshots), `onboard.py` (auto-setup on join), `bot.py:apply_blueprint/export_server`.

## Owner tools (`/removeallroles`, `/voicelock`, `/shutup`)

- **`/removeallroles`** — owner only (server owner or a member with an Owner role); anyone else gets "ma3andkch permission". After a confirm button, it removes **every role from every member**, except members holding an Owner / Founder role and bots, who keep theirs. Roles above GOGO's own role and bot-managed (integration) roles cannot be removed by Discord and are skipped — drag GOGO's role to the top of Server Settings → Roles first. There is no undo command.
- **`/voicelock on|off`** — Owner / Founder only. While ON, nobody except Owner / Founder role holders may stay in voice: everyone already in voice is disconnected at once, and anyone who joins or moves into a voice channel is disconnected immediately, every time they come back. Channels whose name contains "owner" are exempt, and bots are never touched (`/stay` keeps working). The lock is saved in `guild_config.json` (`ownertools.voicelock`), survives restarts, and sweeps voice once on startup.
- **`/shutup @user` / `/unshutup @user`** — staff (Manage Messages) or Owner / Founder. While shut up, every message that user sends is deleted at once and GOGO answers "sir hta traba w t3raf thdar 3ad twali tktb" (the answer deletes itself after a few seconds). No XP, commands or AI run for that user. Owner / Founder and bots can never be shut up. The list is saved in `guild_config.json` (`ownertools.shutup`) and survives restarts.

- **`/cleanup`** — owner only. Music and Quran radio were removed from GOGO; this deletes their leftover channels (and their categories once empty) after showing the list and asking for confirmation, and drops the old `quran` settings from the config. `/stay` / `/unstay` (bot sits in a voice channel 24/7) and voice XP are unchanged.

## Notes / known gotchas

- There are duplicated systems (anti-spam, anti-nuke, lockdown, `/get`) — they are kept as-is for now; unifying them needs testing before changing behaviour.
- `guild_config.json` is overwritten at runtime; keep `make_config.json` as the blueprint. Saves are atomic (temp file + replace), and the previous good config is kept as `guild_config.json.bak`: if the live file ever becomes unreadable, the bot recovers from the backup (then from `guild_config.invalid.json`, keeping the valid servers) before rebuilding from the blueprint, so a restart no longer wipes levels, `/get` roles/emojis, `/stay`, or panels. `guild_config.json` keys must be server IDs: a blueprint-format file (keys like `welcome`, `verification`, `logs`) is never treated as a guild config — it is rebuilt from the blueprint, not salvaged — and the voice watchdog silently skips any non-numeric key, so a malformed config can no longer spam `[voice247] error: invalid literal for int()` every 30 s.
- Never commit `.env`, `gemini_keys.txt`, or `cookies.txt` — they are in `.gitignore`.

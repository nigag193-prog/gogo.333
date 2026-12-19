"""Football matches menu (adam 2026-12-19, like his screenshot).

  /football setup #channel   (Manage Server) posts the panel: جدول المباريات image
                             with أمس / اليوم / غد buttons. The panel itself shows
                             today's matches and refreshes every 10 minutes.
  /football today    /football tomorrow    /football off

ALL matches together (live, upcoming, finished) - no league choice. Each card:
crests both sides, score centre, live minute / انتهت / kickoff, Arabic league.

Needs a FREE key from https://www.football-data.org/client/register  ->  .env:  FOOTBALL_DATA_KEY=your_key
Competitions of the free plan (as far as I know): Premier League, La Liga, Serie A, Bundesliga, Ligue 1, Champions League,
Euro, World Cup, Eredivisie, Primeira Liga, Championship, Brasileirao. The Moroccan league is NOT in that list.
Times are shown in your time zone:  TIMEZONE=Africa/Casablanca  (default).  The free plan has delayed scores.
"""
import asyncio
import datetime
import os
import time
from typing import Optional

import discord
from discord import app_commands

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.football-data.org/v4/matches"
COMPS = [("ALL", "All competitions", "🌍"), ("PL", "Premier League", "🏴"), ("PD", "La Liga", "🇪🇸"), ("SA", "Serie A", "🇮🇹"),
         ("BL1", "Bundesliga", "🇩🇪"), ("FL1", "Ligue 1", "🇫🇷"), ("CL", "Champions League", "🇪🇺"), ("EC", "Euro", "🇪🇺"),
         ("WC", "World Cup", "🌍"), ("DED", "Eredivisie", "🇳🇱"), ("PPL", "Primeira Liga", "🇵🇹"), ("ELC", "Championship", "🏴"),
         ("BSA", "Brasileirão", "🇧🇷")]
EMOJI = {c[0]: c[2] for c in COMPS}
LIVE = {"IN_PLAY", "PAUSED", "LIVE"}
DONE = {"FINISHED", "AWARDED"}
OFF = {"POSTPONED", "SUSPENDED", "CANCELLED"}
_cache = {}
_share_last = {}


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


def tz():
    name = _env("TIMEZONE", "Africa/Casablanca")
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return datetime.timezone(datetime.timedelta(hours=1), name)


def today():
    return datetime.datetime.now(tz()).date()


class FootballError(Exception):
    pass


def fetch(day, comp="ALL"):
    """Matches whose LOCAL date is `day` -> list of dicts. Cached 5 minutes (the free plan allows 10 requests/minute)."""
    import requests
    key = _env("FOOTBALL_DATA_KEY")
    if not key:
        raise FootballError("no_key")
    ck = (day.isoformat(), comp)
    hit = _cache.get(ck)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    params = {"dateFrom": (day - datetime.timedelta(days=1)).isoformat(), "dateTo": (day + datetime.timedelta(days=2)).isoformat()}
    if comp != "ALL":
        params["competitions"] = comp
    r = requests.get(API, params=params, headers={"X-Auth-Token": key, "User-Agent": "gogo-discord-bot"}, timeout=20)
    if r.status_code in (401, 403):
        raise FootballError("bad_key")
    if r.status_code == 429:
        raise FootballError("busy")
    r.raise_for_status()
    out = []
    for m in r.json().get("matches", []):
        try:
            when = datetime.datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00")).astimezone(tz())
        except (KeyError, ValueError):
            continue
        if when.date() != day:
            continue
        ft = (m.get("score") or {}).get("fullTime") or {}
        out.append({"when": when, "status": m.get("status", ""), "comp": (m.get("competition") or {}).get("name", "?"),
                    "code": (m.get("competition") or {}).get("code", ""),
                    "home": ((m.get("homeTeam") or {}).get("shortName") or (m.get("homeTeam") or {}).get("name") or "?")[:22],
                    "away": ((m.get("awayTeam") or {}).get("shortName") or (m.get("awayTeam") or {}).get("name") or "?")[:22],
                    "home_crest": (m.get("homeTeam") or {}).get("crest") or "",
                    "away_crest": (m.get("awayTeam") or {}).get("crest") or "",
                    "minute": m.get("minute"),
                    "hs": ft.get("home"), "as": ft.get("away")})
    # adam 2026-12-19: all matches together - live first, then upcoming
    # by kickoff, then finished. No league choice.
    def _rank(m):
        if m["status"] in LIVE:
            return (0, m["when"])
        if m["status"] in DONE or m["status"] in OFF:
            return (2, m["when"])
        return (1, m["when"])
    out.sort(key=_rank)
    if len(_cache) > 60:
        _cache.clear()
    _cache[ck] = (time.time(), out)
    return out


def line(m):
    s, hs, as_ = m["status"], m["hs"], m["as"]
    score = f"{hs}-{as_}" if hs is not None and as_ is not None else "?-?"
    if s in LIVE:
        return f"{'⏸' if s == 'PAUSED' else '🔴'} {m['home']} **{score}** {m['away']}"
    if s in DONE:
        return f"✅ {m['home']} **{score}** {m['away']}"
    if s in OFF:
        return f"❌ {m['home']} vs {m['away']} *({s.lower()})*"
    return f"`{m['when']:%H:%M}` {m['home']} vs {m['away']}"


def matches_embed(matches, day, label, comp_name="All competitions", live_only=False):
    if live_only:
        matches = [m for m in matches if m["status"] in LIVE]
    title = f"⚽ {label} · {day:%A %d %B}"
    emb = discord.Embed(title=title, color=0x27AE60)
    if not matches:
        emb.description = "No live matches right now." if live_only else f"No matches in **{comp_name}** that day."
    else:
        groups = {}
        for m in matches:
            groups.setdefault(m["comp"], []).append(line(m))
        for name, lines in list(groups.items())[:24]:
            chunk, size = [], 0
            for ln in lines:
                if size + len(ln) > 950:
                    break
                chunk.append(ln)
                size += len(ln) + 1
            emb.add_field(name=f"{EMOJI.get(next((m['code'] for m in matches if m['comp'] == name), ''), '⚽')} {name}",
                          value="\n".join(chunk), inline=False)
        live_n = sum(1 for m in matches if m["status"] in LIVE)
        emb.description = f"**{len(matches)}** match(es)" + (f" · 🔴 **{live_n}** live" if live_n else "")
    emb.set_footer(text=f"Times: {_env('TIMEZONE', 'Africa/Casablanca')} • Data: football-data.org (delayed scores)")
    return emb


NO_KEY = ("⚽ The football menu needs a **free API key**:\n1. Register at football-data.org/client/register\n"
          "2. Add `FOOTBALL_DATA_KEY=your_key` to the bot's `.env`\n3. Restart the bot.")


def error_text(e):
    code = str(e)
    return {"no_key": NO_KEY, "bad_key": "❌ The football key was refused. Check `FOOTBALL_DATA_KEY` in `.env`.",
            "busy": "⏳ The football service is busy (free plan limit). Try again in a minute."}.get(code, "❌ The football service did not answer.")


def comp_name(code):
    return next((c[1] for c in COMPS if c[0] == code), code)



# ---------------------------------------------------------------- image menu (adam 2026-12-19, like his screenshot)
# جدول المباريات, tabs أمس/اليوم/غد, every match together in rounded cards:
# crest + name both sides, score centre, live minute / انتهت / kickoff,
# league name in Arabic below. No competition choice anywhere.
import io as _io

LEAGUE_AR = {"PL": "الدوري الإنجليزي الممتاز", "PD": "الدوري الإسباني",
             "SA": "الدوري الإيطالي", "BL1": "الدوري الألماني",
             "FL1": "الدوري الفرنسي", "CL": "دوري أبطال أوروبا",
             "EC": "بطولة أوروبا", "WC": "كأس العالم",
             "DED": "الدوري الهولندي", "PPL": "الدوري البرتغالي",
             "ELC": "الدوري الإنجليزي الدرجة الأولى", "BSA": "الدوري البرازيلي"}
PAGE_SIZE = 60  # adam: ga3 matches f tswira wahda
_crest_cache = {}

_AR_FONTS = ["/usr/share/fonts/truetype/noto/NotoKufiArabic-{}.ttf",
             "/usr/share/fonts/truetype/noto/NotoSansArabic-{}.ttf",
             "/usr/share/fonts/truetype/noto/NotoNaskhArabic-{}.ttf"]
_LAT_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans{}.ttf",
              "/usr/share/fonts/dejavu/DejaVuSans{}.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-{}.ttf"]


def _raqm():
    try:
        from PIL import features
        return bool(features.check("raqm"))
    except Exception:
        return False


def _font(size, bold=True, arabic=False):
    from PIL import ImageFont
    pats = (_AR_FONTS + _LAT_FONTS) if arabic else (_LAT_FONTS + _AR_FONTS)
    for pat in pats:
        for style in (("Bold" if bold else "Regular"), ("-Bold" if bold else "")):
            try:
                return ImageFont.truetype(pat.format(style), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _crest(url):
    """Crest image (RGBA) or None. Cached; SVG crests are skipped (Pillow
    cannot open them) and the card falls back to an initials circle."""
    if not url:
        return None
    if url in _crest_cache:
        return _crest_cache[url]
    img = None
    try:
        import requests
        from PIL import Image
        if ".svg" not in url.lower().split("?")[0]:
            r = requests.get(url, timeout=8, headers={"User-Agent": "gogo-discord-bot"})
            if r.ok and not r.content[:200].lstrip().startswith(b"<"):
                img = Image.open(_io.BytesIO(r.content)).convert("RGBA")
    except Exception:
        img = None
    if len(_crest_cache) > 300:
        _crest_cache.clear()
    _crest_cache[url] = img
    return img


def _status(m, ar):
    """(pill text, kind) kind: live/done/upcoming/off"""
    s = m["status"]
    if s in LIVE:
        if s == "PAUSED":
            return ("استراحة" if ar else "HT", "live")
        minute = m.get("minute")
        if minute is None:      # free plan often omits it: estimate
            try:
                minute = int((datetime.datetime.now(tz()) - m["when"]).total_seconds() // 60)
            except Exception:
                minute = None
        if minute is not None and 0 < minute <= 130:
            return (f"{minute}'", "live")
        return ("مباشر" if ar else "LIVE", "live")
    if s in DONE:
        return ("انتهت" if ar else "FT", "done")
    if s in OFF:
        return (s.title(), "off")
    return (m["when"].strftime("%H:%M"), "upcoming")


def render_image(matches, offset, page=0):
    """PNG bytes of one page. Runs in a thread (crest downloads + Pillow)."""
    from PIL import Image, ImageDraw
    ar = _raqm()   # without libraqm Arabic renders disconnected: use Latin
    pages = max(1, (len(matches) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    shown = matches[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    W, pad, card_h, gap = 1000, 36, 168, 18
    head_h = 210
    H = head_h + max(1, len(shown)) * (card_h + gap) + 56
    img = Image.new("RGB", (W, H), (238, 240, 246))
    d = ImageDraw.Draw(img)
    ink, grey = (24, 28, 45), (110, 116, 135)
    teal, card_bg = (13, 122, 106), (226, 231, 240)

    def text(xy, s, size, fill=ink, bold=True, arabic=False, anchor="mm"):
        kw = {}
        if arabic and ar:
            kw = {"direction": "rtl", "language": "ar"}
        d.text(xy, s, font=_font(size, bold, arabic), fill=fill, anchor=anchor, **kw)

    # title + tabs (RTL order like the screenshot: أمس right, غد left)
    text((W // 2, 58), "جدول المباريات" if ar else "Match Schedule", 52, arabic=ar)
    d.line([(pad, 58), (250, 58)], fill=(167, 139, 250), width=4)
    d.line([(W - 250, 58), (W - pad, 58)], fill=(167, 139, 250), width=4)
    tabs = [(-1, "أمس" if ar else "Yesterday"), (0, "اليوم" if ar else "Today"),
            (1, "غد" if ar else "Tomorrow")]
    tab_w = (W - pad * 2) // 3
    d.rounded_rectangle([pad, 108, W - pad, 188], 22, fill=(232, 235, 242),
                        outline=(205, 210, 222), width=2)
    for i, (off, label) in enumerate(tabs):
        x1 = W - pad - (i + 1) * tab_w + 8
        x2 = W - pad - i * tab_w - 8
        if off == offset:
            d.rounded_rectangle([x1, 118, x2, 178], 16, fill=teal)
            text(((x1 + x2) // 2, 148), label, 36, fill=(255, 255, 255), arabic=ar)
        else:
            text(((x1 + x2) // 2, 148), label, 34, fill=(80, 88, 108), arabic=ar)

    y = head_h
    if not shown:
        d.rounded_rectangle([pad, y, W - pad, y + card_h], 26, fill=card_bg)
        text((W // 2, y + card_h // 2),
             "لا توجد مباريات" if ar else "No matches", 40, fill=grey, arabic=ar)
    for m in shown:
        pill, kind = _status(m, ar)
        d.rounded_rectangle([pad, y, W - pad, y + card_h], 26, fill=card_bg)
        if kind == "live":      # red edge like the screenshot's live card
            d.rounded_rectangle([pad, y, pad + 14, y + card_h], 7, fill=(190, 30, 55))
            d.rectangle([pad + 7, y, pad + 14, y + card_h], fill=(190, 30, 55))
        for cx, name, crest_url in ((210, m["home"], m.get("home_crest")),
                                    (W - 210, m["away"], m.get("away_crest"))):
            crest = _crest(crest_url)
            if crest is not None:
                c = crest.copy()
                c.thumbnail((104, 104))
                img.paste(c, (cx - c.width // 2, y + 14 + (104 - c.height) // 2), c)
            else:
                d.ellipse([cx - 46, y + 20, cx + 46, y + 112], fill=(255, 255, 255),
                          outline=(190, 196, 212), width=3)
                initials = "".join(w[0] for w in name.split()[:2]).upper() or "?"
                text((cx, y + 66), initials, 40, fill=grey)
            label = name if len(name) <= 20 else name[:19] + "…"
            text((cx, y + card_h - 30), label, 31)
        hs, as_ = m.get("hs"), m.get("as")
        score = f"{hs} - {as_}" if hs is not None and as_ is not None else "vs"
        text((W // 2, y + 52), score, 54)
        pill_fill = {"live": (105, 20, 45), "done": (255, 255, 255),
                     "upcoming": (255, 255, 255), "off": (255, 255, 255)}[kind]
        pill_ink = (255, 255, 255) if kind == "live" else (70, 76, 95)
        pill_ar = bool(ar and any("\u0600" <= c <= "\u06ff" for c in pill))
        pw = max(96, int(d.textlength(pill, font=_font(30, True, pill_ar))) + 44)
        d.rounded_rectangle([W // 2 - pw // 2, y + 86, W // 2 + pw // 2, y + 128],
                            21, fill=pill_fill)
        if kind == "live":
            d.ellipse([W // 2 + pw // 2 - 30, y + 101, W // 2 + pw // 2 - 16, y + 115],
                      fill=(255, 70, 90))
        text((W // 2 - (10 if kind == "live" else 0), y + 107), pill, 30,
             fill=pill_ink, arabic=pill_ar)
        league = LEAGUE_AR.get(m.get("code") or "", m.get("comp") or "")
        text((W // 2, y + card_h - 22), league, 26, fill=grey, bold=False,
             arabic=bool(ar and league and "\u0600" <= league[0] <= "\u06ff"))
        y += card_h + gap
    foot = f"{page + 1}/{pages} · football-data.org"
    text((W // 2, H - 28), foot, 24, fill=grey, bold=False)
    buf = _io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _file(matches, offset, page=0):
    return discord.File(_io.BytesIO(render_image(matches, offset, page)),
                        filename="football.png")


# ---------------------------------------------------------------- menus
async def show(interaction, comp, offset, live_only=False, edit=False, public=False, page=0):
    """All matches of that day together as one image (adam 2026-12-19).
    `comp`/`live_only` kept for call-site compatibility, no longer used:
    there is no league choice anymore."""
    day = today() + datetime.timedelta(days=offset)
    try:
        matches = await asyncio.to_thread(fetch, day, "ALL")
    except FootballError as e:
        msg = error_text(e)
        if edit:
            await interaction.response.edit_message(content=msg, embed=None,
                                                    attachments=[], view=None)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
        return
    except Exception:
        await interaction.response.send_message("❌ The football service did not answer.", ephemeral=True)
        return
    pages = max(1, (len(matches) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    png = await asyncio.to_thread(render_image, matches, offset, page)
    f = discord.File(_io.BytesIO(png), filename="football.png")
    view = ResultView(offset, page, pages)
    if edit:
        await interaction.response.edit_message(content=None, embed=None,
                                                attachments=[f], view=view)
    else:
        await interaction.response.send_message(file=f, view=view, ephemeral=not public)


class PanelView(discord.ui.View):
    """Persistent panel buttons: أمس / اليوم / غد + refresh. Clicking opens
    your own copy of that day's image; the panel itself stays on today."""
    def __init__(self):
        super().__init__(timeout=None)
        for label, cid, off in (("أمس", "gogo:fb:yesterday", -1),
                                ("اليوم", "gogo:fb:today", 0),
                                ("غد", "gogo:fb:tomorrow", 1)):
            b = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary,
                                  custom_id=cid)
            b.callback = (lambda o: (lambda interaction: show(interaction, "ALL", o)))(off)
            self.add_item(b)
        r = discord.ui.Button(label="تحديث", emoji="🔄",
                              style=discord.ButtonStyle.secondary, custom_id="gogo:fb:refresh")
        r.callback = self.on_refresh
        self.add_item(r)

    async def on_refresh(self, interaction):
        _cache.clear()
        await show(interaction, "ALL", 0)


class ResultView(discord.ui.View):
    def __init__(self, offset, page=0, pages=1):
        super().__init__(timeout=600)
        self.offset, self.page, self.pages = offset, page, pages
        for label, off in (("أمس", -1), ("اليوم", 0), ("غد", 1)):
            b = discord.ui.Button(
                label=label,
                style=(discord.ButtonStyle.success if off == offset
                       else discord.ButtonStyle.secondary))
            b.callback = (lambda o: (lambda i: show(i, "ALL", o, edit=True)))(off)
            self.add_item(b)
        r = discord.ui.Button(label="تحديث", emoji="🔄", style=discord.ButtonStyle.secondary)
        r.callback = self.on_refresh
        self.add_item(r)
        if pages > 1:
            prev = discord.ui.Button(label="◀", style=discord.ButtonStyle.secondary,
                                     disabled=page <= 0)
            prev.callback = lambda i: show(i, "ALL", self.offset, edit=True,
                                           page=self.page - 1)
            self.add_item(prev)
            nxt = discord.ui.Button(label="▶", style=discord.ButtonStyle.secondary,
                                    disabled=page >= pages - 1)
            nxt.callback = lambda i: show(i, "ALL", self.offset, edit=True,
                                          page=self.page + 1)
            self.add_item(nxt)
        s = discord.ui.Button(label="📢", style=discord.ButtonStyle.primary)
        s.callback = self.on_share
        self.add_item(s)

    async def on_refresh(self, interaction):
        _cache.clear()
        await show(interaction, "ALL", self.offset, edit=True, page=self.page)

    async def on_share(self, interaction):
        key = (interaction.guild_id, interaction.user.id)
        if time.time() - _share_last.get(key, 0) < 60:
            await interaction.response.send_message("Please wait a minute before sharing again.", ephemeral=True)
            return
        _share_last[key] = time.time()
        await show(interaction, "ALL", self.offset, public=True, page=self.page)


# ---------------------------------------------------------------- panel
async def _panel_file(matches):
    """Today's image for the panel; empty-state image if no key/matches."""
    return discord.File(
        _io.BytesIO(await asyncio.to_thread(render_image, matches or [], 0, 0)),
        filename="football.png")


async def refresh_panels(bot):
    matches = None
    try:
        matches = await asyncio.to_thread(fetch, today(), "ALL")
    except FootballError as e:
        if str(e) != "no_key":
            bot.log(f"[football] {e}")
    except Exception as e:
        bot.log(f"[football] {type(e).__name__}: {e}")
        return
    f = await _panel_file(matches)
    for gid, cfg in list(bot.config.items()):
        c = cfg.get("football") if isinstance(cfg, dict) else None
        guild = bot.get_guild(int(gid)) if c else None
        ch = guild.get_channel(int(c["channel_id"])) if guild else None
        if ch is None:
            continue
        try:
            msg = await ch.fetch_message(int(c["message_id"]))
            # fresh File per guild: a File can only be uploaded once
            await msg.edit(content=None, embed=None,
                           attachments=[discord.File(_io.BytesIO(f.fp.getvalue()),
                                                     filename="football.png")],
                           view=PanelView())
        except discord.HTTPException as e:
            bot.log(f"[football] cannot update the panel in {guild.name}: {e} (run /football setup again)")


async def loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            await refresh_panels(bot)
        except Exception as e:
            bot.log(f"[football] error: {e}")
        await asyncio.sleep(120)


async def install(bot, guild, channel):
    """Post the football panel in `channel` and remember it (used by the automatic setup)."""
    day, matches = today(), None
    try:
        matches = await asyncio.to_thread(fetch, day, "ALL")
    except Exception:
        pass
    msg = await channel.send(file=await _panel_file(matches), view=PanelView())
    bot.config.setdefault(str(guild.id), {})["football"] = {"channel_id": channel.id, "message_id": msg.id}
    bot.persist()
    return msg


def register(bot):
    group = app_commands.Group(name="football", description="Football matches", guild_only=True)

    @group.command(name="setup", description="(Admin) Post the football menu in a channel")
    @app_commands.describe(channel="The football channel")
    async def setup(inter: discord.Interaction, channel: discord.TextChannel):
        if not inter.user.guild_permissions.manage_guild:
            await inter.response.send_message("You need the Manage Server permission.", ephemeral=True)
            return
        await inter.response.defer(ephemeral=True)
        day, matches = today(), None
        try:
            matches = await asyncio.to_thread(fetch, day, "ALL")
        except Exception:
            pass
        try:
            msg = await channel.send(file=await _panel_file(matches), view=PanelView())
        except discord.HTTPException as e:
            await inter.followup.send(f"❌ I could not post in {channel.mention}: {e}", ephemeral=True)
            return
        bot.config.setdefault(str(inter.guild_id), {})["football"] = {"channel_id": channel.id, "message_id": msg.id}
        bot.persist()
        warn = "" if _env("FOOTBALL_DATA_KEY") else "\n⚠️ `FOOTBALL_DATA_KEY` is not set yet (free key at football-data.org), the menu will not show matches until you add it."
        await inter.followup.send(f"✅ The football menu is live in {channel.mention}.{warn}", ephemeral=True)

    @group.command(name="off", description="(Admin) Stop updating the football panel")
    async def off(inter: discord.Interaction):
        if not inter.user.guild_permissions.manage_guild:
            await inter.response.send_message("You need the Manage Server permission.", ephemeral=True)
            return
        (bot.config.get(str(inter.guild_id)) or {}).pop("football", None)
        bot.persist()
        await inter.response.send_message("Done. You can delete the panel message.", ephemeral=True)

    @group.command(name="today", description="Today's matches, all together")
    @app_commands.describe(public="Show everybody")
    async def today_cmd(inter: discord.Interaction, public: bool = False):
        await show(inter, "ALL", 0, public=public)

    @group.command(name="tomorrow", description="Tomorrow's matches, all together")
    @app_commands.describe(public="Show everybody")
    async def tomorrow_cmd(inter: discord.Interaction, public: bool = False):
        await show(inter, "ALL", 1, public=public)

    bot.tree.add_command(group)
    started = {"v": False}
    original_on_ready = bot.on_ready

    async def on_ready():
        await original_on_ready()
        if not started["v"]:
            started["v"] = True
            bot.add_view(PanelView())
            asyncio.create_task(loop(bot))

    bot.on_ready = on_ready

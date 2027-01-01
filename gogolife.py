"""GOGO's life: Voice Ghost (59), anniversaries (62), daily question (65).

59 Voice Ghost: a member who sits in voice with the mic muted for a long
   time becomes a ghost: GOGO gives him the 👻 Ghost role and comments
   about him with a DIFFERENT line every time (AI-written when possible,
   big template pool otherwise, never the same twice in a row). Unmute
   or leave voice and the role goes away.
62 Anniversaries: GOGO remembers the day each member joined (and the day
   he earned HR XP) and celebrates it by itself with a message and a
   coin gift. Milestones too: 30 / 100 / 365 days in the server.
65 Daily question: once a day GOGO picks a random member, tags him in the
   chat of a RANDOM VOICE channel (adam: questions only in voice-channel
   chats) and asks him a
   question. Then it plays with his mind until he answers: hints, teasing,
   persuasion. If he insults GOGO, GOGO roasts him back ("mkalkh, ma3rftich
   l-jawab w khtarti tsabni?") and keeps pushing. When he finally answers,
   GOGO tells him if it is right or wrong, gives coins if right, and then
   stops talking to him. /gogo-quiz starts one now (Manage Server).
"""
import asyncio
import datetime
import os
import random
import re
import time

import discord
from discord import app_commands

GHOST_AFTER = 90 * 60          # muted in voice this long = ghost
GHOST_ROLE = "👻 Ghost"
QUIZ_TIMEOUT = 6 * 3600
QUIZ_MAX_ATTEMPTS = 5
QUIZ_REWARD = 300
ANNIVERSARY_GIFT = 500
EXCLUDE_CHANNEL_WORDS = ("log", "mod", "staff", "ticket", "admin", "owner",
                         "welcome", "rules", "announce", "stats", "verify")

def _now():
    """Owner's timezone (TIMEZONE env, like automation.py), not the host's:
    the host clock can be hours off, which would move the daily quiz."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(
            ZoneInfo(os.getenv("TIMEZONE", "Africa/Casablanca")))
    except Exception:
        return datetime.datetime.now()


_ghost_since = {}              # (guild, user) -> ts muted since
_ghosts = set()                # (guild, user) currently ghost
_last_line = {}                # (guild, kind) -> last template used

GHOST_LINES = [
    "{who} kayn m3ana f voice walakin ro7o ghayba 👻",
    "Chi wahed y-fi9 {who}, rah wla ghost b sah 👻",
    "{who} saket men zman... wach ba9i 3ayech? 👻",
    "Mic dyal {who} mat, w howa wla ro7 kat-hawem f voice 👻",
    "{who} kay-sma3 kolchi w ma kay-goul walou... ghost mode 👻",
    "Attention: {who} t7awel l ghost, li y-sma3 sawto y-3lamna 👻",
    "{who} f voice ghir b jismo, 3a9lo f blasa akhra 👻",
    "Ghost jdid f server: {who} 👻 Sawto ghayb men sa3at",
    "{who} kay-ra9ebna b skat... ana khayf mno daba 👻",
    "Ila {who} hdar daba, ghadi n-tkhla3 kamlin 👻",
    "{who} wla decoration dyal voice channel 👻",
    "Skat dyal {who} wla aswat men kalamo 👻",
]
GHOST_BACK_LINES = [
    "{who} rja3 men l-mawt! Sawto ba9i kayn 😂",
    "Ghost {who} tkalem! Ma3jiza f HERMANOS 🔥",
    "{who} fa9 akhira, marhba bik bin la7ya2 😄",
    "Sawt {who} rja3, safi ma ba9ach ghost 👻➡️😄",
]
ANNIVERSARY_LINES = [
    "Nhar b7al l-youm, {who} dkhal HERMANOS 🎂 {gift} coins gift men 3andi!",
    "Anniversaire dyal {who} f server l-youm! 🎉 Khod {gift} coins a sahbi",
    "{who} kamal {years} f HERMANOS 🎂 Hadchi kay-stahel {gift} coins",
    "Ma nsitch a {who}: nhar b7al hada dkhalti 3andna 🎉 {gift} coins lik",
]
MILESTONE_LINES = [
    "{who} kamal {days} nhar f HERMANOS 🔥 {gift} coins gift!",
    "{days} nhar w {who} ba9i m3ana 💪 Khod {gift} coins",
]
QUESTIONS = [  # (question, accepted answers) adam 2027-01-01 varied bank
    ('Chhal men continent kayn f l3alam?', ['7', 'sab3a']),
    ('Achno hiya 3asimat lmaghrib?', ['rabat', 'rbat']),
    ('Chhal men joueur kayl3ab f equipe dyal kora f terrain?', ['11', 'hdach']),
    ('Achno akbar ocean f l3alam?', ['pacifique', 'pacific', 'lhadi']),
    ('Chhal men nhar kayn f sana bissextile?', ['366']),
    ('Achno hiya akbar planete f systeme solaire?', ['jupiter', 'mushtari']),
    ('Chkon rbah coupe du monde 2022?', ['argentine', 'argentina', 'larjantin']),
    ('Chhal men qalb 3and loctopus?', ['3', 'tlata']),
    ('Achno lhayawan li kaybadal louno 3la hsab lblasa?', ['cameleon', 'hirba']),
    ('Chhal men daqiqa kayn f nhar kamel?', ['1440']),
    ('Achno hiya asra3 hayawan f lard?', ['guepard', 'fahd', 'cheetah']),
    ('Achno lmetal li kaykoun liquide f temperature dyal dar?', ['mercure', 'zibaq']),
    ('Achno hiya 3asimat fransa?', ['paris']),
    ('Achno hiya 3asimat espania?', ['madrid']),
    ('Achno hiya 3asimat italia?', ['rome', 'roma']),
    ('Achno hiya 3asimat lallemagne?', ['berlin']),
    ('Achno hiya 3asimat lingliz?', ['london', 'londres']),
    ('Achno hiya akbar mdina f lmaghrib b sokan?', ['casablanca', 'dar lbida', 'casa']),
    ('Achno howa atwal nahr f l3alam?', ['nil', 'lnil']),
    ('Achno hiya akbar sahra harra f l3alam?', ['sahara', 'ssahra']),
    ('Achno howa a3la jabal f l3alam?', ['everest']),
    ('Achno hiya akbar jazira f l3alam?', ['groenland', 'greenland']),
    ('Chhal men wilaya kayn f mirikan?', ['50', 'khamsin']),
    ('Achno hiya 3asimat lyaban?', ['tokyo']),
    ('Achno hiya 3asimat ssine?', ['pekin', 'beijing']),
    ('Achno hiya 3asimat lhind?', ['new delhi', 'delhi']),
    ('Achno hiya 3asimat lbresil?', ['brasilia']),
    ('Achno hiya 3asimat canada?', ['ottawa']),
    ('Achno hiya 3asimat australia?', ['canberra']),
    ('Achno hiya 3asimat misr?', ['le caire', 'cairo', 'lqahira']),
    ('Achno hiya 3asimat ljazair?', ['alger', 'ljazair']),
    ('Achno hiya 3asimat tounes?', ['tunis', 'tounes']),
    ('Achno howa lbahr li kayfarraq bin lmaghrib w espania?', ['mediterranee', 'labyad lmotawassit', 'motawassit']),
    ('Achno hiya asghar planete f systeme solaire?', ['mercure', 'mercury']),
    ('Achno hiya lplanete lhamra?', ['mars', 'lmirrikh']),
    ('Achno hiya lplanete li 3andha halaqat kbira?', ['saturne', 'zuhal']),
    ('Chhal men qamar 3and lard?', ['1', 'wahd']),
    ('Achno hiya najma li qriba lina aktar?', ['chams', 'soleil', 'sun']),
    ('Chhal men daqiqa kayhtaj daw chams bach ywsal lard?', ['8', 'tmanya']),
    ('Achno howa lgaz li kantnafsouh bach n3ichou?', ['oxygene', 'oksijin']),
    ('Achno hiya lformule dyal lma?', ['h2o']),
    ('Chhal men daraja kayghli lma f niveau lbahr?', ['100', 'mya']),
    ('Chhal men daraja kaytjammad lma?', ['0', 'sifr']),
    ('Achno howa akbar hayawan f l3alam?', ['baleine bleue', 'blue whale', 'lhout lazraq']),
    ('Achno howa akbar hayawan f lard?', ['fil', 'elephant', 'lfil']),
    ('Achno howa atwal hayawan f lard?', ['girafe', 'zarafa']),
    ('Achno howa lhayawan li kayn3as chtwa kamla?', ['dours', 'ours', 'ddob']),
    ('Chhal men rjal 3and l3ankabout?', ['8', 'tmanya']),
    ('Achno howa tayr li ma kaytirch w kay3oum?', ['pingouin', 'penguin', 'batriq']),
    ('Achno howa asra3 tayr f ssma?', ['faucon', 'saqr', 'falcon']),
    ('Chhal men qalb 3and linsan?', ['1', 'wahd']),
    ('Chhal men 3dam kayn f jism linsan lbaligh?', ['206']),
    ('Achno hiya akbar organe f jism linsan?', ['jild', 'peau', 'skin']),
    ('Chhal men snan 3and linsan lbaligh?', ['32']),
    ('Achno howa lvitamine li kayji men chams?', ['vitamine d']),
    ('Achno howa lorgane li kayssaffi ddam?', ['kilya', 'rein', 'kidney', 'lkilya']),
    ('Achno howa lorgane li kayfakar bih linsan?', ['dmagh', 'cerveau', 'brain', 'ddmagh']),
    ('Chhal hiya 9 zayd 6?', ['15', 'khmstach']),
    ('Chhal hiya 12 darab 8?', ['96']),
    ('Chhal hiya 100 naqis 37?', ['63']),
    ('Chhal hiya 144 maqsouma 3la 12?', ['12']),
    ('Achno howa ljidr dyal 81?', ['9', 'ts3oud']),
    ('Chhal men zawiya kayn f triangle?', ['3', 'tlata']),
    ('Chhal men jiha 3and lhexagone?', ['6', 'stta']),
    ('Chhal men daraja kayn f zawiya qaima?', ['90']),
    ('Chhal hiya 25 f lmya men 200?', ['50']),
    ('Achno howa awel 3adad awali?', ['2', 'jouj']),
    ('Chkon howa malik lmaghrib daba?', ['mohammed 6', 'mohamed 6', 'mohammed vi']),
    ('Achno hiya l3omla dyal lmaghrib?', ['dirham', 'darham']),
    ('Achno hiya lmdina lhamra f lmaghrib?', ['marrakech', 'marrakesh']),
    ('Achno hiya lmdina li fiha masjid lhassan ttani?', ['casablanca', 'casa']),
    ('Achno howa ljabal la3la f lmaghrib?', ['toubkal']),
    ('Achno hiya lmdina lqadima li hiya 3asima 3ilmiya dyal lmaghrib?', ['fes', 'fas']),
    ('Chkon lmontakhab li l3ab m3ah lmaghrib f demi finale coupe du monde 2022?', ['fransa', 'france']),
    ('Chkon howa lmodarrib dyal lmontakhab lmaghribi f coupe du monde 2022?', ['regragui', 'walid regragui']),
    ('Achno hiya lmakla lmaghribiya li kattsayb f tajine?', ['tajine', 'tajin']),
    ('Achno howa chrab lwatani f lmaghrib?', ['atay']),
    ('Chhal men joueur kayn f equipe dyal basket f terrain?', ['5', 'khamsa']),
    ('Chhal men daqiqa kayl3ab match dyal kora?', ['90']),
    ('Chhal men halaqa kayn f symbole dyal jeux olympiques?', ['5', 'khamsa']),
    ('Achno hiya riyada li fiha raquette w volant?', ['badminton']),
    ('Chkon rbah aktar grand slam f tennis rjal?', ['djokovic']),
    ('Achno hiya lmdina li fiha stade santiago bernabeu?', ['madrid']),
    ('Chhal men metre kayn f kilometre wahd?', ['1000', 'alf']),
    ('Chhal men seconde kayn f sa3a?', ['3600']),
    ('Chhal men nhar kayn f chhar fevrier f sana 3adiya?', ['28']),
    ('Achno howa awel chhar f ssana?', ['janvier', 'yanayer']),
    ('Achno howa akher chhar f ssana?', ['decembre', 'dujanbir']),
    ('Chhal men fasl kayn f ssana?', ['4', 'rab3a']),
    ('Achno hiya lougha li kaytkalmou biha f lbresil?', ['portugais', 'portuguese']),
    ('Achno hiya lougha li kaytkalmou biha f lmisr?', ['3arabiya', 'arabe', 'arabic']),
    ('Chkon katb romeo w juliette?', ['shakespeare']),
    ('Achno hiya awel harf f labjadiya l3arabiya?', ['alif']),
    ('Chhal men harf kayn f labjadiya lingliziya?', ['26']),
    ('Achno howa rramz dyal dahab f chimie?', ['au']),
    ('Achno howa rramz dyal lfadda f chimie?', ['ag']),
    ('Achno hiya lmdina li fiha tour eiffel?', ['paris']),
    ('Achno hiya lmdina li fiha big ben?', ['london', 'londres']),
    ('Achno hiya lmdina li fiha statue de la liberte?', ['new york']),
    ('Achno howa lbina li howa atwal f l3alam?', ['burj khalifa']),
    ('Achno hiya ddawla li fiha burj khalifa?', ['emirats', 'uae', 'limarat']),
    ('Chkon ikhtara3 telephone?', ['bell', 'alexander graham bell']),
    ('Chkon ikhtara3 lampoule electrique?', ['edison']),
    ('Achno hiya charika li sawbat iphone?', ['apple']),
    ('Achno howa systeme dyal samsung?', ['android']),
    ('Achno kay3ni www?', ['world wide web']),
    ('Chhal men bit kayn f byte wahd?', ['8', 'tmanya']),
    ('Achno hiya asra3 wasila naql f lard?', ['train', 'tgv', 'qitar']),
    ('Achno howa lhayawan li kaytssamma malik lghabaa?', ['asad', 'lion', 'ssba3']),
    ('Achno howa lhayawan li 3ando khartoum twil?', ['fil', 'elephant']),
    ('Achno howa ttayr li kaygoul koukou?', ['coucou', 'coucou']),
    ('Achno hiya lfakiha li katssamma malikat lfawakih?', ['mangue', 'mango']),
    ('Achno hiya lkhodra li katbki li kayqata3ha?', ['basla', 'oignon', 'onion']),
    ('Achno howa lloun li kayji men khalt lahmar w lazraq?', ['violet', 'banafsaji']),
    ('Achno howa lloun li kayji men khalt lasfar w lazraq?', ['akhdar', 'vert', 'green']),
    ('Chhal men loun kayn f qaws qozah?', ['7', 'sab3a']),
    ('Achno hiya lala li 3andha 88 touche?', ['piano']),
    ('Chhal men wtar 3and lguitare l3adiya?', ['6', 'stta']),
    ('Achno howa lfilm li fih simba?', ['roi lion', 'lion king', 'lmalik lasad']),
    ('Achno hiya lmdina li fiha pyramides?', ['gizeh', 'giza', 'lqahira', 'cairo']),
    ('Chkon bina lpyramides?', ['misriyyin', 'egyptiens', 'pharaons', 'lfara3ina']),
    ('Achno hiya ddawla li fiha muraille kbira?', ['chine', 'ssine', 'china']),
    ('Achno howa atwal nahr f europa?', ['volga']),
    ('Achno hiya akbar dawla f l3alam b lmisa7a?', ['russie', 'russia', 'roussia']),
    ('Achno hiya asghar dawla f l3alam?', ['vatican']),
    ('Achno hiya ddawla li 3andha aktar sokan f l3alam?', ['hind', 'inde', 'india']),
    ('Achno howa lbahr li kayn bin europa w afrique?', ['mediterranee', 'motawassit']),
    ('Chhal men 3in 3and nnahla?', ['5', 'khamsa']),
    ('Achno kayssayb nnahla?', ['3sal', 'miel', 'honey']),
    ('Achno howa lhayawan li kaybadal jildo?', ['hanach', 'serpent', 'snake', 't3ban']),
    ('Chhal men daqiqa kayn f match dyal basket nba?', ['48']),
    ('Achno hiya riyada li fiha kayssaybou but b rjal w kayst3amlou lyad gha gardien?', ['kora', 'football', 'foot']),
    ('Achno howa lhayawan li ma kayn3asch bzaf w kayhlam w howa fayq?', ['dolphin', 'dauphin', 'dolfine']),
]
INSULT_WORDS = ("7mar", "hmar", "kelb", "kalb", "zbi", "9ahba", "qahba", "ghabi",
                "stupid", "idiot", "sakt", "skot", "ma katfhamch", "bot khayb",
                "useless", "trash", "nul", "khaniz")
INTRO_LINES = [
    "wa sahbi 3andi lik sou2al 😏",
    "hbes chno katdir ja wa9t limtihan 😂",
    "sou2al surprise lik a {who} 👀",
    "ila jawbti sahih coins f jibek 🪙",
    "ana w nta daba sou2al wahd w nsaliw 😎",
    "ma thrabch sou2alek wsal 🎤",
    "yallah a {who} warrini chhal dki 😏",
    "sou2al jdid lik a sahbi 👀",
    "rakaz mzyan had sou2al lik 😎",
    "ila 3rafti ljawab rak nadi 🔥",
]
CORRECT_LINES = [
    "Sahih a sahbi ma kontch mtwaqa3ha mennek 😂",
    "GG {who} jawab sahih ana mhtaramk daba 🔥",
    "Wa sahih rak dki aktar ma kont kantsawwar 👑",
    "Bravo {who} jibtiha 🎉",
    "Sahih rak rbahti w ana skhatt 😄",
    "Nadi a {who} jawabek sahih 🔥",
    "Wa3er a sahbi jibti ljawab nichan 😎",
    "Sahih a {who} rak mrakaz lyoum 👀",
]
ROAST_LINES = [
    "Mkalkh 😂 ma3rftich ljawab w khtarti tsabni jawb a sahbi machi s3ib",
    "Hahaha sabbni kima bghiti walakin ljawab baqi ma 3titihch 😏 fakar chwia",
    "Ana bot w 3andi jawab nta insan w ma 3andekch 😂 yallah jawb",
    "Linsult ma ghadi yjawbekch 3la sou2al a {who} 😌 rakezz w jawb",
    "Zid sabb ana ghadi nbqa hna hta tjawb 😎 sou2al baqi kaytsannak",
    "Sabbni w jawb jouj f marra wahda ila qdarti 😂",
    "Kalamek kbira w jawabek ghayb a {who} 😏",
    "Ana ma kantz3afch ana kantsanna ljawab ghir 😌",
    "Roast dyalek da3if bhal jawabek li ma jaach 😂 yallah jawb",
]
PROXY_LINES = [
    "{who} sf tatsift li wahd akhr yjawb blastk 😂😂 jawb b rask a sahbi",
    "Hahaha {who} jayb sahbo yjawb blastou 🤣 sou2al lik nta machi lih",
    "{who} rak katghach daba 😏 jawb nta ana kaytsannak nta",
    "Wa {who} sahbek jawb blastk khayf tjawb b rask 😂",
    "{who} ma qdarch yjawb bohdo jayb lmosa3ada 🤣 yallah nta daba",
    "Sou2al dyal {who} w jawab ja men wahed akhr 😂 {who} fin rak",
]
PROXY_CORRECT_LINES = [
    "{who} sahbek 3raf ljawab w nta la 😂😂 jawb b rask daba rak 3arfo",
    "Jawab sahih walakin machi dyalek a {who} 🤣 goulo nta b fomek",
]
_last_proxy = {}               # (guild, other_user) -> ts, anti-spam
PERSUADE_LINES = [
    "Qrib a {who} fakar chwia akhor rak qader 3liha 💪",
    "La la machi hadak 😂 jarreb marra akhra ghadi tjibha",
    "Hmm jawbek ghrib wakin ana 3arfek dki 3awd fakar 🤔",
    "Ma tstslamch a {who} ljawab qrib mennek aktar ma kattsawwar 👀",
    "Ghalat walakin ma ghadi ngoul likch ljawab 😏 zid hawel",
    "Rak katqarreb wla katb3ad 😂 kamal ana kaytsannak",
    "La a {who} hadak jawab dyal wahed nayem 😴 fiq w jawb",
    "Mohawala zwina walakin ghalta zid wahda akhra 💪",
    "Ana 3andi ljawab w nta la ghadi tjibo ana 3arfek 😏",
    "Fakar b 3aqlek machi b zrba a {who} 🤔",
]


def init_tables(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_quiz("
                 "guild INTEGER PRIMARY KEY, user INTEGER, channel INTEGER,"
                 " question TEXT, answers TEXT, attempts INTEGER DEFAULT 0,"
                 " started REAL)")
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_events("
                 "guild INTEGER, user INTEGER, kind TEXT, day TEXT,"
                 " PRIMARY KEY(guild, user, kind))")
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_celebrated("
                 "guild INTEGER, user INTEGER, kind TEXT, year INTEGER,"
                 " PRIMARY KEY(guild, user, kind, year))")
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_quiz_day("
                 "guild INTEGER PRIMARY KEY, day TEXT)")
    # Separate marker for the AUTO daily quiz: a manual /gogo-quiz test
    # must not count as today's auto question (adam wants GOGO to ask
    # by itself every day even if he tested earlier).
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_quiz_auto_day("
                 "guild INTEGER PRIMARY KEY, day TEXT)")
    # adam 2027-01-01: same member never repeats a question until the
    # whole bank is exhausted for him, then his list resets.
    conn.execute("CREATE TABLE IF NOT EXISTS gogo_quiz_asked("
                 "guild INTEGER, user INTEGER, question TEXT, asked_at REAL,"
                 " PRIMARY KEY(guild, user, question))")
    conn.commit()


def _conn(bot):
    return bot.db.conn


def _gift_coins(bot, guild_id, user_id, amount):
    try:
        import extras
        conn = _conn(bot)
        balance, _, _ = extras._row(conn, guild_id, user_id)
        extras._save(conn, guild_id, user_id, balance=balance + amount)
    except Exception:
        pass


def _announce_channel(bot, guild):
    cfg = bot.gcfg(guild).get("gogo_member") or {}
    return guild.get_channel(cfg.get("channel_id") or 0)


def _pick_line(guild_id, kind, pool, **fmt):
    choices = [l for l in pool if l != _last_line.get((guild_id, kind))]
    line = random.choice(choices or pool)
    _last_line[(guild_id, kind)] = line
    return line.format(**fmt)


async def _ai_line(bot, system, prompt):
    if not getattr(bot, "ai_key", None):
        return None
    try:
        import assistant
        raw = await asyncio.to_thread(assistant._gemini, bot.ai_key, system, prompt)
        # adam 2026-12-25: Darija Latin only, no ...., mood emoji - same
        # cleaner as Ask GOGO, AI lines here must not bypass it.
        line = assistant._clean_reply((raw or "").strip().strip('"'))[:400]
        return assistant._ensure_emoji(line, prompt) if line else None
    except Exception:
        return None


# ---------------------------------------------------------------- 59 ghost
async def on_voice(bot, member, before, after):
    try:
        if member.bot:
            return
        key = (member.guild.id, member.id)
        afk = getattr(member.guild, "afk_channel", None)
        in_afk = after.channel is not None and (
            (afk is not None and after.channel.id == afk.id)
            or "afk" in after.channel.name.casefold())
        in_voice = after.channel is not None and not in_afk
        muted = bool(after.self_mute or after.self_deaf)
        if in_voice and muted:
            _ghost_since.setdefault(key, time.time())
        else:
            _ghost_since.pop(key, None)
            if key in _ghosts:
                _ghosts.discard(key)
                role = discord.utils.get(member.guild.roles, name=GHOST_ROLE)
                if role and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="GOGO: ghost spoke again")
                    except discord.HTTPException:
                        pass
                channel = _announce_channel(bot, member.guild)
                if channel and random.random() < 0.7:
                    line = await _ai_line(
                        bot, "You are GOGO, a funny member of HERMANOS Discord. "
                        "Write ONE short Darija (Latin script) line, different every "
                        "time, joking that this member finally unmuted/spoke after "
                        "being a silent ghost in voice. Use his name. No quotes.",
                        member.display_name)
                    if not line:
                        line = _pick_line(member.guild.id, "ghost_back",
                                          GHOST_BACK_LINES, who=_clean_who(member.display_name))
                    try:
                        await channel.send(line, allowed_mentions=discord.AllowedMentions.none())
                    except discord.HTTPException:
                        pass
    except Exception as e:
        bot.log(f"[gogolife] ghost voice error: {e}")


async def _ghost_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            now = time.time()
            # Seed members already muted in voice (e.g. after a restart):
            # on_voice only fires on a change, so without this their
            # 90 minutes would never start counting.
            for guild in bot.guilds:
                for vc in guild.voice_channels:
                    if "afk" in vc.name.casefold() or (
                            guild.afk_channel and vc.id == guild.afk_channel.id):
                        continue          # AFK w sf: no ghost from AFK
                    for m in vc.members:
                        if not m.bot and m.voice and (m.voice.self_mute or m.voice.self_deaf):
                            _ghost_since.setdefault((guild.id, m.id), now)
            for (guild_id, user_id), since in list(_ghost_since.items()):
                if now - since < GHOST_AFTER or (guild_id, user_id) in _ghosts:
                    continue
                guild = bot.get_guild(guild_id)
                member = guild.get_member(user_id) if guild else None
                if member is None or not member.voice or not member.voice.channel:
                    _ghost_since.pop((guild_id, user_id), None)
                    continue
                if "afk" in member.voice.channel.name.casefold() or (
                        guild.afk_channel
                        and member.voice.channel.id == guild.afk_channel.id):
                    _ghost_since.pop((guild_id, user_id), None)
                    continue
                _ghosts.add((guild_id, user_id))
                role = discord.utils.get(guild.roles, name=GHOST_ROLE)
                if role is None:
                    try:
                        role = await guild.create_role(
                            name=GHOST_ROLE, colour=discord.Colour.light_grey(),
                            reason="GOGO: Voice Ghost")
                    except discord.HTTPException:
                        role = None
                if role and role not in member.roles:
                    try:
                        await member.add_roles(role, reason="GOGO: silent in voice too long")
                    except discord.HTTPException:
                        pass
                channel = _announce_channel(bot, guild)
                if channel:
                    line = await _ai_line(
                        bot, "You are GOGO, a funny member of HERMANOS Discord. "
                        "Write ONE short Darija (Latin script) line, different every "
                        "time, joking that this member has been muted/silent in voice "
                        "for hours and became a ghost. Use his name, add 👻. No quotes.",
                        member.display_name)
                    if not line:
                        line = _pick_line(guild_id, "ghost", GHOST_LINES,
                                          who=_clean_who(member.display_name))
                    try:
                        await channel.send(line, allowed_mentions=discord.AllowedMentions.none())
                    except discord.HTTPException:
                        pass
        except Exception as e:
            bot.log(f"[gogolife] ghost loop error: {e}")
        await asyncio.sleep(300)


# --------------------------------------------------------- 62 anniversaries
def record_event(bot, guild_id, user_id, kind):
    try:
        _conn(bot).execute(
            "INSERT OR IGNORE INTO gogo_events(guild, user, kind, day) VALUES(?,?,?,?)",
            (guild_id, user_id, kind, _now().date().isoformat()))
        _conn(bot).commit()
    except Exception:
        pass


async def _anniversary_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            today = _now().date()
            for guild in bot.guilds:
                channel = _announce_channel(bot, guild)
                if channel is None:
                    continue
                for member in guild.members:
                    if member.bot or member.joined_at is None:
                        continue
                    joined = member.joined_at.date()
                    days = (today - joined).days
                    kind = None
                    if days in (30, 100, 365):
                        kind = f"milestone{days}"
                    elif days >= 365 and joined.month == today.month \
                            and joined.day == today.day:
                        kind = "anniversary"
                    if not kind:
                        continue
                    conn = _conn(bot)
                    seen = conn.execute(
                        "SELECT 1 FROM gogo_celebrated WHERE guild=? AND user=?"
                        " AND kind=? AND year=?",
                        (guild.id, member.id, kind, today.year)).fetchone()
                    if seen:
                        continue
                    conn.execute(
                        "INSERT OR IGNORE INTO gogo_celebrated VALUES(?,?,?,?)",
                        (guild.id, member.id, kind, today.year))
                    conn.commit()
                    _gift_coins(bot, guild.id, member.id, ANNIVERSARY_GIFT)
                    if kind == "anniversary":
                        line = _pick_line(guild.id, "anniv", ANNIVERSARY_LINES,
                                          who=member.mention, gift=ANNIVERSARY_GIFT,
                                          years=f"{days // 365} sana")
                    else:
                        line = _pick_line(guild.id, "mile", MILESTONE_LINES,
                                          who=member.mention, gift=ANNIVERSARY_GIFT,
                                          days=days)
                    try:
                        await channel.send(line)
                    except discord.HTTPException:
                        pass
        except Exception as e:
            bot.log(f"[gogolife] anniversary error: {e}")
        await asyncio.sleep(6 * 3600)


# ------------------------------------------------------------------ 65 quiz
def _quiz_row(bot, guild_id):
    return _conn(bot).execute(
        "SELECT user, channel, question, answers, attempts, started"
        " FROM gogo_quiz WHERE guild=?", (guild_id,)).fetchone()


def _quiz_clear(bot, guild_id):
    _conn(bot).execute("DELETE FROM gogo_quiz WHERE guild=?", (guild_id,))
    _conn(bot).commit()



# adam saw this one about 4 times before tracking existed, so it must
# never come back for him; excluding it for everyone costs one question.
LEGACY_ASKED = {"Achno hiya asra3 hayawan f lard?"}


def _clean_who(name):
    # adam: no hyphen and no comma in quiz messages, display names too
    return (name or "").replace("-", " ").replace(",", " ")


def _norm_answer(text):
    import unicodedata
    text = unicodedata.normalize("NFKD", (text or "").casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.replace("9", "q").replace("'", " ")


def _is_correct(text, accepted):
    norm = _norm_answer(text)
    return any(re.search(r"(?<!\w)" + re.escape(_norm_answer(a)) + r"(?!\w)",
                         norm) for a in accepted if a)


def _pick_question(bot, guild_id, user_id):
    """Unasked question for this member; (question, answers, reset).

    Also avoids a different question with the same answer (Paris the
    capital then Paris the Eiffel tower feels like a repeat), relaxing
    that only when nothing else is left. On a full reset the most
    recently asked question is excluded so a cycle never repeats
    back to back.
    """
    try:
        rows = _conn(bot).execute(
            "SELECT question, asked_at FROM gogo_quiz_asked"
            " WHERE guild=? AND user=? ORDER BY asked_at",
            (guild_id, user_id)).fetchall()
    except Exception:
        rows = []
    asked = {r[0] for r in rows}
    bank = [q for q in QUESTIONS if q[0] not in LEGACY_ASKED]
    unasked = [q for q in bank if q[0] not in asked]
    if not unasked:
        last = rows[-1][0] if rows else None
        pool = [q for q in bank if q[0] != last] or bank
        return random.choice(pool) + (True,)
    asked_answers = {a.casefold() for q in bank if q[0] in asked
                     for a in q[1] if len(a) >= 3 and not a.isdigit()}
    pool = [q for q in unasked
            if not any(a.casefold() in asked_answers for a in q[1])]
    return random.choice(pool or unasked) + (False,)


def _mark_asked(bot, guild_id, user_id, question, reset=False):
    try:
        conn = _conn(bot)
        if reset:
            conn.execute("DELETE FROM gogo_quiz_asked WHERE guild=? AND user=?",
                         (guild_id, user_id))
        conn.execute("INSERT OR REPLACE INTO gogo_quiz_asked VALUES(?,?,?,?)",
                     (guild_id, user_id, question, time.time()))
        conn.commit()
    except Exception:
        pass

async def start_quiz(bot, guild, member=None, force=False, auto=False):
    """Pick a member + a random voice-channel chat, tag him, ask.
    Returns (text, None) or (None, reason). force replaces a running quiz
    (manual /gogo-quiz test); the daily auto quiz never forces. Only an
    auto quiz marks the day done, so a manual test never eats it."""
    row = _quiz_row(bot, guild.id)
    if row:
        if time.time() - (row[5] or 0) <= QUIZ_TIMEOUT and not force:
            return None, "already"
        _quiz_clear(bot, guild.id)   # ignored/old question: never block the next
    if member is None:
        rows = _conn(bot).execute(
            "SELECT user FROM gogo_bonds WHERE guild=? ORDER BY interactions DESC"
            " LIMIT 30", (guild.id,)).fetchall()
        candidates = [guild.get_member(r[0]) for r in rows]
        candidates = [m for m in candidates if m and not m.bot]
        if not candidates:
            candidates = [m for m in guild.members if not m.bot]
        if not candidates:
            return None, "no_member"
        member = random.choice(candidates)
    # adam: questions go ONLY in voice-channel chats, never text channels.
    # The quizzed member must be able to SEE the chat, or he can never
    # answer and the question just blocks the next one for 6 hours.
    def usable(c):
        return ("afk" not in c.name.casefold()
                and not any(w in c.name.casefold() for w in EXCLUDE_CHANNEL_WORDS)
                and c.permissions_for(member).view_channel)
    channels = [c for c in guild.voice_channels
                if usable(c) and c.permissions_for(guild.me).send_messages]
    if not channels:
        # permission check can lie for voice chats: try sending anyway
        channels = [c for c in guild.voice_channels if usable(c)]
    if not channels:
        bot.log(f"[gogolife] quiz: no usable voice channel in {guild.name}")
        return None, "no_channel"
    channel = random.choice(channels)
    # instant: question from the bank, no AI call (adam: GOGO was too slow)
    question, answers, _reset_asked = _pick_question(bot, guild.id, member.id)
    _last_line[(guild.id, "question")] = question
    intro = _pick_line(guild.id, "intro", INTRO_LINES, who=_clean_who(member.display_name))
    text = (f"{member.mention} {intro}\n"
            f"❓ **{question}**\nJawb hna ana kaytsannak 👀")
    # try the chosen voice chat, then the others, before giving up
    sent = False
    for candidate in [channel] + [c for c in channels if c is not channel]:
        try:
            await candidate.send(text)
            channel, sent = candidate, True
            break
        except discord.HTTPException as e:
            bot.log(f"[gogolife] quiz: cannot write in voice chat "
                    f"{candidate.name}: {e}")
    if not sent:
        return None, "cannot_write"
    _mark_asked(bot, guild.id, member.id, question, reset=_reset_asked)
    conn = _conn(bot)
    conn.execute("INSERT OR REPLACE INTO gogo_quiz VALUES(?,?,?,?,?,0,?)",
                 (guild.id, member.id, channel.id, question,
                  "\n".join(answers), time.time()))
    if auto:
        conn.execute("INSERT OR REPLACE INTO gogo_quiz_auto_day VALUES(?,?)",
                     (guild.id, _now().date().isoformat()))
    conn.commit()
    return text, None


async def on_message(bot, message):
    """The quizzed member answering: judge, roast insults, persuade, finish."""
    try:
        if message.author.bot or not message.guild:
            return
        row = _quiz_row(bot, message.guild.id)
        if not row:
            return
        user_id, channel_id, question, answers, attempts, started = row
        if message.channel.id != channel_id:
            return
        if message.author.id != user_id:
            # someone else answering in his place: tease the quizzed member
            if time.time() - started > QUIZ_TIMEOUT:
                return
            key = (message.guild.id, message.author.id)
            if time.time() - _last_proxy.get(key, 0) < 600:
                return
            _last_proxy[key] = time.time()
            target = message.guild.get_member(user_id)
            who = target.mention if target else f"<@{user_id}>"
            text = (message.content or "").casefold()
            accepted = [a for a in answers.split("\n") if a]
            import re as _re
            pool = PROXY_CORRECT_LINES if _is_correct(text, accepted) \
                else PROXY_LINES
            line = _pick_line(message.guild.id, "proxy", pool, who=who)
            await message.reply(line)
            return
        if time.time() - started > QUIZ_TIMEOUT:
            _quiz_clear(bot, message.guild.id)
            await message.channel.send(
                f"{message.author.mention} fat lwa9t 😴 ljawab kan **{answers.splitlines()[0]}** "
                "marra akhra jawb b zrba")
            return
        text = (message.content or "").casefold()
        if any(w in text for w in INSULT_WORDS):
            line = _pick_line(message.guild.id, "roast", ROAST_LINES,
                              who=_clean_who(message.author.display_name))
            await message.reply(line)
            return
        accepted = [a for a in answers.split("\n") if a]
        # Whole-word match: plain substring would call "ma3rftch" a correct
        # answer to "ch7al men 9alb 3and l-octopus?" (answer "3").
        correct = _is_correct(text, accepted)
        if correct:
            _quiz_clear(bot, message.guild.id)
            _gift_coins(bot, message.guild.id, user_id, QUIZ_REWARD)
            line = _pick_line(message.guild.id, "correct", CORRECT_LINES,
                              who=_clean_who(message.author.display_name))
            await message.reply(f"✅ {line} +{QUIZ_REWARD} coins 🪙")
            return
        attempts += 1
        if attempts >= QUIZ_MAX_ATTEMPTS:
            _quiz_clear(bot, message.guild.id)
            await message.reply(
                f"❌ safya salat lmohawalat 😂 ljawab ssahih kan "
                f"**{accepted[0]}** marra akhra rakaz aktar a {_clean_who(message.author.display_name)}")
            return
        _conn(bot).execute("UPDATE gogo_quiz SET attempts=? WHERE guild=?",
                           (attempts, message.guild.id))
        _conn(bot).commit()
        line = _pick_line(message.guild.id, "persuade", PERSUADE_LINES,
                          who=_clean_who(message.author.display_name))
        await message.reply(line)
    except Exception as e:
        bot.log(f"[gogolife] quiz error: {e}")


async def _quiz_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            now = _now()   # owner's timezone, not the host clock
            hour = now.hour
            today = now.date().isoformat()
            if 16 <= hour <= 22:
                for guild in bot.guilds:
                    row = _conn(bot).execute(
                        "SELECT day FROM gogo_quiz_auto_day WHERE guild=?",
                        (guild.id,)).fetchone()
                    if row and row[0] == today:
                        continue
                    # adam: GOGO asks a random member EVERY day by itself,
                    # nobody runs a command. Random moment from 16:00,
                    # guaranteed by 21:00 if it has not happened yet.
                    if hour >= 21 or random.random() < 0.5:
                        await start_quiz(bot, guild, auto=True)
        except Exception as e:
            bot.log(f"[gogolife] quiz loop error: {e}")
        await asyncio.sleep(1800)


_loops_started = False


def register(bot):
    init_tables(bot.db.conn)
    # register() runs before bot.run(): no event loop yet, so the loops
    # start on the first on_ready, like freegames/deals do.
    original_on_ready = bot.on_ready

    async def on_ready():
        global _loops_started
        await original_on_ready()
        if not _loops_started:
            _loops_started = True
            asyncio.create_task(_ghost_loop(bot))
            asyncio.create_task(_anniversary_loop(bot))
            asyncio.create_task(_quiz_loop(bot))

    bot.on_ready = on_ready

    @bot.tree.command(name="gogo-quiz",
                      description="GOGO asks a random member a surprise question now (Manage Server)")
    @app_commands.describe(member="Who to ask (empty = random active member)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def gogo_quiz(interaction: discord.Interaction, member: discord.Member = None):
        await interaction.response.defer(ephemeral=True)
        text, reason = await start_quiz(bot, interaction.guild, member, force=True)
        if text:
            await interaction.followup.send(
                "🎤 Safya GOGO sawwal f chat dyal voice channel w ghadi yb9a "
                "yl3ab lih 3la 3aqlo hta yjawb 😏", ephemeral=True)
        else:
            why = {"no_channel": "ma l9itch voice channel mnasab",
                   "cannot_write": "GOGO ma qdarch yktb f chat dyal voice channels "
                                   "3tih permission Send Messages fihom",
                   "no_member": "ma l9itch member nsawlo"}.get(
                       reason, "ma qdarch ybda sou2al daba")
            await interaction.followup.send(f"⚠️ {why}", ephemeral=True)

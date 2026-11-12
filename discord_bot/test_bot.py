"""Offline checks for bot.py (no Discord, no database). run: uv run python test_bot.py"""
import time
from unittest import mock

import bot

passes = fails = 0


def check(cond, msg):
    global passes, fails
    if cond:
        passes += 1
        print(f"  ok   {msg}")
    else:
        fails += 1
        print(f"  FAIL {msg}")


print("[text]")
check(bot.plain("`9** ``Mike `9reached level `w50``!") == "\\*\\* Mike reached level 50!", "color codes out, markdown escaped")
check("@everyone" not in bot.plain("hi @everyone"), "@everyone made harmless")
check(bot.plain("a`") == "a", "a lone backtick at the end")
check(bot.duration(59) == "0m" and bot.duration(3600 + 120) == "1h 2m" and bot.duration(90000) == "1d 1h", "durations")

print("[config]")
with mock.patch.dict(bot.ENV, {"CHANNEL_SB": "123", "CHANNEL_STAFF": "abc"}):
    check(bot.env_id("CHANNEL_SB") == 123 and bot.env_id("CHANNEL_STAFF") is None and bot.env_id("NOPE") is None, "channel ids: number or off")
env = bot.load_env(bot.HERE / "env-template.txt")
check(env.get("DB_USER") == "sevenps_bot" and env.get("DISCORD_TOKEN") == "", "env-template.txt parses")

print("[ranks]")
ranks = bot.load_ranks()
check(len(ranks) > 0 and all(isinstance(k, int) and v for k, v in ranks.items()), f"resources/ranks.txt read ({len(ranks)} ranks)")

print("[status]")
now = int(time.time())
lines = "Mike\tSTART\tMike\n`6@Hidden``\tSECRET\t\nBob\t\tBob"
with mock.patch.object(bot, "query", return_value=[(now - 10, 3, now - 3600, lines, 9, 4)]):
    s = bot.server_status()
    check(s.online and s.count == 3 and s.uptime == 3600 and s.peak == 9 and s.worlds == 4, "fresh status: online, peak, worlds")
    check(len(s.players) == 3 and s.find("mike").world == "START" and s.find("Bob").world == "", "player list: case-insensitive, world menu = no world")
    check(s.find("Hidden") is None and [p.shown for p in s.in_world("secret")] == ["`6@Hidden``"], "a /nick staff can't be found by name, but shows in the world")
with mock.patch.object(bot, "query", return_value=[(now - 200, 7, now - 3600, lines, 9, 4)]):
    check(bot.server_status() == bot.Status(), "no update for 200 s: offline")
with mock.patch.object(bot, "query", return_value=[]):
    check(bot.server_status() == bot.Status(), "server never ran: offline")
check(bot.parse_players(None) == [] and bot.parse_players("") == [] and len(bot.parse_players("A")) == 1, "empty / old-style player text")
check(bot.status_embed(s).title.startswith("🟢") and bot.status_embed(bot.Status()).title.startswith("🔴"), "status embeds")
check(any(f.name == "Who's on" and "@Hidden" in f.value and "`" not in f.value for f in bot.status_embed(s).fields), "who's on list, color codes out")
many = [bot.Player(f"P{i}", "W", f"P{i}") for i in range(40)]
check(bot.name_list(many, False).endswith("...and 15 more"), "long lists are cut")
with mock.patch.dict(bot.ENV, {"JOIN_INFO": "Line 1\\nLine 2", "LOGO_URL": "http://insecure"}):
    e = bot.status_embed(bot.Status())
    check(any(f.name == "How to join" and f.value == "Line 1\nLine 2" for f in e.fields) and not e.thumbnail.url, "join info with new lines, http logo ignored")

print("[outbox]")
check(bot.outbox_embed("staff", "Mike joined (level 12)").author.name.startswith("➡️"), "join embed")
check(bot.outbox_embed("staff", "Mike left (played 5 min)").author.name.startswith("⬅️"), "leave embed")
check(bot.outbox_embed("staff", "New player registered: Bob").author.name.startswith("🌱"), "new player embed")
check(bot.outbox_embed("staff", "Mike /ban Bob joined (level 1) x").author.name.startswith("🛡️"), "a staff action isn't mistaken for a join")
check(bot.outbox_embed("sb", "`9hi @everyone").description == "hi @​everyone", "sb embed: colors out, no ping")

print("[guild & link]")
rows = [("Alpha", "Bobby:0,Ann:3"), ("Beta", "bob:1")]
check(bot.guild_of(rows, "Bob") == ("Beta", "Elder") and bot.guild_of(rows, "ann") == ("Alpha", "Leader") and bot.guild_of(rows, "Zed") is None, "guild and rank, exact name only")
check(bot.like_escape("a_b%") == "a\\_b\\%", "LIKE wildcards escaped")
codes = {bot.new_link_code() for _ in range(200)}
check(all(len(c) == 6 and set(c) <= set(bot.LINK_CODE_CHARS) for c in codes) and len(codes) > 190, "link codes: 6 clear characters, random")
with mock.patch.dict(bot.ENV, {"ROLE_LINKED": "10", "ROLE_MOD": "11", "ROLE_DEV": "", "ROLE_OWNER": "13"}):
    check(bot.managed_roles() == {10, 11, 13}, "managed roles: only the ones set")
    check(bot.wanted_roles(0, 0) == {10} and bot.wanted_roles(1, 0) == {10, 11} and bot.wanted_roles(3, 0) == {10, 13}, "linked + staff role")
    check(bot.wanted_roles(2, 0) == {10} and bot.wanted_roles(1, 1) == set(), "unset role skipped, banned gets none")

print("[about & help]")
check(bot.about_text() == bot.DEFAULT_ABOUT and len(bot.DEFAULT_ABOUT) <= bot.ABOUT_MAX, "default About Me fits")
with mock.patch.dict(bot.ENV, {"BOT_ABOUT": "Hi\\nthere" + "x" * 500}):
    check(bot.about_text().startswith("Hi\nthere") and len(bot.about_text()) == bot.ABOUT_MAX, "BOT_ABOUT: \\n becomes a new line, cut to 400")
cmds = bot.tree.get_commands()
check({"help", "online", "top", "player", "world", "link", "unlink"} <= {c.name for c in cmds}, "/help registered with the others")
everyone = [c for c in cmds if c.default_permissions is None]
staff = [c for c in cmds if c.default_permissions is not None]
with mock.patch.dict(bot.ENV, {"JOIN_INFO": "IP 1.2.3.4\\nport 17091"}):
    h = bot.help_embed(everyone, staff)
listed = h.fields[0].value + h.fields[1].value
check(all(f"/{c.name}**" in listed for c in cmds) and len(h.fields[1].value) < 1024, "/help lists every command, nothing cut")
check("/ban**" not in h.fields[0].value and h.fields[1].name == "Staff commands", "staff commands apart")
check(len(bot.help_embed(everyone).fields) == 2, "no staff field for normal members")
check(any(f.name == "How to join" and "\n" in f.value for f in h.fields), "/help shows JOIN_INFO")

print("[features]")
import tempfile
from types import SimpleNamespace as NS
from features import moderation, store, welcome

names = {c.name for c in cmds}
check({"ban", "unban", "kick", "timeout", "untimeout", "purge", "warn", "warnings", "clearwarns", "rolepanel"} <= names, "moderation + role panel commands registered")
check(all(c.default_permissions is not None and c.guild_only for c in cmds if c.name in {"ban", "kick", "timeout", "purge", "warn", "rolepanel", "clearwarns"}),
      "mod commands: staff permission + server only")
check(len(cmds) <= 100 and all(len(c.description) <= 100 for c in cmds), "within Discord's limits")
for ev in ("on_member_join", "on_member_remove", "on_message_delete", "on_message_edit"):
    check(getattr(bot.client, ev, None) is not None, f"{ev} wired to the client")
check(bot.intents.members and bot.intents.message_content, "member + message content intents on")

owner, mod, me = NS(id=1, top_role=99), NS(id=2, top_role=10), NS(id=3, top_role=20)
he = moderation.hierarchy_error
check(he(1, mod, NS(id=4, top_role=5), me) is None, "mod can act on a lower member")
check(he(1, mod, NS(id=4, top_role=10), me) and he(1, mod, NS(id=4, top_role=15), me), "not on same or higher role")
check(he(1, owner, NS(id=4, top_role=25), me) and "mine" in he(1, owner, NS(id=4, top_role=25), me), "not above the bot's role, even for the owner")
check(he(1, owner, NS(id=4, top_role=15), me) is None, "owner skips the role check")
check(he(1, mod, mod, me) and he(1, mod, me, me) and he(1, mod, owner, me), "not yourself, the bot or the owner")
check(he(1, mod, NS(id=4), me) is None, "someone who left (no roles) can be banned")
check(len(moderation.audit_reason(NS(id=5), "x" * 900)) == 512, "audit reason cut to 512")

check(welcome.fill("Hi {user} #{count} {server} {name}", "<@5>", "Bob", "S", 7) == "Hi <@5> #7 S Bob", "welcome placeholders")
check(welcome.fill("{user.__class__} {0}", "<@5>", "B", "S", 1) == "{user.__class__} {0}", "welcome text can't format into objects")
check(welcome.RoleButton.__discord_ui_compiled_template__.fullmatch("selfrole:123") and
      not welcome.RoleButton.__discord_ui_compiled_template__.fullmatch("selfrole:12a"), "role button ids")

with tempfile.TemporaryDirectory() as tmp, mock.patch.object(store, "PATH", bot.Path(tmp) / "t.db"):
    check(store.add_warn(1, 5, 2, "spam") == 1 and store.add_warn(1, 5, 2, "again") == 2 and store.add_warn(9, 5, 2, "other") == 1, "warn counts per server")
    w = store.warnings(1, 5)
    check(len(w) == 2 and w[0][2] == "again" and w[0][1] == 2, "warnings newest first")
    check(store.clear_warns(1, 5) == 2 and store.warnings(1, 5) == [] and len(store.warnings(9, 5)) == 1, "clearwarns only that server")

print("[levels]")
from features import levels

check([levels.xp_to_next(i) for i in range(4)] == [100, 155, 220, 295], "MEE6 curve")
check(levels.level_of(0) == (0, 0, 100) and levels.level_of(99) == (0, 99, 100) and levels.level_of(100) == (1, 0, 155), "level from xp")
check(levels.level_of(100 + 155 + 220)[0] == 3, "level 3 at 475 xp")
check(levels.progress_bar(0, 100).count("⬛") == 12 and levels.progress_bar(50, 100).count("\U0001f7e9") == 6 and levels.progress_bar(500, 100).count("\U0001f7e9") == 12, "progress bar")
check(levels.parse_level_roles("5:111, 10:222,x:3,7:,bad") == {5: 111, 10: 222}, "LEVEL_ROLES parsing")
cd = levels.Cooldown()
check(cd.ready((1, 2), 1000) and not cd.ready((1, 2), 1030) and cd.ready((1, 3), 1030) and cd.ready((1, 2), 1061), "one XP message per minute per member")
check({"rank", "leveltop", "givexp", "resetxp"} <= {c.name for c in bot.tree.get_commands()} and getattr(bot.client, "on_message", None), "level commands + on_message wired")
with tempfile.TemporaryDirectory() as tmp, mock.patch.object(store, "PATH", bot.Path(tmp) / "t.db"):
    check(store.add_xp(1, 5, 120) == (0, 120) and store.add_xp(1, 5, 30) == (120, 150) and store.add_xp(1, 6, 500) == (0, 500), "xp adds up")
    check(store.add_xp(1, 6, -9999) == (500, 0) and store.add_xp(1, 6, 300) == (0, 300), "never below 0")
    check(store.xp_of(1, 6) == (300, 1) and store.xp_of(1, 5) == (150, 2) and store.xp_of(1, 7) == (0, 0) and store.xp_of(2, 5) == (0, 0), "xp and place per server")
    check(store.top_xp(1) == [(6, 300), (5, 150)], "level top")
    check(store.reset_xp(1, 6) == 300 and store.xp_of(1, 6) == (0, 0) and store.reset_xp(1, 99) == 0, "reset")

print("[tickets, giveaways, polls]")
from features import giveaway, tickets

pd = giveaway.parse_duration
check(pd("30m") == 1800 and pd("1d 12h") == 129600 and pd("2H") == 7200 and pd("1w") == 604800 and pd("90s") == 90, "durations parse")
check(pd("") is None and pd("abc") is None and pd("10") is None and pd("5m x") is None and pd("-5m") is None, "bad durations refused")
w = giveaway.pick_winners([1, 2, 3, 4, 5], 3)
check(len(w) == 3 and len(set(w)) == 3 and set(w) <= {1, 2, 3, 4, 5}, "3 different winners")
check(giveaway.pick_winners([1, 2], 5) and len(giveaway.pick_winners([1, 2], 5)) == 2 and giveaway.pick_winners([], 1) == [], "more winners than entries")
check(giveaway.split_answers(" Yes | No |  | Yes | " + "x" * 80) == ["Yes", "No", "x" * 55], "poll answers: trimmed, unique, 55 chars")
check(giveaway.JoinButton.__discord_ui_compiled_template__.fullmatch("giveaway:12") and tickets.OpenButton.__discord_ui_compiled_template__.fullmatch("ticket:open"),
      "button ids")
e = giveaway.giveaway_embed(bot.plain, 7, "**Nitro**", 2, 99, 1700000000)
check(e.footer.text == "Giveaway #7" and "\\*\\*Nitro" in e.title and "<t:1700000000:R>" in e.description, "running giveaway embed")
check("<@5>" in giveaway.giveaway_embed(bot.plain, 7, "N", 1, 99, 1700000000, [5]).description and
      "Nobody" in giveaway.giveaway_embed(bot.plain, 7, "N", 1, 99, 1700000000, []).description, "ended giveaway embed")
check(tickets.ticket_name(7) == "ticket-0007", "ticket channel name")
check(tickets.transcript([("2026-11-12 10:00", "Bob", "help", ["https://x/a.png"])]) == "[2026-11-12 10:00] Bob: help\n    attachment: https://x/a.png\n", "transcript")
names = {c.name for c in bot.tree.get_commands()}
check({"ticketpanel", "close", "giveaway", "gend", "reroll", "poll"} <= names, "stage 3 commands registered")
check(len(bot.ctx.ready) >= 1 and getattr(bot.client, "on_guild_channel_delete", None), "giveaway loop + ticket channel cleanup wired")
with tempfile.TemporaryDirectory() as tmp, mock.patch.object(store, "PATH", bot.Path(tmp) / "t.db"):
    t = store.open_ticket(1, 5)
    check(t == 1 and store.open_ticket(1, 5) is None and store.open_ticket(1, 6) == 2, "one open ticket per member")
    store.set_ticket_channel(t, 555)
    check(store.ticket_in(555) == (1, 5) and store.open_ticket_of(1, 5) == (1, 555), "ticket by channel / by member")
    check(store.close_ticket(t) and not store.close_ticket(t) and store.ticket_in(555) is None and store.open_ticket(1, 5) == 3, "close once, then a new one")
    g = store.new_giveaway(1, 10, 99, "Nitro", 1, 1000)
    check(store.toggle_entry(g, 5) == (True, 1) and store.toggle_entry(g, 6) == (True, 2) and store.toggle_entry(g, 5) == (False, 1), "join / leave")
    check(store.due_giveaways(999) == [] and store.due_giveaways(1000) == [g], "due when time is up")
    check(store.end_giveaway(g) and not store.end_giveaway(g) and store.due_giveaways(5000) == [], "ends once")
    check(store.toggle_entry(g, 7) is None and store.entries(g) == [6] and store.giveaway(g)[8] == 1, "no joining after the end")

print("[boards]")
check(all(col.replace("_", "").isalpha() for col, _ in bot.BOARDS.values()), "leaderboard columns are fixed names")
grants = (bot.HERE / "setup_db_user.sql").read_text(encoding="utf-8")
check(all(col in grants for col, _ in bot.BOARDS.values()), "every leaderboard column is granted to the bot account")
check("password" not in grants.split("ON sevenps.peer")[0].split("GRANT SELECT (")[1], "the bot account can't read passwords")
check("last_online" in grants and "uid," in grants and "sevenps.world" in grants and "sevenps.guild" in grants, "/player and /world columns granted")
check("INSERT, DELETE ON sevenps.discord_link_pending" in grants and "INSERT" not in grants.split("ON sevenps.discord_link TO")[0].splitlines()[-1],
      "the bot only makes codes; the server writes the link itself")

print(f"\n{passes} passed, {fails} failed")
raise SystemExit(1 if fails else 0)

"""Giveaways: /giveaway posts a 🎉 Join button, winners are drawn when time is up (checked every 15 s, also after a
bot restart), /gend ends one early, /reroll draws new winners. And /poll, using Discord's own polls."""
import asyncio
import datetime
import random
import re
import time

import discord
from discord import app_commands
from discord.ext import tasks

from . import store
from .common import Ctx

MIN_SECONDS, MAX_SECONDS = 60, 30 * 86400
UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
GOLD, GREY = 0xF1C40F, 0x7F8C8D
POLL_ANSWERS_MAX = 10

_ctx: Ctx | None = None
_rng = random.SystemRandom()


def parse_duration(text: str) -> int | None:
    """'1d 2h', '30m', '90s' -> seconds, or None when it isn't one"""
    text = text.strip().lower().replace(" ", "")
    parts = re.findall(r"(\d{1,6})([smhdw])", text)
    if not parts or "".join(n + u for n, u in parts) != text:
        return None
    return sum(int(n) * UNITS[u] for n, u in parts)


def pick_winners(entrants: list[int], count: int, exclude: set[int] = frozenset()) -> list[int]:
    pool = [u for u in entrants if u not in exclude]
    return _rng.sample(pool, min(count, len(pool)))


def split_answers(text: str) -> list[str]:
    """'Yes | No | Maybe' -> answers, empty and repeated ones dropped"""
    answers = []
    for a in text.split("|"):
        a = a.strip()[:55]
        if a and a not in answers:
            answers.append(a)
    return answers


def giveaway_embed(plain, gid: int, prize: str, winners: int, host_id: int, ends_at: int, result: list[int] | None = None) -> discord.Embed:
    """running (result None) or ended"""
    if result is None:
        embed = discord.Embed(title=f"🎉 {plain(prize)}", color=GOLD, description=(
            f"Press **Join** to enter!\nEnds <t:{ends_at}:R> (<t:{ends_at}:f>)\nWinners: **{winners}**\nHosted by <@{host_id}>"))
    else:
        shown = ", ".join(f"<@{u}>" for u in result) or "Nobody joined."
        embed = discord.Embed(title=f"🎉 {plain(prize)}", color=GREY, description=f"Ended <t:{ends_at}:f>\nWinner(s): {shown}\nHosted by <@{host_id}>")
    embed.set_footer(text=f"Giveaway #{gid}")
    return embed


class JoinButton(discord.ui.DynamicItem[discord.ui.Button], template=r"giveaway:(?P<id>[0-9]{1,12})"):
    def __init__(self, gid: int, disabled: bool = False) -> None:
        super().__init__(discord.ui.Button(label="Join", emoji="🎉", style=discord.ButtonStyle.success,
                                           custom_id=f"giveaway:{gid}", disabled=disabled))
        self.gid = gid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        result = await asyncio.to_thread(store.toggle_entry, self.gid, interaction.user.id)
        if result is None:
            text = "This giveaway is over."
        elif result[0]:
            text = f"🎉 You're in! ({result[1]} entries). Press again to leave."
        else:
            text = f"You left the giveaway ({result[1]} entries)."
        await interaction.response.send_message(text, ephemeral=True)


def view_for(gid: int, disabled: bool = False) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(JoinButton(gid, disabled))
    return view


async def finish(gid: int) -> str:
    """ends giveaway gid (once, even if the loop and /gend race) and announces the winners"""
    if not await asyncio.to_thread(store.end_giveaway, gid):
        return "That giveaway already ended."
    _, guild_id, channel_id, message_id, host_id, prize, winners, ends_at, _ = await asyncio.to_thread(store.giveaway, gid)
    guild = _ctx.client.get_guild(guild_id)
    entrants = await asyncio.to_thread(store.entries, gid)
    if guild is not None:  # @note only people still in the server can win
        entrants = [u for u in entrants if guild.get_member(u)]
    result = pick_winners(entrants, winners)
    channel = _ctx.client.get_channel(channel_id)
    if channel is None:
        return "Ended, but its channel is gone."
    try:
        message = await channel.fetch_message(message_id)
        await message.edit(embed=giveaway_embed(_ctx.plain, gid, prize, winners, host_id, min(ends_at, int(time.time())), result), view=view_for(gid, True))
    except discord.HTTPException:
        message = None
    text = (f"🎉 Congratulations {', '.join(f'<@{u}>' for u in result)}! You won **{_ctx.plain(prize)}**!" if result
            else f"Nobody joined the giveaway for **{_ctx.plain(prize)}**.")
    try:
        await channel.send(text, reference=message, mention_author=False, allowed_mentions=discord.AllowedMentions(users=True))
    except discord.HTTPException as e:
        print(f"[giveaway] couldn't announce #{gid}: {e}")
    return f"Giveaway #{gid} ended: {len(result)} winner(s)."


@tasks.loop(seconds=15)
async def end_due():
    try:
        due = await asyncio.to_thread(store.due_giveaways, int(time.time()))
    except Exception as e:  # noqa: BLE001 - the loop must keep running
        print(f"[giveaway] {e!r}")
        return
    for gid in due:
        try:
            await finish(gid)
        except Exception as e:  # noqa: BLE001
            print(f"[giveaway] ending #{gid}: {e!r}")


def setup(ctx: Ctx) -> None:
    global _ctx
    _ctx = ctx
    tree, plain = ctx.tree, ctx.plain
    ctx.client.add_dynamic_items(JoinButton)

    async def start_loop():
        if not end_due.is_running():
            end_due.start()
    ctx.ready.append(start_loop)

    async def own_giveaway(interaction: discord.Interaction, gid: int):
        """the giveaway, if it's in this server"""
        row = await asyncio.to_thread(store.giveaway, gid)
        if row is None or row[1] != interaction.guild.id:
            await interaction.response.send_message(f"No giveaway #{gid} here.", ephemeral=True)
            return None
        return row

    @tree.command(name="giveaway", description="Start a giveaway in this channel")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(prize="What they win", duration="How long, e.g. 30m, 2h, 1d 12h (1 minute to 30 days)", winners="How many winners")
    async def giveaway(interaction: discord.Interaction, prize: app_commands.Range[str, 1, 200], duration: app_commands.Range[str, 1, 30],
                       winners: app_commands.Range[int, 1, 20] = 1):
        seconds = parse_duration(duration)
        if seconds is None or not MIN_SECONDS <= seconds <= MAX_SECONDS:
            await interaction.response.send_message("Duration: like 30m, 2h or 1d 12h, between 1 minute and 30 days.", ephemeral=True)
            return
        ends_at = int(time.time()) + seconds
        gid = await asyncio.to_thread(store.new_giveaway, interaction.guild.id, interaction.channel.id, interaction.user.id, prize, winners, ends_at)
        message = await interaction.channel.send(embed=giveaway_embed(plain, gid, prize, winners, interaction.user.id, ends_at), view=view_for(gid))
        await asyncio.to_thread(store.set_giveaway_message, gid, message.id)
        await interaction.response.send_message(f"Giveaway #{gid} started.", ephemeral=True)

    @tree.command(name="gend", description="End a giveaway now and draw its winners")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(giveaway_id="The number in its footer (Giveaway #...)")
    async def gend(interaction: discord.Interaction, giveaway_id: int):
        if await own_giveaway(interaction, giveaway_id) is None:
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await finish(giveaway_id), ephemeral=True)

    @tree.command(name="reroll", description="Draw new winners for an ended giveaway")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(giveaway_id="The number in its footer (Giveaway #...)", winners="How many new winners")
    async def reroll(interaction: discord.Interaction, giveaway_id: int, winners: app_commands.Range[int, 1, 20] = 1):
        row = await own_giveaway(interaction, giveaway_id)
        if row is None:
            return
        if not row[8]:
            await interaction.response.send_message("It hasn't ended yet: use /gend.", ephemeral=True)
            return
        entrants = [u for u in await asyncio.to_thread(store.entries, giveaway_id) if interaction.guild.get_member(u)]
        result = pick_winners(entrants, winners)
        if not result:
            await interaction.response.send_message("Nobody to draw from.", ephemeral=True)
            return
        await interaction.response.send_message(f"🎉 New winner(s) of **{plain(row[5])}**: {', '.join(f'<@{u}>' for u in result)}!",
                                                allowed_mentions=discord.AllowedMentions(users=True))

    @tree.command(name="poll", description="Start a poll (Discord's own poll)")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(question="The question", answers="Answers separated by | (2 to 10), e.g. Yes | No | Maybe",
                           hours="How long it stays open (1 hour to 32 days)", multiple="Can people pick more than one?")
    async def poll(interaction: discord.Interaction, question: app_commands.Range[str, 1, 300], answers: app_commands.Range[str, 1, 700],
                   hours: app_commands.Range[int, 1, 768] = 24, multiple: bool = False):
        options = split_answers(answers)
        if not 2 <= len(options) <= POLL_ANSWERS_MAX:
            await interaction.response.send_message("Give 2 to 10 different answers, separated by |", ephemeral=True)
            return
        p = discord.Poll(question=question, duration=datetime.timedelta(hours=hours), multiple=multiple)
        for option in options:
            p.add_answer(text=option)
        await interaction.response.send_message(poll=p)

"""Levels from chatting: 15-25 XP per message, at most once a minute (the usual Discord level-bot numbers, MEE6 style),
level-up message, roles for reaching a level (LEVEL_ROLES), /rank, /leveltop, and /givexp /resetxp for staff."""
import asyncio
import random
import time

import discord
from discord import app_commands

from . import store
from .common import Ctx

XP_MIN, XP_MAX = 15, 25
COOLDOWN = 60             # seconds between messages that give XP, per member
DEFAULT_LEVEL_UP = "🎉 {user} reached **level {level}**!"
BAR_LENGTH = 12
TOP_SHOWN = 10


def xp_to_next(level: int) -> int:
    """XP from `level` to `level + 1` (MEE6 curve: 100, 155, 220, 295, ...)"""
    return 5 * level * level + 50 * level + 100


def level_of(xp: int) -> tuple[int, int, int]:
    """(level, XP into that level, XP the level needs)"""
    level = 0
    while xp >= xp_to_next(level):
        xp -= xp_to_next(level)
        level += 1
    return level, xp, xp_to_next(level)


def progress_bar(done: int, total: int) -> str:
    filled = min(BAR_LENGTH, max(0, done * BAR_LENGTH // max(total, 1)))
    return "🟩" * filled + "⬛" * (BAR_LENGTH - filled)


def parse_level_roles(text: str) -> dict[int, int]:
    """'5:111,10:222' -> {5: 111, 10: 222}. anything malformed skipped"""
    roles = {}
    for part in text.replace(" ", "").split(","):
        level, _, role = part.partition(":")
        if level.isdigit() and role.isdigit():
            roles[int(level)] = int(role)
    return roles


class Cooldown:
    """who got XP when (memory only: a bot restart just lets everyone earn once more)"""

    def __init__(self) -> None:
        self.last: dict[tuple[int, int], float] = {}

    def ready(self, key: tuple[int, int], now: float) -> bool:
        if now - self.last.get(key, 0) < COOLDOWN:
            return False
        self.last[key] = now
        if len(self.last) > 10000:  # @note forget people idle past the cooldown so this never grows without end
            self.last = {k: t for k, t in self.last.items() if now - t < COOLDOWN}
        return True


def setup(ctx: Ctx) -> None:
    tree, plain = ctx.tree, ctx.plain
    cooldown = Cooldown()

    async def give_level_roles(member: discord.Member, level: int) -> None:
        """every LEVEL_ROLES role at or below their level (roles are only given, never taken)"""
        wanted = [member.guild.get_role(r) for lv, r in parse_level_roles(ctx.env.get("LEVEL_ROLES", "")).items() if lv <= level]
        missing = [r for r in wanted if r and r not in member.roles]
        if missing:
            try:
                await member.add_roles(*missing, reason=f"Reached level {level}")
            except discord.HTTPException as e:
                print(f"[levels] couldn't give level role (Manage Roles, role order?): {e}")

    async def level_changed(member: discord.Member, before: int, after: int, channel) -> None:
        old, new = level_of(before)[0], level_of(after)[0]
        if new <= old:
            return
        await give_level_roles(member, new)
        text = ctx.env_text("LEVEL_UP_TEXT", DEFAULT_LEVEL_UP)
        if text.lower() == "off":
            return
        text = text.replace("{user}", member.mention).replace("{name}", plain(member.display_name)).replace("{level}", str(new))
        target = ctx.channel("CHANNEL_LEVELS") or channel
        if target is None:
            return
        try:
            await target.send(text[:2000], allowed_mentions=discord.AllowedMentions(users=[member]))
        except discord.HTTPException as e:
            print(f"[levels] couldn't send level up: {e}")

    @ctx.listen
    async def on_message(message: discord.Message):
        if message.guild is None or message.author.bot or message.webhook_id or not isinstance(message.author, discord.Member):
            return
        if message.channel.id in ctx.env_ids("NO_XP_CHANNELS"):
            return
        if not cooldown.ready((message.guild.id, message.author.id), time.monotonic()):
            return
        before, after = await asyncio.to_thread(store.add_xp, message.guild.id, message.author.id, random.randint(XP_MIN, XP_MAX))
        await level_changed(message.author, before, after, message.channel)

    @tree.command(name="rank", description="Your chat level here (or someone else's)")
    @app_commands.guild_only()
    @app_commands.describe(member="Whose (empty = yours)")
    async def rank(interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        xp, place = await asyncio.to_thread(store.xp_of, interaction.guild.id, member.id)
        level, into, needed = level_of(xp)
        embed = discord.Embed(title=f"📊 {plain(member.display_name)}", color=0x5865F2)
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(name="Level", value=str(level))
        embed.add_field(name="Rank", value=f"#{place}" if place else "Unranked")
        embed.add_field(name="Total XP", value=f"{xp:,}")
        embed.add_field(name=f"Next level: {into:,} / {needed:,} XP", value=progress_bar(into, needed), inline=False)
        await interaction.response.send_message(embed=embed)

    @tree.command(name="leveltop", description="Most active chatters of this server")
    @app_commands.guild_only()
    async def leveltop(interaction: discord.Interaction):
        rows = await asyncio.to_thread(store.top_xp, interaction.guild.id, TOP_SHOWN)
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{uid}> - level **{level_of(xp)[0]}** ({xp:,} XP)" for i, (uid, xp) in enumerate(rows)]
        embed = discord.Embed(title="🏆 Chat levels", description="\n".join(lines) or "Nobody yet: start chatting!", color=0xF1C40F)
        await interaction.response.send_message(embed=embed)

    @tree.command(name="givexp", description="Give (or take, with a minus) someone's chat XP")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(member="Who", amount="XP to add, negative to take")
    async def givexp(interaction: discord.Interaction, member: discord.Member, amount: app_commands.Range[int, -1000000, 1000000]):
        before, after = await asyncio.to_thread(store.add_xp, interaction.guild.id, member.id, amount)
        await interaction.response.send_message(
            f"**{plain(member.display_name)}**: {before:,} → {after:,} XP (level {level_of(after)[0]}).", ephemeral=True)
        await level_changed(member, before, after, interaction.channel)
        embed = discord.Embed(title="✨ XP changed", description=f"{member.mention}: {before:,} → {after:,} XP", color=0x5865F2)
        embed.add_field(name="Moderator", value=interaction.user.mention)
        await ctx.log(embed)

    @tree.command(name="resetxp", description="Set someone's chat XP back to 0 (their level roles stay)")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(member="Who")
    async def resetxp(interaction: discord.Interaction, member: discord.User):
        had = await asyncio.to_thread(store.reset_xp, interaction.guild.id, member.id)
        await interaction.response.send_message(f"Reset **{plain(str(member))}** ({had:,} XP removed).", ephemeral=True)
        embed = discord.Embed(title="✨ XP reset", description=f"{member.mention}: {had:,} → 0 XP", color=0x5865F2)
        embed.add_field(name="Moderator", value=interaction.user.mention)
        await ctx.log(embed)

"""Discord moderation: /ban /unban /kick /timeout /untimeout /purge /warn /warnings /clearwarns,
plus deleted and edited messages, all logged to CHANNEL_LOG.

Who may use a command = its Discord permission (default_permissions). Server admins can change that under
Server Settings > Integrations > the bot. Nobody can act on someone whose highest role is the same as or above theirs.
"""
import asyncio
import datetime

import discord
from discord import app_commands

from . import store
from .common import Ctx

RED, ORANGE, YELLOW, GREEN, GREY = 0xE74C3C, 0xE67E22, 0xF1C40F, 0x2ECC71, 0x95A5A6
NO_REASON = "No reason given"
WARNINGS_SHOWN = 10


def hierarchy_error(owner_id: int, moderator, target, me) -> str | None:
    """why `moderator` (through the bot `me`) can't act on `target`, or None. target without top_role = not in the server"""
    if target.id == moderator.id:
        return "You can't do that to yourself."
    if target.id == me.id:
        return "I can't do that to myself."
    if target.id == owner_id:
        return "That's the server owner."
    top = getattr(target, "top_role", None)
    if top is None:
        return None
    if moderator.id != owner_id and top >= moderator.top_role:
        return "Their highest role is the same as or above yours."
    if top >= me.top_role:
        return "Their highest role is the same as or above mine: move my role higher in Server Settings > Roles."
    return None


def audit_reason(moderator, reason: str) -> str:
    """what Discord's audit log shows"""
    return f"{moderator} ({moderator.id}): {reason}"[:512]


def mod_embed(plain, action: str, target, moderator, reason: str, color: int, extra: str = "") -> discord.Embed:
    embed = discord.Embed(title=action, color=color)
    embed.add_field(name="User", value=f"{target.mention} ({plain(str(target))}, `{target.id}`)", inline=False)
    embed.add_field(name="Moderator", value=moderator.mention)
    embed.add_field(name="Reason", value=plain(reason)[:1024])
    if extra:
        embed.add_field(name="Details", value=extra[:1024], inline=False)
    embed.timestamp = discord.utils.utcnow()
    return embed


def message_embed(plain, title: str, message, color: int, before: str | None = None) -> discord.Embed:
    """a deleted (before=None) or edited message, for the log"""
    embed = discord.Embed(title=title, color=color)
    embed.add_field(name="Author", value=f"{message.author.mention} ({plain(str(message.author))})")
    embed.add_field(name="Channel", value=message.channel.mention)
    if before is not None:
        embed.add_field(name="Before", value=plain(before)[:1024] or "(empty)", inline=False)
        embed.add_field(name="After", value=plain(message.content)[:1024] or "(empty)", inline=False)
        embed.add_field(name="Jump", value=message.jump_url, inline=False)
    else:
        embed.description = plain(message.content)[:4000] or "(no text)"
        if message.attachments:
            embed.add_field(name="Attachments", value="\n".join(plain(a.filename) for a in message.attachments)[:1024], inline=False)
    embed.set_footer(text=f"Message {message.id}")
    embed.timestamp = discord.utils.utcnow()
    return embed


async def dm(user, guild_name: str, text: str, reason: str) -> None:
    """tell them why, if their DMs are open"""
    try:
        await user.send(embed=discord.Embed(title=f"{text} {guild_name}", description=f"Reason: {reason}", color=ORANGE))
    except discord.HTTPException:
        pass


def setup(ctx: Ctx) -> None:
    tree, plain = ctx.tree, ctx.plain

    async def refuse(interaction: discord.Interaction, target) -> bool:
        """True (and told them) when they may not act on target"""
        guild = interaction.guild
        error = hierarchy_error(guild.owner_id, interaction.user, target, guild.me)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
        return error is not None

    async def finish(interaction: discord.Interaction, text: str, embed: discord.Embed) -> None:
        await interaction.response.send_message(text)
        await ctx.log(embed)

    @tree.command(name="ban", description="Ban someone from this Discord server")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.describe(user="Who (works for people who already left too)", reason="Why", delete_days="Delete their messages from the last N days")
    async def ban(interaction: discord.Interaction, user: discord.User, reason: app_commands.Range[str, 1, 400] = NO_REASON,
                  delete_days: app_commands.Range[int, 0, 7] = 0):
        target = interaction.guild.get_member(user.id) or user
        if await refuse(interaction, target):
            return
        if isinstance(target, discord.Member):
            await dm(target, interaction.guild.name, "You were banned from", reason)
        await interaction.guild.ban(user, reason=audit_reason(interaction.user, reason), delete_message_seconds=delete_days * 86400)
        await finish(interaction, f"🔨 Banned **{plain(str(user))}**.", mod_embed(plain, "🔨 Ban", user, interaction.user, reason, RED))

    @tree.command(name="unban", description="Unban someone (paste their user ID)")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.describe(user="Their user ID", reason="Why")
    async def unban(interaction: discord.Interaction, user: discord.User, reason: app_commands.Range[str, 1, 400] = NO_REASON):
        try:
            await interaction.guild.unban(user, reason=audit_reason(interaction.user, reason))
        except discord.NotFound:
            await interaction.response.send_message(f"**{plain(str(user))}** isn't banned.", ephemeral=True)
            return
        await finish(interaction, f"✅ Unbanned **{plain(str(user))}**.", mod_embed(plain, "✅ Unban", user, interaction.user, reason, GREEN))

    @tree.command(name="kick", description="Kick someone from this Discord server")
    @app_commands.guild_only()
    @app_commands.default_permissions(kick_members=True)
    @app_commands.describe(member="Who", reason="Why")
    async def kick(interaction: discord.Interaction, member: discord.Member, reason: app_commands.Range[str, 1, 400] = NO_REASON):
        if await refuse(interaction, member):
            return
        await dm(member, interaction.guild.name, "You were kicked from", reason)
        await member.kick(reason=audit_reason(interaction.user, reason))
        await finish(interaction, f"👢 Kicked **{plain(str(member))}**.", mod_embed(plain, "👢 Kick", member, interaction.user, reason, ORANGE))

    @tree.command(name="timeout", description="Mute someone for a while (they can't chat, talk or react)")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(member="Who", minutes="How long, 1 minute to 28 days (40320)", reason="Why")
    async def timeout(interaction: discord.Interaction, member: discord.Member, minutes: app_commands.Range[int, 1, 40320],
                      reason: app_commands.Range[str, 1, 400] = NO_REASON):
        if await refuse(interaction, member):
            return
        until = discord.utils.utcnow() + datetime.timedelta(minutes=minutes)
        await member.timeout(until, reason=audit_reason(interaction.user, reason))
        await dm(member, interaction.guild.name, f"You were timed out for {minutes} min in", reason)
        await finish(interaction, f"🔇 Timed out **{plain(str(member))}** until {discord.utils.format_dt(until, 'f')}.",
                     mod_embed(plain, "🔇 Timeout", member, interaction.user, reason, YELLOW, f"Until {discord.utils.format_dt(until, 'f')}"))

    @tree.command(name="untimeout", description="End someone's timeout")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(member="Who", reason="Why")
    async def untimeout(interaction: discord.Interaction, member: discord.Member, reason: app_commands.Range[str, 1, 400] = NO_REASON):
        if not member.is_timed_out():
            await interaction.response.send_message(f"**{plain(str(member))}** isn't timed out.", ephemeral=True)
            return
        if await refuse(interaction, member):
            return
        await member.timeout(None, reason=audit_reason(interaction.user, reason))
        await finish(interaction, f"🔊 Ended the timeout of **{plain(str(member))}**.", mod_embed(plain, "🔊 Timeout ended", member, interaction.user, reason, GREEN))

    @tree.command(name="purge", description="Delete recent messages in this channel")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(amount="How many (1-100)", user="Only their messages")
    async def purge(interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100], user: discord.User | None = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        taken = 0

        def pick(message: discord.Message) -> bool:
            nonlocal taken
            if taken >= amount or message.pinned or (user is not None and message.author.id != user.id):
                return False
            taken += 1
            return True

        # @note with a user filter, look further back (up to 500) to find `amount` of theirs. pinned messages are kept
        deleted = await interaction.channel.purge(limit=amount if user is None else 500, check=pick,
                                                  reason=audit_reason(interaction.user, "purge"))
        await interaction.followup.send(f"🧹 Deleted {len(deleted)} message(s).", ephemeral=True)
        extra = f"{len(deleted)} message(s) in {interaction.channel.mention}" + (f" from {user.mention}" if user else "")
        embed = discord.Embed(title="🧹 Purge", description=extra, color=GREY)
        embed.add_field(name="Moderator", value=interaction.user.mention)
        embed.timestamp = discord.utils.utcnow()
        await ctx.log(embed)

    @tree.command(name="warn", description="Warn someone (saved, see /warnings)")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(member="Who", reason="Why")
    async def warn(interaction: discord.Interaction, member: discord.Member, reason: app_commands.Range[str, 1, 400]):
        if await refuse(interaction, member):
            return
        count = await asyncio.to_thread(store.add_warn, interaction.guild.id, member.id, interaction.user.id, reason)
        await dm(member, interaction.guild.name, "You were warned in", reason)
        await finish(interaction, f"⚠️ Warned **{plain(str(member))}** (warning #{count}).",
                     mod_embed(plain, "⚠️ Warning", member, interaction.user, reason, YELLOW, f"Warning #{count}"))

    @tree.command(name="warnings", description="See someone's warnings")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(member="Who")
    async def warnings(interaction: discord.Interaction, member: discord.User):
        rows = await asyncio.to_thread(store.warnings, interaction.guild.id, member.id)
        embed = discord.Embed(title=f"⚠️ Warnings of {plain(str(member))}: {len(rows)}", color=YELLOW)
        lines = [f"`#{wid}` <t:{at}:R> by <@{mod_id}>: {plain(reason)}" for wid, mod_id, reason, at in rows[:WARNINGS_SHOWN]]
        if len(rows) > WARNINGS_SHOWN:
            lines.append(f"...and {len(rows) - WARNINGS_SHOWN} older")
        embed.description = "\n".join(lines)[:4000] or "None. 🎉"
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @tree.command(name="clearwarns", description="Remove all of someone's warnings")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(member="Who", reason="Why")
    async def clearwarns(interaction: discord.Interaction, member: discord.User, reason: app_commands.Range[str, 1, 400] = NO_REASON):
        count = await asyncio.to_thread(store.clear_warns, interaction.guild.id, member.id)
        await finish(interaction, f"🧽 Removed {count} warning(s) of **{plain(str(member))}**.",
                     mod_embed(plain, "🧽 Warnings cleared", member, interaction.user, reason, GREEN, f"{count} removed"))

    @ctx.listen
    async def on_message_delete(message: discord.Message):
        # @note only messages the bot saw (cached since it started); not bots, DMs or the log channel itself
        if message.guild is None or message.author.bot or message.channel.id == ctx.env_id("CHANNEL_LOG"):
            return
        await ctx.log(message_embed(plain, "🗑️ Message deleted", message, RED))

    @ctx.listen
    async def on_message_edit(before: discord.Message, after: discord.Message):
        if after.guild is None or after.author.bot or before.content == after.content or after.channel.id == ctx.env_id("CHANNEL_LOG"):
            return
        await ctx.log(message_embed(plain, "✏️ Message edited", after, ORANGE, before=before.content))

"""Support tickets: /ticketpanel posts an "Open ticket" button. Each ticket is a private channel only its opener and
the staff (TICKET_STAFF_ROLES) can see, one open ticket per member. Closing sends a .txt transcript to CHANNEL_LOG.
The bot needs Manage Channels."""
import asyncio
import io
import re

import discord
from discord import app_commands

from . import store
from .common import Ctx

TRANSCRIPT_MAX = 1000     # messages saved per ticket
CLOSE_DELAY = 5           # seconds between "closing" and the channel going away

_ctx: Ctx | None = None
_opening: set[tuple[int, int]] = set()  # (guild, user) being opened right now: a double click makes one ticket, not two


def ticket_name(number: int) -> str:
    return f"ticket-{number:04d}"


def transcript(lines: list[tuple[str, str, str, list[str]]]) -> str:
    """(time, author, text, attachment urls) oldest first -> plain text"""
    out = []
    for when, author, text, files in lines:
        out.append(f"[{when}] {author}: {text}")
        out.extend(f"    attachment: {url}" for url in files)
    return "\n".join(out) + "\n"


def staff_roles(guild: discord.Guild) -> list[discord.Role]:
    return [r for r in (guild.get_role(i) for i in _ctx.env_ids("TICKET_STAFF_ROLES")) if r] if _ctx else []


def is_staff(member: discord.Member) -> bool:
    return member.guild_permissions.manage_channels or any(r in member.roles for r in staff_roles(member.guild))


async def open_for(interaction: discord.Interaction) -> None:
    guild, user = interaction.guild, interaction.user
    key = (guild.id, user.id)
    if key in _opening:
        await interaction.response.send_message("Your ticket is being made...", ephemeral=True)
        return
    _opening.add(key)
    try:
        existing = await asyncio.to_thread(store.open_ticket_of, guild.id, user.id)
        if existing:
            channel = guild.get_channel(existing[1])
            if channel is not None:
                await interaction.response.send_message(f"You already have a ticket open: {channel.mention}", ephemeral=True)
                return
            await asyncio.to_thread(store.close_ticket, existing[0])  # @note its channel was deleted by hand

        await interaction.response.defer(ephemeral=True, thinking=True)
        number = await asyncio.to_thread(store.open_ticket, guild.id, user.id)
        if number is None:
            await interaction.followup.send("You already have a ticket open.", ephemeral=True)
            return
        see = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True)
        overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False), user: see,
                      guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True)}
        for role in staff_roles(guild):
            overwrites[role] = see
        category = guild.get_channel(_ctx.env_id("TICKET_CATEGORY") or 0)
        try:
            channel = await guild.create_text_channel(ticket_name(number), overwrites=overwrites,
                                                      category=category if isinstance(category, discord.CategoryChannel) else None,
                                                      topic=f"Ticket #{number} of {user} ({user.id})", reason=f"Ticket #{number}")
        except discord.HTTPException as e:
            print(f"[tickets] couldn't make a channel: {e}")
            await asyncio.to_thread(store.close_ticket, number)
            await interaction.followup.send("I couldn't make the ticket channel (I need Manage Channels). Tell the staff.", ephemeral=True)
            return
        await asyncio.to_thread(store.set_ticket_channel, number, channel.id)

        embed = discord.Embed(title=f"🎫 Ticket #{number}", color=0x3498DB, description=_ctx.env_text(
            "TICKET_TEXT", "Thanks for reaching out! Tell us what you need and a staff member will answer soon.\n"
                           "Press **Close** when you're done."))
        view = discord.ui.View(timeout=None)
        view.add_item(CloseButton())
        roles = staff_roles(guild)
        await channel.send(content=" ".join([user.mention] + [r.mention for r in roles]), embed=embed, view=view,
                           allowed_mentions=discord.AllowedMentions(users=[user], roles=roles))
        await interaction.followup.send(f"Your ticket: {channel.mention}", ephemeral=True)

        log = discord.Embed(title=f"🎫 Ticket #{number} opened", description=f"{user.mention} in {channel.mention}", color=0x3498DB)
        log.timestamp = discord.utils.utcnow()
        await _ctx.log(log)
    finally:
        _opening.discard(key)


async def close(interaction: discord.Interaction) -> None:
    channel = interaction.channel
    ticket = await asyncio.to_thread(store.ticket_in, channel.id)
    if ticket is None:
        await interaction.response.send_message("This isn't an open ticket.", ephemeral=True)
        return
    number, owner_id = ticket
    if interaction.user.id != owner_id and not is_staff(interaction.user):
        await interaction.response.send_message("Only the person who opened it or the staff can close it.", ephemeral=True)
        return
    if not await asyncio.to_thread(store.close_ticket, number):
        await interaction.response.send_message("It's already closing.", ephemeral=True)
        return
    await interaction.response.send_message(f"🔒 Closing in {CLOSE_DELAY} seconds...")

    lines = []
    async for m in channel.history(limit=TRANSCRIPT_MAX, oldest_first=True):
        text = m.content or (" | ".join(e.title or e.description or "" for e in m.embeds) if m.embeds else "")
        lines.append((m.created_at.strftime("%Y-%m-%d %H:%M"), str(m.author), text, [a.url for a in m.attachments]))
    file = discord.File(io.BytesIO(transcript(lines).encode("utf-8")), filename=f"{ticket_name(number)}.txt")
    log = discord.Embed(title=f"🔒 Ticket #{number} closed", color=0x7F8C8D)
    log.add_field(name="Opened by", value=f"<@{owner_id}>")
    log.add_field(name="Closed by", value=interaction.user.mention)
    log.add_field(name="Messages", value=str(len(lines)))
    log.timestamp = discord.utils.utcnow()
    await _ctx.log(log, file=file)

    await asyncio.sleep(CLOSE_DELAY)
    try:
        await channel.delete(reason=f"Ticket #{number} closed by {interaction.user}")
    except discord.HTTPException as e:
        print(f"[tickets] couldn't delete #{channel}: {e}")


class OpenButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:open"):
    def __init__(self) -> None:
        super().__init__(discord.ui.Button(label="Open ticket", emoji="🎫", style=discord.ButtonStyle.primary, custom_id="ticket:open"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await open_for(interaction)


class CloseButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:close"):
    def __init__(self) -> None:
        super().__init__(discord.ui.Button(label="Close", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="ticket:close"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await close(interaction)


def setup(ctx: Ctx) -> None:
    global _ctx
    _ctx = ctx
    ctx.client.add_dynamic_items(OpenButton, CloseButton)

    @ctx.tree.command(name="ticketpanel", description="Post the button people press to open a support ticket")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    @app_commands.describe(title="Panel title", text="Text above the button")
    async def ticketpanel(interaction: discord.Interaction, title: app_commands.Range[str, 1, 200] = "Need help?",
                          text: app_commands.Range[str, 1, 1000] = "Press the button below to open a private ticket with the staff."):
        view = discord.ui.View(timeout=None)
        view.add_item(OpenButton())
        await interaction.channel.send(embed=discord.Embed(title=title, description=text.replace("\\n", "\n"), color=0x3498DB), view=view)
        await interaction.response.send_message("Panel posted.", ephemeral=True)

    @ctx.tree.command(name="close", description="Close this ticket")
    @app_commands.guild_only()
    async def close_command(interaction: discord.Interaction):
        await close(interaction)

    @ctx.listen
    async def on_guild_channel_delete(channel):
        # @note a ticket channel deleted by hand: close it so its owner can open a new one
        ticket = await asyncio.to_thread(store.ticket_in, channel.id)
        if ticket:
            await asyncio.to_thread(store.close_ticket, ticket[0])

"""Welcome and goodbye messages, roles given on join (AUTOROLE), a button panel to pick roles (SELF_ROLES),
and joins/leaves in CHANNEL_LOG. Needs the Server Members intent (Developer Portal > Bot)."""
import re

import discord
from discord import app_commands

from .common import Ctx

DEFAULT_WELCOME = "Welcome to **{server}**, {user}! You're member **#{count}**."
DEFAULT_GOODBYE = "**{name}** left the server. We're now {count} members."
NEW_ACCOUNT_DAYS = 7      # joins from accounts younger than this are flagged in the log
PANEL_MAX = 25            # buttons a message can hold

_ctx: Ctx | None = None   # for the role buttons, which Discord can press long after setup


def fill(template: str, mention: str, name: str, server: str, count: int) -> str:
    """{user} {name} {server} {count}. plain replace, so a template can't reach anything else (str.format could)"""
    for key, value in (("{user}", mention), ("{name}", name), ("{server}", server), ("{count}", str(count))):
        template = template.replace(key, value)
    return template


def account_age_days(member) -> int:
    return (discord.utils.utcnow() - member.created_at).days


class RoleButton(discord.ui.DynamicItem[discord.ui.Button], template=r"selfrole:(?P<id>[0-9]{1,20})"):
    """one button of a /rolepanel: press to get the role, again to drop it. keeps working after a bot restart"""

    def __init__(self, role_id: int, label: str = "Role") -> None:
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.secondary, custom_id=f"selfrole:{role_id}"))
        self.role_id = role_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["id"]), item.label or "Role")

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        role = guild.get_role(self.role_id) if guild else None
        # @note checked again on every press: a role taken out of SELF_ROLES stops working on old panels
        if role is None or _ctx is None or self.role_id not in _ctx.env_ids("SELF_ROLES"):
            await interaction.response.send_message("That role can't be picked anymore.", ephemeral=True)
            return
        try:
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role, reason="Role panel")
                text = f"Removed **{_ctx.plain(role.name)}**."
            else:
                await interaction.user.add_roles(role, reason="Role panel")
                text = f"You now have **{_ctx.plain(role.name)}**."
        except discord.Forbidden:
            text = "I can't give that role: give me Manage Roles and move my role above it."
        await interaction.response.send_message(text, ephemeral=True)


def setup(ctx: Ctx) -> None:
    global _ctx
    _ctx = ctx
    tree, plain = ctx.tree, ctx.plain
    ctx.client.add_dynamic_items(RoleButton)

    @ctx.listen
    async def on_member_join(member: discord.Member):
        guild = member.guild
        roles = [r for r in (guild.get_role(i) for i in ctx.env_ids("AUTOROLE")) if r]
        if roles:
            try:
                await member.add_roles(*roles, reason="Autorole")
            except discord.HTTPException as e:
                print(f"[welcome] autorole failed (Manage Roles, role order?): {e}")

        channel = ctx.channel("CHANNEL_WELCOME")
        if channel is not None:
            text = fill(ctx.env_text("WELCOME_TEXT", DEFAULT_WELCOME), member.mention, plain(member.display_name), plain(guild.name), guild.member_count or 0)
            embed = discord.Embed(description=text[:4000], color=0x2ECC71)
            embed.set_author(name=f"👋 {member.display_name}", icon_url=member.display_avatar.url)
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.timestamp = discord.utils.utcnow()
            try:  # @note the mention outside the embed is what pings them; only they get pinged
                await channel.send(content=member.mention, embed=embed, allowed_mentions=discord.AllowedMentions(users=[member]))
            except discord.HTTPException as e:
                print(f"[welcome] couldn't send: {e}")

        age = account_age_days(member)
        embed = discord.Embed(title="📥 Member joined", description=f"{member.mention} ({plain(str(member))}, `{member.id}`)", color=0x2ECC71)
        embed.add_field(name="Account created", value=discord.utils.format_dt(member.created_at, "R") + (" ⚠️ new account" if age < NEW_ACCOUNT_DAYS else ""))
        embed.add_field(name="Members", value=str(guild.member_count or 0))
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await ctx.log(embed)

    @ctx.listen
    async def on_member_remove(member: discord.Member):
        guild = member.guild
        goodbye = ctx.env_text("GOODBYE_TEXT", DEFAULT_GOODBYE)
        channel = ctx.channel("CHANNEL_WELCOME")
        if channel is not None and goodbye.lower() != "off":
            text = fill(goodbye, plain(member.display_name), plain(member.display_name), plain(guild.name), guild.member_count or 0)
            try:
                await channel.send(embed=discord.Embed(description=text[:4000], color=0x7F8C8D))
            except discord.HTTPException as e:
                print(f"[welcome] couldn't send goodbye: {e}")

        roles = [r.mention for r in member.roles if not r.is_default()]
        embed = discord.Embed(title="📤 Member left", description=f"{member.mention} ({plain(str(member))}, `{member.id}`)", color=0x7F8C8D)
        if member.joined_at:
            embed.add_field(name="Joined", value=discord.utils.format_dt(member.joined_at, "R"))
        embed.add_field(name="Roles", value=" ".join(roles)[:1024] or "None", inline=False)
        embed.timestamp = discord.utils.utcnow()
        await ctx.log(embed)

    @tree.command(name="rolepanel", description="Post buttons people can press to pick roles (the roles in SELF_ROLES)")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.describe(title="Panel title", text="Text above the buttons")
    async def rolepanel(interaction: discord.Interaction, title: app_commands.Range[str, 1, 200] = "Pick your roles",
                        text: app_commands.Range[str, 1, 1000] = "Press a button to get that role. Press it again to remove it."):
        roles = [r for r in (interaction.guild.get_role(i) for i in ctx.env_ids("SELF_ROLES")) if r][:PANEL_MAX]
        if not roles:
            await interaction.response.send_message("No roles to show: put role IDs in SELF_ROLES in .env (comma separated) and restart the bot.", ephemeral=True)
            return
        view = discord.ui.View(timeout=None)
        for role in roles:
            view.add_item(RoleButton(role.id, role.name))
        embed = discord.Embed(title=title, description=text.replace("\\n", "\n"), color=0x3498DB)
        await interaction.channel.send(embed=embed, view=view)
        await interaction.response.send_message("Panel posted.", ephemeral=True)

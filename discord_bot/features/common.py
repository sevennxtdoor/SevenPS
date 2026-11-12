"""What bot.py hands to every feature.

@note features never import bot.py: started as `python bot.py` it is __main__, and importing `bot` again would build a second client.
"""
from dataclasses import dataclass, field
from typing import Callable

import discord
from discord import app_commands


@dataclass
class Ctx:
    client: discord.Client
    tree: app_commands.CommandTree
    env: dict                      # bot.ENV itself (same dict), so later changes and test patches are seen
    plain: Callable[[str], str]    # bot.plain: markdown and @mentions made harmless
    listeners: dict = field(default_factory=dict)  # event name -> handlers, wired to the client by bot.py
    ready: list = field(default_factory=list)      # coroutines bot.py's on_ready awaits (start loops here)

    def env_id(self, key: str) -> int | None:
        value = self.env.get(key, "").strip()
        return int(value) if value.isdigit() else None

    def env_ids(self, key: str) -> list[int]:
        """comma separated ids, anything else skipped"""
        return [int(v) for v in self.env.get(key, "").replace(" ", "").split(",") if v.isdigit()]

    def env_text(self, key: str, default: str) -> str:
        """one .env line, \\n starts a new line"""
        return self.env.get(key, "").replace("\\n", "\n").strip() or default

    def listen(self, handler):
        """decorator: run this on the event named like the function (on_member_join, ...). several features may listen to one event"""
        self.listeners.setdefault(handler.__name__, []).append(handler)
        return handler

    def channel(self, key: str):
        channel_id = self.env_id(key)
        return self.client.get_channel(channel_id) if channel_id else None

    async def log(self, embed: discord.Embed, file: discord.File | None = None) -> None:
        """to CHANNEL_LOG; nothing if it isn't set"""
        channel = self.channel("CHANNEL_LOG")
        if channel is None:
            return
        try:
            await channel.send(embed=embed, file=file) if file else await channel.send(embed=embed)
        except discord.HTTPException as e:
            print(f"[log] couldn't send: {e}")

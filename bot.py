from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, timezone
from pathlib import Path
from typing import Iterator

import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands

logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("inf_nickname_bot")

DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
DATABASE_PATH = DATA_DIR / "settings.sqlite3"
BOT_OWNER_ID = 318982409523691520


@contextmanager
def connect_database() -> Iterator[sqlite3.Connection]:
    database = sqlite3.connect(DATABASE_PATH)
    try:
        yield database
        database.commit()
    except Exception:
        database.rollback()
        raise
    finally:
        database.close()


def initialize_database() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect_database() as database:
        database.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_settings (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1
            )
            """
        )


def enable_guild(guild_id: int) -> None:
    with connect_database() as database:
        database.execute(
            """
            INSERT OR IGNORE INTO guild_settings (guild_id)
            VALUES (?)
            """,
            (guild_id,),
        )


def monospace_upper(text: str) -> str:
    """Return uppercase text with ASCII letters and digits in monospace Unicode."""
    formatted: list[str] = []
    for character in text.upper():
        if "A" <= character <= "Z":
            formatted.append(chr(0x1D670 + ord(character) - ord("A")))
        elif "0" <= character <= "9":
            formatted.append(chr(0x1D7F6 + ord(character) - ord("0")))
        else:
            formatted.append(character)
    return "".join(formatted)


def make_nickname(username: str) -> str:
    prefix = monospace_upper("INF ")
    name = monospace_upper(username.strip()) or monospace_upper("MEMBER")
    return (prefix + name)[:32]


def make_member_nickname(member: discord.Member) -> str:
    return make_nickname(member.global_name or member.name)


def member_joined_on_utc_date(member: discord.Member, joined_date: date) -> bool:
    if member.joined_at is None:
        return False
    return member.joined_at.astimezone(timezone.utc).date() == joined_date


class NicknameBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
        )
        self._web_runner: web.AppRunner | None = None

    async def setup_hook(self) -> None:
        initialize_database()

        synced = await self.tree.sync()
        log.info("Synced %s application commands.", len(synced))
        await self._start_health_server()

    async def _start_health_server(self) -> None:
        application = web.Application()

        async def health(_: web.Request) -> web.Response:
            return web.json_response(
                {"status": "ok", "bot_ready": self.is_ready()}
            )

        application.router.add_get("/", health)
        application.router.add_get("/healthz", health)
        self._web_runner = web.AppRunner(application)
        await self._web_runner.setup()
        port = int(os.getenv("PORT", "8080"))
        site = web.TCPSite(self._web_runner, "0.0.0.0", port)
        await site.start()
        log.info("Health web service listening on port %s.", port)

    async def close(self) -> None:
        if self._web_runner is not None:
            await self._web_runner.cleanup()
            self._web_runner = None
        await super().close()

    def is_guild_enabled(self, guild_id: int) -> bool:
        with connect_database() as database:
            row = database.execute(
                "SELECT enabled FROM guild_settings WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()
        return row is not None and bool(row[0])

bot = NicknameBot()


@bot.event
async def on_ready() -> None:
    for guild in bot.guilds:
        enable_guild(guild.id)
    log.info(
        "Automatic nickname formatting active in %s server(s).",
        len(bot.guilds),
    )


@bot.event
async def on_guild_join(guild: discord.Guild) -> None:
    enable_guild(guild.id)
    log.info("Automatic nickname formatting enabled for server %s.", guild.id)


@bot.event
async def on_member_join(member: discord.Member) -> None:
    if not bot.is_guild_enabled(member.guild.id):
        return

    me = member.guild.me
    if me is None or not me.guild_permissions.manage_nicknames:
        log.error(
            "Cannot set nickname in guild %s: Manage Nicknames permission is missing.",
            member.guild.id,
        )
        return

    if me.top_role <= member.top_role:
        log.error(
            "Cannot set nickname for member %s in guild %s: bot role must be "
            "above the member's highest role.",
            member.id,
            member.guild.id,
        )
        return

    try:
        await member.edit(
            nick=make_member_nickname(member),
            reason="Automatic nickname formatting",
        )
    except discord.Forbidden:
        log.exception(
            "Discord denied nickname update for member %s in guild %s.",
            member.id,
            member.guild.id,
        )
    except discord.HTTPException:
        log.exception(
            "Discord HTTP error while updating nickname for member %s in guild %s.",
            member.id,
            member.guild.id,
        )


class JoinDateKickConfirmation(discord.ui.View):
    def __init__(
        self,
        guild: discord.Guild,
        joined_date: date,
        members: list[discord.Member],
    ) -> None:
        super().__init__(timeout=120)
        self.guild = guild
        self.joined_date = joined_date
        self.members = members
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != BOT_OWNER_ID:
            await interaction.response.send_message(
                "Only the bot owner can confirm this action.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Confirm kick", style=discord.ButtonStyle.danger)
    async def confirm_kick(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ) -> None:
        await interaction.response.edit_message(
            content=f"Kicking members who joined on {self.joined_date.isoformat()}...",
            view=None,
        )

        kicked = 0
        skipped = 0
        failed = 0
        for member in self.members:
            try:
                await member.kick(
                    reason=(
                        f"Bulk removal by bot owner for join date "
                        f"{self.joined_date.isoformat()} (UTC)"
                    )
                )
            except discord.NotFound:
                skipped += 1
            except discord.Forbidden:
                failed += 1
                log.warning(
                    "Discord denied kicking member %s from guild %s.",
                    member.id,
                    self.guild.id,
                    exc_info=True,
                )
            except discord.HTTPException:
                failed += 1
                log.exception(
                    "Discord HTTP error while kicking member %s from guild %s.",
                    member.id,
                    self.guild.id,
                )
            else:
                kicked += 1

        await interaction.edit_original_response(
            content=(
                f"Finished for {self.joined_date.isoformat()} (UTC): "
                f"{kicked} kicked, {skipped} already left, {failed} failed."
            ),
            view=None,
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel_kick(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ) -> None:
        await interaction.response.edit_message(
            content="Bulk kick cancelled.",
            view=None,
        )
        self.stop()

    async def on_timeout(self) -> None:
        if self.message is None:
            return
        for item in self.children:
            item.disabled = True
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            log.exception("Could not disable the expired join-date confirmation.")


@bot.tree.command(
    name="kick_members_by_join_date",
    description="Review and kick members who joined on a chosen UTC date.",
)
@app_commands.guild_only()
@app_commands.describe(join_date="UTC date in YYYY-MM-DD format")
async def kick_members_by_join_date(
    interaction: discord.Interaction,
    join_date: str,
) -> None:
    if interaction.user.id != BOT_OWNER_ID:
        await interaction.response.send_message(
            "Only the bot owner can use this command.",
            ephemeral=True,
        )
        return

    try:
        parsed_date = date.fromisoformat(join_date)
    except ValueError:
        await interaction.response.send_message(
            "Invalid date. Use YYYY-MM-DD, for example 2026-12-15.",
            ephemeral=True,
        )
        return
    if parsed_date.isoformat() != join_date:
        await interaction.response.send_message(
            "Invalid date. Use YYYY-MM-DD, for example 2026-12-15.",
            ephemeral=True,
        )
        return

    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message(
            "This command can only be used in a server.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        members = [
            member
            async for member in guild.fetch_members(limit=None)
            if member.id != guild.owner_id
            and member_joined_on_utc_date(member, parsed_date)
        ]
    except discord.Forbidden:
        log.exception("Discord denied fetching members from guild %s.", guild.id)
        await interaction.followup.send(
            "I couldn't list this server's members. Check that the Server Members "
            "Intent is enabled and the bot can access members.",
            ephemeral=True,
        )
        return
    except discord.HTTPException:
        log.exception("Discord HTTP error while listing guild %s members.", guild.id)
        await interaction.followup.send(
            "Discord returned an error while listing members. No one was kicked.",
            ephemeral=True,
        )
        return

    if not members:
        await interaction.followup.send(
            f"No kickable members were found for {join_date} (UTC).",
            ephemeral=True,
        )
        return

    view = JoinDateKickConfirmation(guild, parsed_date, members)
    view.message = await interaction.followup.send(
        content=(
            f"Found **{len(members)}** member(s) who joined on **{join_date} UTC**. "
            "This includes bot accounts; the server owner is excluded. "
            "Confirm to kick them."
        ),
        view=view,
        ephemeral=True,
        wait=True,
    )


def main() -> None:
    token = os.getenv("TOKEN")
    if not token:
        raise RuntimeError(
            "Missing TOKEN. Add your Discord bot token to the host's secret environment variables."
        )
    bot.run(token, log_handler=None)


if __name__ == "__main__":
    main()

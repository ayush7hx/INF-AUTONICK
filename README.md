# INF Nickname Bot

When a member joins a configured server, the bot sets their server nickname to
`INF NAME`, uppercased and rendered with Unicode monospace-style letters.
For example, `Ayush Sharma` becomes `𝙸𝙽𝙵 𝙰𝚈𝚄𝚂𝙷 𝚂𝙷𝙰𝚁𝙼𝙰`.
The name comes from the member's Discord profile display name; if they have
not set one, the bot falls back to their Discord username. A server nickname
is not used as the source.

The nickname is truncated to Discord's 32-character limit. Automatic nickname
formatting is enabled for every server when the bot starts and for any server
it joins later. It applies to members who join after the bot is present;
existing members' nicknames are not changed. No command is needed; the bot
silently enables formatting once per server and then updates joining members.

## Discord setup

1. In the Discord Developer Portal, enable **Server Members Intent** for the bot.
2. Invite the bot with **Manage Nicknames** and **Kick Members** permissions.
3. Move the bot's highest role above the members whose nicknames it should set.
The bot automatically enables nickname formatting in each server it is in.
There is no setup command to run.

## Removing members by join date

The bot owner can use `/kick_members_by_join_date` with a date in `YYYY-MM-DD`
format (for example, `2026-12-15`). The command lists current members whose
Discord join timestamp falls on that UTC date, then asks for confirmation before
kicking them. Bot accounts are included; the server owner is excluded because
Discord does not allow them to be kicked. Members the bot cannot kick because
of role hierarchy or permissions are reported as failures.

The command requires the **Server Members Intent** to be enabled in the
Developer Portal, as well as the **Kick Members** permission and a bot role
above the targeted members. Only the configured bot owner ID in `bot.py` can
run or confirm the command.

## Deploy on Render

Deploy this folder as a Render Blueprint. The included `render.yaml` sets:

- Build command: `pip install -r requirements.txt`
- Start command: `python bot.py`
- Python 3.11.11 and `/healthz` health check

Add only one required secret in Render: `TOKEN`, the Discord bot token. Render
provides `PORT`; no other environment variables or API keys are required.

The settings database is stored in `data/settings.sqlite3`. The bot
automatically enables each connected server on startup, so the settings do not
need to survive service restarts or redeploys.

## Run locally

Install dependencies with `pip install -r requirements.txt`, set `TOKEN`, then
run `python bot.py`.

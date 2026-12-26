# The Farmers Oak bot

The Discord bot for The Farmers Oak, a Roblox country pub. It handles table bookings
(synced with the booking laptop in game), HR, moderation, support tickets, server security, Roblox
verification and staff documents, with a web dashboard for Landlords.

Type `/cmds` in Discord for a menu of every command, sorted into sections.

## Running it

You need Python 3.10 or newer.

```
pip install -r requirements.txt
python bot.py
```

Secrets go in a `.env` file next to `bot.py`, and everything else in `config.json` (see below).
Never commit `.env`. It holds the bot token and the Roblox key.

In the Discord developer portal, under **Bot**, turn on these intents:

- **Server Members**, or the bot won't start.
- **Message Content**, or link, invite and word filters don't work and ticket transcripts are blank.

The bot needs these permissions: Manage Channels, Manage Roles, Manage Messages, Manage Nicknames, Kick Members,
Ban Members, Timeout Members, View Audit Log and Mention Everyone. Put its role **above** every role it should
be able to give or take away.

## Settings

**`.env` is for secrets only.** Copy `.env.example` to `.env` and fill it in:

| Secret | What it's for |
|---|---|
| `DISCORD_TOKEN` | The bot token. Needed. |
| `ROBLOX_API_KEY` | Bookings, group ranks, game bans, activity and loyalty |
| `BLOXLINK_API_KEY` | Verifying people through Bloxlink |
| `PORTAL_BOT_KEY` | Only if the website uses a different Roblox key |

**`config.json` is for everything else**: roles, channels, tickets, security and so on. Change it on the
dashboard, or by hand and then restart.

- **Already have a full `.env`?** Just start the bot. It makes `config.json` with your old settings in it, and
  from then on ignores everything in `.env` except the secrets, so you can delete the rest.
- **Starting fresh?** Copy `config.example.json` to `config.json` and set `GUILD_ID` to your server's ID.
  Without it, commands go global and can take up to an hour to appear.

`config.json` is on GitHub, which is public, so never put a key or token in it. The dashboard saves to the copy on your
host, so don't upload this one over it when you update the bot, or you'll undo changes made there. If it has a typo the bot stops
and says which line. Every setting is described in `schema.py`.

`/system status` tells you if any of these are missing.

### Roles

Every command checks the same roles, set in `config.json` or on the dashboard. Each one can be several roles. Higher ranks can do everything below them:

| Rank | Can use |
|---|---|
| Landlords | Everything, and the dashboard (which only they and the server owner can open) |
| Server admins | Everything except the dashboard (anyone with the Administrator permission) |
| Management | Promotions, infractions, shift announcements, approving leave, reviewing suggestions, posting documents, plus everything below |
| Moderators | Warnings, timeouts, kicks, bans, game bans and mod logs, plus everything below |
| Staff | Booking lists and cancelling any booking, leave requests |

The rules live in `perms.py`. A new command just adds `@perms.staff_only()`, `@perms.mod_only()`,
`@perms.management_only()` or `@perms.landlord_only()` above it.

### Switching parts of the bot off

List file names from `commands/` (without `.py`) in `DISABLED_MODULES` and restart.
Their commands disappear from Discord. Remove them from the list to bring them back.

```
"DISABLED_MODULES": ["loyalty", "activity"]
```

## What's in it

Each file in `commands/` is one part of the bot. `bot.py` loads them all when it starts,
so to add a feature you just drop a new file in there.

| File | What it does |
|---|---|
| `bookings.py` | Table bookings, shared with the laptop in game |
| `suggestions.py` | `/suggest`, with voting and Management reviews |
| `leave.py` | Leave of absence requests |
| `shifts.py` | Shift announcements: scheduled, starting, finished and cancelled |
| `hr.py` | Promotions, infractions with appeals, staff profiles, Roblox group ranking |
| `activity.py` | Staff activity from the game: stats per person, per rank and for everyone, with charts and a Google Sheet |
| `portalsync.py` | Links HR with the staff portal on the website |
| `gameban.py` | Banning people from the Roblox game |
| `moderation.py` | Warnings, timeouts, kicks, bans, case numbers and mod logs |
| `tickets.py` | Support tickets, with transcripts |
| `security.py` | Spam, link and invite filters, raids, rogue staff accounts, channel locks |
| `verify.py` | Linking Roblox accounts, through Bloxlink or without it |
| `dashboard.py` | The web dashboard for Landlords (its pages are in `web/`) |
| `documents.py` | The embed with links to the staff handbook and pub documents |
| `system.py` | `/system ping` and `/system status` |
| `cmds.py` | The `/cmds` menu |

Outside `commands/` there are a few small shared files: `perms.py` (who's staff, a moderator or
Management), `jsonfile.py` (saving data safely), `dates.py` (reading dates, times and durations people type),
`roblox.py` (talking to Roblox), `links.py` (whose Roblox account is whose), `settings.py` and `schema.py` (settings) and `style.py` (how embeds look: the colours, titles and footers every
part of the bot shares). New embeds should come from `style.embed(...)` so they match the rest.

### Dashboard

Type `/dashboard` in Discord to get a private sign-in link. Only Landlords and the server owner can. The link
works once and lasts 5 minutes, and you stay signed in for 8 hours or until the bot restarts. Taking the Landlord
role off someone locks them out straight away.

The bot hosts it itself and prints the address in your host's console when it starts:

```
Dashboard: http://203.0.113.7:8080
Sign in by typing /dashboard in Discord (Landlords only)
```

- **First time:** until a Landlord role is set, only the server owner can get in. Pick the role under **Roles**.
- **Port:** it uses the port your host gives the bot (`SERVER_PORT`), or 8080. If it can't be reached, set
  `DASHBOARD_PORT` in `config.json` to a port your host has opened for you.
- **Address:** if the console shows the wrong one, set `DASHBOARD_URL`. The bot looks its IP up with ipify.org
  when the host doesn't say.
- Tickets, security, verification and role changes apply straight away. Other settings say they need a restart,
  and there's a button for that on **Overview**.
- Sign-ins and changes are posted in the moderation log.

**https.** The dashboard is at https://dash.thefarmersoak.co.uk, through Cloudflare, and `DASHBOARD_URL` is set to that.
In Cloudflare it needs a proxied DNS record `dash` with the host's IP, an Origin Rule rewriting the destination port to the
bot's port, and a Configuration Rule setting SSL to Flexible, both only for that hostname. If the host changes the bot's IP
or port, update those. Don't use the plain `http://` IP address on wifi you don't trust: others could read it.

### Tickets

1. Set the types, questions, who handles each and the transcript channel on the dashboard under **Ticket settings**.
2. Run `/ticket panel` in the channel where people should open tickets, or post it from the dashboard.

Opening one makes a private channel for the member and the staff who handle that type. Management and Landlords
see every ticket. Closing it saves a transcript (with pictures), posts it in the log channel, DMs the member with a
rating to fill in, and deletes the channel. If the transcript can't be saved, the ticket stays open.

| Command | Who | What it does |
|---|---|---|
| `/ticket panel` | Management | Post the panel. You only need to once: it updates itself when settings change |
| `/ticket status` | Management | Show green (open), amber (busy) or red (closed) on the panel. Red stops new tickets |
| `/ticket new` | anyone | Open a ticket without the panel |
| `/ticket close` | staff, or whoever opened it | Close it. Staff can pick a ready-made reason or write their own |
| `/ticket closerequest` | staff | Ask the member if it can be closed, with a suggested reason |
| `/ticket claim` | staff | Say you're dealing with it. Again hands it back |
| `/ticket add`, `/ticket remove` | staff | Let someone in, or take them out |
| `/ticket transfer`, `/ticket rename` | staff | Change its type, or rename it |
| `/tags` | staff | Post a saved reply, like `greeting` or `more info` |
| `/ticket list` | staff | Open tickets you handle |
| `/ticket block`, `/ticket unblock` | moderators | Stop someone opening tickets |

### Security

**It starts in test mode, where it only reports what it would have done. Nothing is protected until you turn
test mode off** on the dashboard under **Security**. Leave your old security bot in until then.

| Watches for | What it does |
|---|---|
| Spam and mass mentions | Deletes the messages and times them out for 10 minutes, with a case number |
| Invites to other servers, links, blocked words | Deletes the message. Links and words are off until you set them up |
| Raids (8 joins in 15 seconds) | Kicks them and everyone who joins in the next 10 minutes |
| New accounts | Kicks accounts younger than you choose. Off to start with |
| Rogue staff (5 bans, kicks or deletions in 30 seconds) | Takes their roles off, or kicks it if it's a bot |
| Bots added by anyone but a Landlord | Kicks the bot |

Moderators and up skip the message filters, and nothing is filtered in tickets or ticket categories. The server owner skips everything. The bot can only take roles off people
**below its own role**, so keep it near the top. If another bot does a lot of banning or deleting, add its role to
**Never act on**. It doesn't put deleted channels or roles back.

Moderators also get `/security status`, `raidmode`, `lock`, `unlock` and `purge`.

### Verification

Members press **Verify** on the panel or use `/verify`. They get the verified role, their Roblox name as a nickname, and
any group rank roles (see Role sync). Doing it again updates them. `/whois` looks someone up either way round.

**How people verify** on the dashboard picks one of two ways:

- **Through Bloxlink** (the default): the bot asks Bloxlink who they are. Keep Bloxlink in the server and
  `BLOXLINK_API_KEY` in `.env`. Anyone new to Bloxlink is sent to its website first.
- **Words in their Roblox About:** no Bloxlink needed. They prove it's them by adding six words to their About.

To stop using Bloxlink later: run `/verification import` to copy everyone's link while it's still in the server, switch to
the second way, then remove Bloxlink and its key.

### Suggestions

Anyone can run `/suggest`. It opens a short form, then posts the idea in `SUGGESTIONS_CHANNEL_ID`
with **For** and **Against** buttons and a thread to talk about it. Clicking your vote again takes
it back. People can suggest once every 5 minutes.

Management uses `/suggestion review` with the number off the post to mark it approved, denied,
or being looked at, with an optional note. The person who suggested it gets a DM, and once it's
approved or denied the voting closes.

### Leave of absence

1. Staff run `/loa request` and fill in their first and last day away and why (up to 90 days).
2. It's posted in `LOA_CHANNEL_ID` with **Approve** and **Deny** buttons that only Management can use.
   Denying asks for an optional reason.
3. The staff member gets a DM either way.
4. If `LOA_ROLE_ID` is set, they get that role on the day their leave starts and it comes off by
   itself when it's over.

`/loa end` brings someone back early (or cancels a request), and `/loa list` shows who's away now
and who's off soon.

### Shift announcements

Management only. Each one posts your announcement as an embed with the server logo and today's date.

| Command | Posts |
|---|---|
| `/shift schedule <date> <time>` | **Scheduled Shift**, with an **I'll be there** button and a live count of who's coming |
| `/shift start` | **Shift Announcement**, the shift is on now |
| `/shift end` | **Shift Concluded** |
| `/shift cancel [reason]` | **Shift Cancelled** |

- Times are UK time. The scheduled post also shows each person the time where they are.
- The scheduled post links the table reservations channel (`RESERVATIONS_CHANNEL_ID`).
- `schedule` and `start` ping @everyone. Add `ping:False` to post without the ping.
- If there's a scheduled shift today, `start`, `end` and `cancel` update its post too.
  `cancel` also mentions everyone who said they were coming.
- Posts go in `SHIFT_CHANNEL_ID`, or the channel you're in if it isn't set.
  The bot needs **Mention Everyone** there to ping @everyone.

### HR

**Promotions and Roblox ranks** (Management):

- `/staff promote <member> <role> <reason>` gives them the role. Add `remove:` to take their old rank
  off at the same time, and `roblox_rank:` to change their Roblox group rank too. It DMs them, logs it
  in `HR_LOG_CHANNEL_ID` and announces it in `PROMOTIONS_CHANNEL_ID` if that's set.
- `/staff robloxsetrank <member> <rank> <reason>` changes only their Roblox group rank, without
  touching Discord roles: for fixing a rank, or moving someone down. It's logged in `HR_LOG_CHANNEL_ID`.
- You can't use either on yourself, anyone at or above your rank, or give a role above your own.

**Infractions** (Management):

- `/infraction give <member> <type> <reason>`: a warning, strike, demotion or termination, with a case number.
  The staff member gets a DM with an **Appeal** button.
- Appeals go to `HR_LOG_CHANNEL_ID` with **Accept** and **Deny** buttons. Accepting removes the infraction.
- `/infraction revoke <case> <reason>` removes one, and `/infraction view <case>` looks one up.
- A termination removes the member's linked Roblox account from the group when `ROBLOX_GROUP_ID`,
  `ROBLOX_API_KEY` and their Roblox account link are available. It does not remove Discord roles;
  handle those separately. Other infractions don't change roles: take roles off by hand, and use
  `/staff robloxsetrank` for their Roblox rank.

**Profiles:** `/staff profile [member]` shows their rank, roles, when they joined, their Roblox account,
whether they're on leave, and their recent promotions. Infractions only show to Management and to
the person themselves.

**Roblox group ranking:**

1. Set `ROBLOX_GROUP_ID` in `config.json`.
2. Give the Roblox API key `group:read` and `group:write`. Whoever owns the key has to outrank
   the roles the bot hands out.
3. The bot knows each staff member's Roblox account once they've used `/verify`. For anyone who hasn't,
   link them by hand with `/staff roblox <member> <username>`. A hand-made link wins.
4. When promoting, pick their new rank from the `roblox_rank` list, or set it on its own with
   `/staff robloxsetrank`.

`/staff profile` shows their Roblox account too, marked "(verified)" when they proved it themselves.

### Website staff portal

When Management logs or revokes an action on the website, the bot DMs the staff member and posts it in
`HR_LOG_CHANNEL_ID` (or `PORTAL_LOG_CHANNEL_ID` if you set one). Infractions and promotions
given in Discord go on the portal too. Moderation commands (`/mod warn`, `/mod kick`...) and leave don't.

There's nothing to set up if the website and the bot use the same `ROBLOX_API_KEY`. If they don't, put the same
long random key in `PORTAL_BOT_KEY` in Cloudflare Pages and in the bot's `.env`.

The bot needs to know each person's Roblox account (`/verify` or `/staff roblox`), and they need to be in the
portal's staff directory. If the website is down, the bot keeps trying until it's back.

### Game bans

Moderators and up can ban people from the Roblox game with Roblox's own ban system, the same one
as banning someone from your experience in Creator Hub. The ban covers every place in the game.

- `/gameban ban <username> <reason>` bans permanently. Add `duration:` (like `1d`, `12h`, `2w`) for a
  temporary ban, and `message:` to change what they see when they try to join.
- Their alt accounts are banned too, unless you set `include_alts:False`.
- `/gameban unban <username> <reason>` lifts a ban, and `/gameban check <username>` shows whether someone is banned.
- Every ban and unban is posted in `MOD_LOG_CHANNEL_ID`.
- The Roblox API key needs `universe.user-restriction:read` and `universe.user-restriction:write`.

### `/system status`

Staff can check the bot's latency, how long it's been up, which parts are running or switched off,
and whether anything's missing in your settings. It also spots role and channel IDs that don't exist in
the server, which is the usual reason a feature quietly isn't working.

### Moderation

Everything is under `/mod`. Moderators, Management and server admins can use these.

| Command | What it does |
|---|---|
| `/mod warn`, `/mod timeout`, `/mod kick`, `/mod ban` | DM the user (if their DMs are open), give the action a case number and post it in the mod log channel |
| `/mod untimeout`, `/mod unban` | undo a timeout or a ban, with a case number |
| `/mod warnings`, `/mod removewarning`, `/mod clearwarnings` | see someone's warnings, remove one, or remove them all |
| `/mod history` | everything on a user |
| `/mod case` | look up one case |

## Staff activity

`ServerScriptService.ActivityTracker` in the game records staff while they're **both** Roblox group
rank 30 or higher **and** on the Staff team (time off the team doesn't count): how long they're on the team, how long they're on duty (`:onduty` / `:offduty`), how many shifts and
sessions, day by day and hour by hour (UK time). It saves to the data store `FarmersOakActivity_v1`,
and keeps a log of every join, leave and duty change in `FarmersOakActivityLog_v1`. The bot reads both
with the same `ROBLOX_API_KEY` as bookings (it needs **List**, **Read** and **Delete** on data stores).

Every command is for staff and draws a chart. `period` can be today, 7, 30 or 90 days, or all time.

| Command | What it shows |
|---|---|
| `/activity profile [member] [roblox] [period]` | One person (you, if left blank): time in game and on duty, shifts, sessions, average session, days active, all time totals, usual time on, with hours per day |
| `/activity overview [period]` | Everyone together: totals, staff active, averages, busiest day, weekday and hour, top 5, who's on now, with hours per day and busiest times |
| `/activity ranks [period]` | Every group rank side by side: members, how many were active, hours, duty, shifts, average each, most active |
| `/activity rank <rank> [period]` | Everyone on one rank |
| `/activity leaderboard [period] [measure]` | Top 15 by time in game, time on duty or shifts |
| `/activity heatmap [period] [member] [roblox]` | When staff are on, by weekday and hour |
| `/activity live` | Staff in game right now: on duty, on the Staff team but off duty, or not on the team (not counted) |
| `/activity inactive [days]` | Staff not in game for a while (7 days by default) |
| `/activity sheet` | Management: the Google Sheet link, and update it now |

For Discord members the bot finds their Roblox account from `/verify` (or a link Management made in HR).
Every Monday at 09:00 the week's overview and ranks go to `ACTIVITY_CHANNEL_ID`, and with
`ACTIVITY_LOG_CHANNEL_ID` set every join, leave and duty change is posted as it happens.

### The Google Sheet

The sheet updates as things happen: the game sends each change within a few seconds, the bot checks every
10 seconds, adds new entries to the Log tab and rewrites the summary tabs straight away (at most every
30 seconds, and every 5 minutes anyway so hours keep counting up). The sheet gets four tabs:

- **Log**: every time someone joins or leaves the Staff team or goes on or off duty, with the time, rank and how long the session or shift lasted
- **Staff**: one row per person: rank, first and last seen, hours, duty and shifts for 7 days, 30 days and all time
- **Daily**: one row per day: hours in game, hours on duty, staff on, shifts and sessions
- **Ranks**: one row per rank for the last 7 days

To set it up:

1. In [Google Cloud Console](https://console.cloud.google.com/) make a project, and turn on the **Google Sheets API**.
2. Under IAM & Admin > Service Accounts, make a service account, then Keys > Add key > JSON. Save the file next to
   `bot.py` as `google-service-account.json` (it's in `.gitignore`; never share it).
3. Make a Google Sheet and share it with the service account's email (in the JSON file, `client_email`) as an **Editor**.
4. Put the sheet's ID (the long part of its link between `/d/` and `/edit`) in `config.json` as `ACTIVITY_SHEET_ID` (and the file's name as `GOOGLE_SERVICE_ACCOUNT_FILE`) and restart.

Without the sheet or a log channel, the bot still tidies log entries older than 14 days out of Roblox.

## Bookings

The laptop on the front podium in game and the bot share one booking calendar. Every booking
is saved in the Roblox data store `FarmersOakBookings_v1`, and the bot reads and writes it
through Roblox Open Cloud.

### Setting up the Roblox key

In Creator Hub go to Open Cloud > API Keys > **Create API Key** and give it:

- `universe-datastores.objects` on *The Farmers Oak*: **List**, **Read**, **Create**, **Update** and **Delete**
- `universe-messaging-service` on *The Farmers Oak*: **Publish**
- If you see `universe-datastores.control`, give it **List** too.
- **Accepted IP addresses**: your bot host's IP, or `0.0.0.0/0` if it changes.

Put the key in `.env` as `ROBLOX_API_KEY` and restart the bot. Never post it in Discord or put it in the game.

### The booking panel

Run `/bookings panel` in the channel where guests should book. It posts an embed with three buttons:

- **Make a booking** opens a form (date, time, guests, name, notes) and picks the smallest free table that fits.
- **My bookings** shows your upcoming bookings, with a menu to cancel one.
- **Cancel a booking** goes straight to cancelling.

The buttons keep working after a restart, so you only post the panel once.

After booking, the guest gets a DM with the details and a cancel button. They get a reminder
before the booking, and a DM if staff cancel it. If their DMs are closed the booking still
works, they just need to keep the 6 letter code.

### Booking commands

| Command | Who | What |
|---|---|---|
| `/book` | everyone* | Opens the booking form. You can also fill it all in at once, and staff can book for anyone. |
| `/bookings mine` | everyone | Your upcoming bookings |
| `/bookings cancel` | staff, or whoever booked it | Cancel by the 6 letter code |
| `/bookings list` | staff | Every booking on a day |
| `/bookings free` | staff | Which tables are free at a time |
| `/bookings panel` | staff | Post the booking panel |

\* Staff only if `PUBLIC_BOOKINGS=false`.

Dates can be `today`, `tomorrow`, `24/12` or `2026-12-24`. All times are UK time.

### How the sync works

- **Discord to game:** the bot saves the booking and tells any open game servers, so the laptop updates within seconds.
- **Game to Discord:** every minute the bot checks for bookings made or cancelled in game and posts them in `BOOKINGS_CHANNEL_ID`.
- **Tables and opening times** are set in two places that have to match: `ReplicatedStorage.Bookings.BookingConfig`
  in game, and `TABLES`, `OPEN_TIME` and the settings at the top of `commands/bookings.py`.
- Names typed in Discord go through Roblox's text filter before staff see them in game.

## Loyalty points

The pub's loyalty points live in the game (ServerScriptService.LoyalityServer); `/loyalty` shows and changes them from Discord.

It's one command: run `/loyalty` and pick an **action**. Some actions need the other options filled in too.

| Action | Fill in | Who | What it does |
|---|---|---|---|
| My card | | anyone who has used `/verify` | your card: points, tier, progress, visits, streak and what you can spend points on |
| Leaderboard | | anyone | top 10 regulars by lifetime points |
| Rewards | | anyone | the rewards, tiers and visit bonuses |
| View a card | `username` | staff | someone's card |
| Add points / Remove points | `username`, `points`, `reason` | Management | add or remove points with a reason. The player sees it straight away if they're in game, and it's logged in `LOYALTY_LOG_CHANNEL_ID` |

Tiers (Bronze, Silver, Gold, Platinum) come from lifetime points: everything earned spending in the pub and visiting. Points given with **Add points** can be spent but don't count towards a tier. Rewards, tiers, multipliers and the visit bonus are set in the game in `Workspace.POS_SYSTEM.POS_Config` (`Config.Loyalty`); the bot reads them from the game, so there's nothing to change here.

`ROBLOX_API_KEY` needs these extra permissions for the universe: `universe-datastores.objects:read` and `:update` (on `POS_Loyalty_v1`), `universe.ordered-data-store.scope.entry:read` (on `POS_Loyalty_Lifetime_v1`) and `universe-messaging-service:publish`.

## Role sync

Discord roles that follow Roblox: the group rank, and optionally the loyalty tier. Set `ROLE_SYNC_GROUP` (and `ROLE_SYNC_LOYALTY`) in `config.json` or on the dashboard, like `30:ROLE_ID, 70:ROLE_ID`.

- Everyone is synced every `ROLE_SYNC_MINUTES` (60 by default), and new members 30 seconds after joining.
- `/sync me` updates your own roles, `/sync member` someone else's (moderators), `/sync all` everyone now (Management).
- Only the roles listed in those settings are ever added or removed. People the bot can't match to a Roblox account (not verified, not linked with `/staff roblox`) are left alone.
- The bot's role must be above the synced roles in Server Settings > Roles.

## Files the bot saves

The bot keeps its data in JSON files next to `bot.py`. Keep them on a disk that isn't wiped
when the host restarts, or you'll lose warnings, infractions and leave records. They're in `.gitignore`
so they never end up on GitHub.

| File | What's in it |
|---|---|
| `config.json` | Your settings |
| `tickets_data.json`, `transcripts/` | Tickets, and what was said in them. Private: delete old ones when you don't need them |
| `security_data.json` | What security did lately, and locked channels |
| `links_data.json` | Which Roblox account each member verified |
| `moderation_data.json` | Warnings and moderation cases |
| `bookings_seen.json` | Which bookings have already been posted, so they aren't posted twice |
| `suggestions_data.json` | Suggestions and who voted which way |
| `loa_data.json` | Leave requests and decisions |
| `shifts_data.json` | Scheduled shifts and who signed up |
| `hr_data.json` | Infractions, appeals, promotion history and linked Roblox accounts |
| `portal_data.json` | What's waiting to go to the website, and which website actions have been sent |
| `activity_data.json` | When the weekly activity report was last posted |

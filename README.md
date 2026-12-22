# The Farmers Oak bot

The Discord bot for The Farmers Oak, a Roblox country pub. It handles table bookings
(synced with the booking laptop in game), staff training, moderation and staff documents.

Type `/cmds` in Discord for a menu of every command, sorted into sections.

## Running it

You need Python 3.10 or newer.

```
pip install -r requirements.txt
python bot.py
```

The bot reads its settings from a `.env` file next to `bot.py` (see below). Never commit
`.env`. It holds the bot token and the Roblox key.

In the Discord developer portal, turn on the **Server Members** intent for the bot,
or it won't start.

## Settings (`.env`)

Copy `.env.example` to `.env` and fill it in. Every setting the bot uses is listed there.

```
# Required
DISCORD_TOKEN=your-bot-token

# Your server. With this set, commands show up instantly there.
# Leave it out and commands go global, which can take up to an hour to appear.
GUILD_ID=123456789012345678

# Roles: who can do what (see "Roles" below)
STAFF_ROLE_ID=123456789012345678
MOD_ROLE_ID=123456789012345678
MANAGEMENT_ROLE_ID=123456789012345678

# Channels
MOD_LOG_CHANNEL_ID=123456789012345678      # where moderation actions are logged
QUIZ_REVIEW_CHANNEL_ID=123456789012345678  # where finished quizzes go for Management to mark
BOOKINGS_CHANNEL_ID=123456789012345678     # staff channel for new and cancelled bookings
SUGGESTIONS_CHANNEL_ID=123456789012345678  # where /suggest posts ideas
LOA_CHANNEL_ID=123456789012345678          # where leave requests go for Management
SHIFT_CHANNEL_ID=123456789012345678        # where shift announcements are posted
RESERVATIONS_CHANNEL_ID=123456789012345678 # where guests book tables, linked in Scheduled Shift posts (0 = no link)
HR_LOG_CHANNEL_ID=123456789012345678       # promotions, demotions, infractions and appeals

# Optional
LOA_ROLE_ID=123456789012345678             # role given to staff while they're on leave
PROMOTIONS_CHANNEL_ID=123456789012345678   # where promotions are announced
ROBLOX_GROUP_ID=123456                     # your Roblox group, for ranking people in it
BLOXLINK_API_KEY=                          # Bloxlink server API key, to find staff Roblox accounts
DISABLED_MODULES=cohorts,trainingquiz      # parts of the bot to switch off (see below)

# Training cohorts
STAFF_CATEGORY_ID=123456789012345678       # category new cohort channels are made in
COHORT_ROLE_ID=123456789012345678          # role given to people added to a cohort

# Bookings (only needed if you use bookings, see below)
ROBLOX_API_KEY=paste-the-key-here
ROBLOX_UNIVERSE_ID=10774935156
PUBLIC_BOOKINGS=true                       # false = only staff can book
BOOKING_REMINDER_MINUTES=60                # reminder DM this long before, 0 turns it off
```

`/system status` tells you if any of these are missing.

### Roles

Every command checks the same three roles, set in `.env`. Each one can be a single role ID or a
few separated by commas, like `MOD_ROLE_ID=111,222`. Higher ranks can do everything below them:

| Rank | Can use |
|---|---|
| Server admins | Everything (anyone with the Administrator permission) |
| Management | Promotions, infractions, shift announcements, approving leave, reviewing suggestions, posting documents, the quiz and cohorts, plus everything below |
| Moderators | Warnings, timeouts, kicks, bans, game bans and mod logs, plus everything below |
| Staff | Booking lists and cancelling any booking, leave requests |

The rules live in `perms.py`. A new command just adds `@perms.staff_only()`,
`@perms.mod_only()` or `@perms.management_only()` above it.

### Switching parts of the bot off

List file names from `commands/` (without `.py`) in `DISABLED_MODULES` and restart.
Their commands disappear from Discord. Remove them from the list to bring them back.

```
DISABLED_MODULES=training_system,trainingquiz,cohorts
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
| `hr.py` | Promotions, demotions, infractions with appeals, staff profiles, Roblox group ranking |
| `activity.py` | Staff activity from the game: stats per person, per rank and for everyone, with charts and a Google Sheet |
| `portalsync.py` | Links HR with the staff portal on the website |
| `gameban.py` | Banning people from the Roblox game |
| `moderation.py` | Warnings, timeouts, kicks, bans, case numbers and mod logs |
| `documents.py` | The embed with links to the staff handbook and pub documents |
| `system.py` | `/system ping` and `/system status` |
| `cmds.py` | The `/cmds` menu |
| `trainingquiz.py` | The 10 question staff quiz and the review buttons for Management |
| `training_system.py` | `/training manual` and `/training info` |
| `cohorts.py` | Training cohort channels: making them and adding or removing people |

The last three (training) are switched off in `.env.example`. Take them out of
`DISABLED_MODULES` to turn training back on.

Outside `commands/` there are a few small shared files: `perms.py` (who's staff, a moderator or
Management), `jsonfile.py` (saving data safely), `dates.py` (reading dates, times and durations people type)
and `roblox.py` (talking to Roblox).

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

**Promotions and demotions** (Management):

- `/staff promote <member> <role> <reason>` gives them the role. Add `remove:` to take their old rank
  off at the same time, and `roblox_rank:` to change their Roblox group rank too.
- `/staff demote <member> <role> <reason>` takes the role away. Add `give:` for a lower role instead.
- Both DM the staff member and log it in `HR_LOG_CHANNEL_ID`. Promotions are also announced in
  `PROMOTIONS_CHANNEL_ID` if that's set.
- You can't promote or demote yourself, anyone at or above your rank, or give a role above your own.

**Infractions** (Management):

- `/infraction give <member> <type> <reason>`: a warning, strike, demotion or termination, with a case number.
  The staff member gets a DM with an **Appeal** button.
- Appeals go to `HR_LOG_CHANNEL_ID` with **Accept** and **Deny** buttons. Accepting removes the infraction.
- `/infraction revoke <case> <reason>` removes one, and `/infraction view <case>` looks one up.
- A termination removes the member's linked Roblox account from the group when `ROBLOX_GROUP_ID`,
  `ROBLOX_API_KEY` and their Roblox account link are available. It does not remove Discord roles;
  handle those separately. Other infractions don't change roles, so use `/staff demote` as needed.

**Profiles:** `/staff profile [member]` shows their rank, roles, when they joined, their Roblox account,
whether they're on leave, and their recent promotions. Infractions only show to Management and to
the person themselves.

**Roblox group ranking:**

1. Set `ROBLOX_GROUP_ID` in `.env`.
2. Give the Roblox API key `group:read` and `group:write`. Whoever owns the key has to outrank
   the roles the bot hands out.
3. The bot finds each staff member's Roblox account through **Bloxlink**, if they've verified
   with it in your server. Get a server API key from the Bloxlink dashboard and set
   `BLOXLINK_API_KEY`. For anyone who isn't verified, link them by hand with
   `/staff roblox <member> <username>`. A hand-made link wins over Bloxlink.
4. When promoting or demoting, pick their new rank from the `roblox_rank` list.

`/staff profile` shows their Roblox account too, marked "(Bloxlink)" when it came from there.

### Website staff portal

When Management logs or revokes an action on the website, the bot DMs the staff member and posts it in
`HR_LOG_CHANNEL_ID` (or `PORTAL_LOG_CHANNEL_ID` if you set one). Infractions, promotions and demotions
given in Discord go on the portal too. Moderation commands (`/warn`, `/kick`...) and leave don't.

There's nothing to set up if the website and the bot use the same `ROBLOX_API_KEY`. If they don't, put the same
long random key in `PORTAL_BOT_KEY` in Cloudflare Pages and in the bot's `.env`.

The bot needs to know each person's Roblox account (Bloxlink or `/staff roblox`), and they need to be in the
portal's staff directory. If the website is down, the bot keeps trying until it's back.

### Game bans

Moderators and up can ban people from the Roblox game with Roblox's own ban system, the same one
as banning someone from your experience in Creator Hub. The ban covers every place in the game.

- `/gameban <username> <reason>` bans permanently. Add `duration:` (like `1d`, `12h`, `2w`) for a
  temporary ban, and `message:` to change what they see when they try to join.
- Their alt accounts are banned too, unless you set `include_alts:False`.
- `/gameunban <username> <reason>` lifts a ban, and `/gamebancheck <username>` shows whether someone is banned.
- Every ban and unban is posted in `MOD_LOG_CHANNEL_ID`.
- The Roblox API key needs `universe.user-restriction:read` and `universe.user-restriction:write`.

### `/system status`

Staff can check the bot's latency, how long it's been up, which parts are running or switched off,
and whether anything's missing in `.env`. It also spots role and channel IDs that don't exist in
the server, which is the usual reason a feature quietly isn't working.

### Training

1. Management posts the quiz panel with `/quizembed`, or sends the quiz to people directly with `/quiz`.
2. The trainee answers the questions in two parts.
3. Their answers go to the review channel, where Management presses **Pass** or **Fail**.
   The trainee gets a DM with the result.
4. `/quizresults` shows someone's past attempts.

`/cohort newtrainingcohort` makes the next cohort channel. `/cohort add` puts someone in it,
gives them the cohort role and DMs them to say they got in.

### Moderation

`/warn`, `/timeout`, `/kick` and `/ban` all DM the user (if their DMs are open), give the action
a case number and post it in the mod log channel. `/modlogs` shows everything on a user and
`/case` looks up one case. Moderators, Management and server admins can use these.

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

For Discord members the bot finds their Roblox account through Bloxlink (or a link Management made in HR).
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
4. Put the sheet's ID (the long part of its link between `/d/` and `/edit`) in `.env` as `ACTIVITY_SHEET_ID` and restart.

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
| `/book` | everyone* | Opens the booking form. You can also fill it all in at once. |
| `/bookings add` | everyone* | Same as `/book`, staff can book for anyone |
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

| Command | Who | What it does |
|---|---|---|
| `/loyalty me` | anyone verified with Bloxlink | your card: points, tier, progress, visits, streak and what you can spend points on |
| `/loyalty rewards` | anyone | the rewards, tiers and visit bonuses |
| `/loyalty leaderboard` | anyone | top 10 regulars by lifetime points |
| `/loyalty check <roblox name>` | staff | someone's card |
| `/loyalty give` / `/loyalty take` | Management | add or remove points with a reason. The player sees it straight away if they're in game, and it's logged in `LOYALTY_LOG_CHANNEL_ID` |

Tiers (Bronze, Silver, Gold, Platinum) come from lifetime points: everything earned spending in the pub and visiting. Points given with `/loyalty give` can be spent but don't count towards a tier. Rewards, tiers, multipliers and the visit bonus are set in the game in `Workspace.POS_SYSTEM.POS_Config` (`Config.Loyalty`); the bot reads them from the game, so there's nothing to change here.

`ROBLOX_API_KEY` needs these extra permissions for the universe: `universe-datastores.objects:read` and `:update` (on `POS_Loyalty_v1`), `universe.ordered-data-store.scope.entry:read` (on `POS_Loyalty_Lifetime_v1`) and `universe-messaging-service:publish`.

## Role sync

Discord roles that follow Roblox: the group rank, and optionally the loyalty tier. Set `ROLE_SYNC_GROUP` (and `ROLE_SYNC_LOYALTY`) in `.env`, see `.env.example`.

- Everyone is synced every `ROLE_SYNC_MINUTES` (60 by default), and new members 30 seconds after joining.
- `/sync me` updates your own roles, `/sync member` someone else's (moderators), `/sync all` everyone now (Management).
- Only the roles listed in those settings are ever added or removed. People the bot can't match to a Roblox account (not verified with Bloxlink, not linked with `/staff roblox`) are left alone.
- The bot's role must be above the synced roles in Server Settings > Roles.

## Files the bot saves

The bot keeps its data in JSON files next to `bot.py`. Keep them on a disk that isn't wiped
when the host restarts, or you'll lose warnings and quiz results. They're in `.gitignore`
so they never end up on GitHub.

| File | What's in it |
|---|---|
| `moderation_data.json` | Warnings and moderation cases |
| `quiz_data.json` | Quiz attempts and results |
| `cohort_data.json` | The current training cohort |
| `bookings_seen.json` | Which bookings have already been posted, so they aren't posted twice |
| `suggestions_data.json` | Suggestions and who voted which way |
| `loa_data.json` | Leave requests and decisions |
| `shifts_data.json` | Scheduled shifts and who signed up |
| `hr_data.json` | Infractions, appeals, promotion history and linked Roblox accounts |
| `portal_data.json` | What's waiting to go to the website, and which website actions have been sent |
| `activity_data.json` | When the weekly activity report was last posted |

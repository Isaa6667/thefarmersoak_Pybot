# Table bookings: Discord ↔ game setup

The front podium laptop in The Farmers Oak and the Discord bot share one booking calendar.
Every booking is saved in the Roblox data store `FarmersOakBookings_v1`; the bot reads and writes it through Roblox Open Cloud.

## 1. Add the files to the bot repo

- Copy `commands/bookings.py` into the bot's `commands/` folder. `bot.py` loads it automatically.
- Add `tzdata` to `requirements.txt`. Windows hosts need it for UK time.

```
discord.py>=2.4.0,<3.0.0
python-dotenv>=1.0.0,<2.0.0
tzdata
```

## 2. Make an Open Cloud API key

Go to Creator Hub → Open Cloud → API Keys → **Create API Key**:

- **Access permissions**
  - `universe-datastores.objects`: experience *The Farmers Oak*, with **List**, **Read**, **Create**, **Update** and **Delete**
  - `universe-messaging-service`: experience *The Farmers Oak*, with **Publish**
  - (If the key screen shows `universe-datastores.control` too, add **List** there as well.)
- **Accepted IP addresses**: your bot host's IP, or `0.0.0.0/0` if the host's IP changes.
- Copy the key. Never post it in Discord or put it in the game.

## 3. Add to the bot's `.env`

```
ROBLOX_API_KEY=paste-the-key-here
ROBLOX_UNIVERSE_ID=10774935156
BOOKINGS_CHANNEL_ID=123456789012345678   # channel for "new booking" / "cancelled" posts
BOOKINGS_STAFF_ROLE_ID=123456789012345678 # optional, defaults to MANAGEMENT_ROLE_ID
PUBLIC_BOOKINGS=true                      # false = only staff can /book
```

Restart the bot.

## Commands

| Command | Who | What |
|---|---|---|
| `/book when time party name [table] [notes]` | everyone* | Books a table. With no table given, it picks the smallest free one that fits. |
| `/bookings add ...` | everyone* | Same as `/book`. |
| `/bookings list [when]` | staff | Shows every booking on a day. |
| `/bookings free when time` | staff | Shows which tables are free at that time. |
| `/bookings cancel code` | staff, or whoever booked it | Cancels a booking by its 6-letter code. |
| `/bookings mine` | everyone | Shows your upcoming Discord bookings. |

\* Staff only if `PUBLIC_BOOKINGS=false`.

`when` accepts `today`, `tomorrow`, `24/12` or `2026-12-24`. Times are UK time.

## How the sync works

- **Discord → game**: the bot saves the booking, then publishes the date on the `FarmersOakBookings` topic. Any open laptop updates within seconds.
- **Game → Discord**: every 60 seconds the bot checks for new or removed bookings. It posts in-game bookings and cancellations to `BOOKINGS_CHANNEL_ID`.
  - It remembers what it has already posted in `bookings_seen.json`. Keep that file on a persistent disk.
- **Tables and times** are set in two places that must match:
  - in game: `ReplicatedStorage.Bookings.BookingConfig`
  - in the bot: `TABLES`, `OPEN_TIME` and the other constants at the top of `bookings.py`
- **Name filtering**: names typed in Discord go through Roblox's text filter before staff see them in game. The laptop's own screen only says "Discord booking" for them.

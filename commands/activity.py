"""
Staff activity from the game, with charts and a Google Sheet. Staff only.

The game (ServerScriptService.ActivityTracker) counts someone only while they are group rank 30 and up
AND on the Staff team. It saves how long they're on the team and on duty each day and hour, plus a log of
joining and leaving the Staff team and going on / off duty.
This reads it through Open Cloud.

/activity profile [member] [roblox] [period]    one person: hours, duty, shifts, sessions, with a daily chart
/activity overview [period]                     everyone together: totals, busiest days and hours, with charts
/activity ranks [period]                        every group rank side by side, with a chart
/activity rank <rank> [period]                  everyone on one rank, with a chart
/activity leaderboard [period] [measure]        top 15 by time in game, time on duty or shifts, with a chart
/activity heatmap [period] [member] [roblox]    when staff are on, by weekday and hour
/activity live                                  staff in game right now: on duty, on the Staff team, or neither
/activity inactive [days]                       staff who haven't been in game for a while
/activity sheet                                 (Management) the Google Sheet link, and update it now

Every Monday at 09:00 the week's overview and ranks are posted in ACTIVITY_CHANNEL_ID.
Joins, leaves and duty changes can also be posted as they happen in ACTIVITY_LOG_CHANNEL_ID.
The game writes changes within a few seconds; the bot checks every SYNC_EVERY seconds and updates the
Google Sheet (every tab) as soon as something has changed.

Google Sheets (optional): make a Google Cloud service account, download its JSON key, share the
spreadsheet with the service account's email as an Editor, then set GOOGLE_SERVICE_ACCOUNT_FILE and
ACTIVITY_SHEET_ID. The bot fills four tabs: Log (every event), Staff, Daily and Ranks.

ROBLOX_API_KEY needs universe-datastores.objects:list, :read and :delete on the two activity data stores.
The game keeps an index entry of everyone tracked, one "live" entry for all servers and numbered log entries
(log_1, log_2 ... up to "counter"), so the bot reads everything by name and only searches for leftovers
from the old game script.
"""
import asyncio
import io
import json
import os
import time
from datetime import date as Date, datetime, timedelta
from urllib.parse import quote

import discord
from discord import app_commands
from discord.ext import commands, tasks

import dates
import jsonfile
import perms
import roblox
import settings
import style

try:  # charts are optional: without matplotlib the commands still work, just without pictures
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ImportError:
    plt = None

try:
    import gspread
except ImportError:
    gspread = None

STORE = settings.text("ACTIVITY_DATASTORE", "FarmersOakActivity_v1")
LOG_STORE = settings.text("ACTIVITY_LOG_DATASTORE", "FarmersOakActivityLog_v1")
REPORT_CHANNEL_ID = settings.number("ACTIVITY_CHANNEL_ID")
LOG_CHANNEL_ID = settings.number("ACTIVITY_LOG_CHANNEL_ID")
SHEET_ID = settings.text("ACTIVITY_SHEET_ID")
if "/d/" in SHEET_ID:  # the whole link was pasted in: keep just the ID
    SHEET_ID = SHEET_ID.split("/d/", 1)[1].split("/", 1)[0]
SERVICE_ACCOUNT_FILE = settings.text("GOOGLE_SERVICE_ACCOUNT_FILE")
DATA_FILE = "activity_data.json"
# print every step to the console (on by default while activity is being set up; ACTIVITY_DEBUG=false to quieten it)
DEBUG = settings.text("ACTIVITY_DEBUG", "true").lower() not in ("false", "0", "no", "off")


def debug(message: str):
    if DEBUG:
        print(f"[activity {datetime.now(dates.UK).strftime('%H:%M:%S')}] {message}", flush=True)


def debug_error(where: str, err: BaseException):
    """an error with its full traceback, so the console shows exactly where it went wrong"""
    if DEBUG:
        import traceback
        debug(f"ERROR in {where}: {describe(err)}")
        print("".join(traceback.format_exception(type(err), err, err.__traceback__)).rstrip(), flush=True)

SECTION = "Activity"
GAME_COLOUR = "#4C9A5B"   # time in game
DUTY_COLOUR = "#E3B23C"   # time on duty
CHART_BG = "#2B2D31"      # Discord's dark grey, so charts sit nicely in embeds
CHART_TEXT = "#DBDEE1"
LIVE_STALE = 180          # seconds: a server's live list older than this is ignored
SYNC_EVERY = 10          # seconds between checks for new activity from the game
SHEET_GAP = 30           # the summary tabs are rewritten at most this often (Google limits writes)
READ_AT_ONCE = 3         # Roblox records read at the same time (a Raspberry Pi struggles with many)
READ_TRIES = 3           # tries for each record when Roblox is slow to answer
OLD_LOG_DAYS = 14         # log batches nobody copied are deleted after this long
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

PERIODS = {
    "today": ("Today", 1),
    "7d": ("Last 7 days", 7),
    "30d": ("Last 30 days", 30),
    "90d": ("Last 90 days", 90),
    "all": ("All time", None),
}
PERIOD_CHOICES = [app_commands.Choice(name=label, value=key) for key, (label, _) in PERIODS.items()]
MEASURES = {"game": "Time in game", "duty": "Time on duty", "shifts": "Shifts"}
MEASURE_CHOICES = [app_commands.Choice(name=label, value=key) for key, label in MEASURES.items()]


# ---------------------------------------------------------------- numbers and words
def hm(secs: float) -> str:
    """5400 -> 1h 30m"""
    mins = int(round((secs or 0) / 60))
    h, m = divmod(mins, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def hours(secs: float) -> float:
    return round((secs or 0) / 3600, 2)


def start_of(period: str) -> str | None:
    """the first UK date in a period, as YYYY-MM-DD (None = all time)"""
    days = PERIODS.get(period, PERIODS["7d"])[1]
    return None if days is None else (dates.today() - timedelta(days=days - 1)).isoformat()


def period_label(period: str) -> str:
    return PERIODS.get(period, PERIODS["7d"])[0]


def day_list(period: str, records: list[dict]) -> list[str]:
    """every date in the period, oldest first (all time = from the first day anyone has)"""
    first = start_of(period)
    if first is None:
        seen = [d for r in records for d in (r.get("days") or {})]
        first = min(seen) if seen else dates.today().isoformat()
    d, end, out = Date.fromisoformat(first), dates.today(), []
    while d <= end:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def when(ts: float | None) -> str:
    return f"<t:{int(ts)}:R>" if ts else "never"


# ---------------------------------------------------------------- stats (plain functions, easy to test)
def person(rec: dict, period: str) -> dict:
    """one person's numbers for a period"""
    first = start_of(period)
    days = rec.get("days") or {}
    picked = {d: b for d, b in days.items() if first is None or d >= first}
    out = {
        "game": sum(b.get("g", 0) for b in picked.values()),
        "duty": sum(b.get("d", 0) for b in picked.values()),
        "shifts": sum(b.get("sh", 0) for b in picked.values()),
        "sessions": sum(b.get("s", 0) for b in picked.values()),
        "days_active": sum(1 for b in picked.values() if b.get("g", 0) > 0),
    }
    if first is None:  # days only go back 120 days; the totals go back to the start
        total = rec.get("total") or {}
        out["game"] = max(out["game"], total.get("game", 0))
        out["duty"] = max(out["duty"], total.get("duty", 0))
        out["shifts"] = max(out["shifts"], rec.get("shifts", 0))
        out["sessions"] = max(out["sessions"], rec.get("sessions", 0))
    out["avg_session"] = out["game"] / out["sessions"] if out["sessions"] else 0
    out["duty_share"] = out["duty"] / out["game"] if out["game"] else 0
    return out


def measure_of(stats: dict, measure: str) -> float:
    return stats["shifts"] if measure == "shifts" else stats[measure]


def by_rank(records: list[dict], period: str) -> list[dict]:
    """one row per group rank, highest rank first"""
    groups: dict[int, dict] = {}
    for r in records:
        g = groups.setdefault(r.get("rank", 0), {"rank": r.get("rank", 0), "role": r.get("role", "?"),
                                                  "members": 0, "active": 0, "game": 0, "duty": 0,
                                                  "shifts": 0, "sessions": 0, "top": None, "top_game": -1})
        s = person(r, period)
        g["members"] += 1
        g["active"] += 1 if s["game"] > 0 else 0
        for k in ("game", "duty", "shifts", "sessions"):
            g[k] += s[k]
        if s["game"] > g["top_game"]:
            g["top"], g["top_game"] = r.get("name"), s["game"]
    for g in groups.values():
        g["avg"] = g["game"] / g["active"] if g["active"] else 0
        g["avg_duty"] = g["duty"] / g["active"] if g["active"] else 0
    return sorted(groups.values(), key=lambda g: -g["rank"])


def together(records: list[dict], period: str) -> dict:
    """everyone added up, plus day by day, weekday and hour of day"""
    first = start_of(period)
    day_names = day_list(period, records)
    per_day = {d: {"g": 0, "d": 0, "sh": 0, "s": 0, "people": 0} for d in day_names}
    weekday = [0.0] * 7
    hour = [0.0] * 24
    heat = [[0.0] * 24 for _ in range(7)]
    for r in records:
        for d, b in (r.get("days") or {}).items():
            if first is not None and d < first:
                continue
            row = per_day.setdefault(d, {"g": 0, "d": 0, "sh": 0, "s": 0, "people": 0})
            row["g"] += b.get("g", 0)
            row["d"] += b.get("d", 0)
            row["sh"] += b.get("sh", 0)
            row["s"] += b.get("s", 0)
            row["people"] += 1 if b.get("g", 0) > 0 else 0
            wd = Date.fromisoformat(d).weekday()
            weekday[wd] += b.get("g", 0)
            for h, secs in (b.get("h") or {}).items():
                if str(h).isdigit() and 0 <= int(h) < 24:
                    hour[int(h)] += secs
                    heat[wd][int(h)] += secs
    stats = [person(r, period) for r in records]
    active = [s for s in stats if s["game"] > 0]
    out = {
        "staff": len(records),
        "active": len(active),
        "game": sum(s["game"] for s in stats),
        "duty": sum(s["duty"] for s in stats),
        "shifts": sum(s["shifts"] for s in stats),
        "sessions": sum(s["sessions"] for s in stats),
        "per_day": dict(sorted(per_day.items())),
        "weekday": weekday,
        "hour": hour,
        "heat": heat,
    }
    out["avg_per_active"] = out["game"] / out["active"] if out["active"] else 0
    out["avg_session"] = out["game"] / out["sessions"] if out["sessions"] else 0
    out["duty_share"] = out["duty"] / out["game"] if out["game"] else 0
    busy = max(out["per_day"].items(), key=lambda kv: kv[1]["g"], default=(None, {"g": 0}))
    out["busiest_day"] = busy if busy[1]["g"] > 0 else None
    out["busiest_weekday"] = WEEKDAYS[weekday.index(max(weekday))] if any(weekday) else None
    out["busiest_hour"] = hour.index(max(hour)) if any(hour) else None
    return out


def heat_for(rec: dict, period: str) -> list[list[float]]:
    first = start_of(period)
    heat = [[0.0] * 24 for _ in range(7)]
    for d, b in (rec.get("days") or {}).items():
        if first is not None and d < first:
            continue
        wd = Date.fromisoformat(d).weekday()
        for h, secs in (b.get("h") or {}).items():
            if str(h).isdigit() and 0 <= int(h) < 24:
                heat[wd][int(h)] += secs
    return heat


# ---------------------------------------------------------------- charts
def _figure(width=10, height=4.6, rows=1):
    fig, axes = plt.subplots(rows, 1, figsize=(width, height), facecolor=CHART_BG)
    for ax in (axes if rows > 1 else [axes]):
        ax.set_facecolor(CHART_BG)
        ax.tick_params(colors=CHART_TEXT, labelsize=9)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#4E5058")
        ax.yaxis.label.set_color(CHART_TEXT)
        ax.xaxis.label.set_color(CHART_TEXT)
        ax.title.set_color(CHART_TEXT)
        ax.grid(axis="y", color="#3F4147", linewidth=0.6)
        ax.set_axisbelow(True)
    return fig, axes


def _file(fig, name: str) -> discord.File:
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", dpi=110, facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return discord.File(buf, filename=name)


def _date_ticks(ax, labels: list[str]):
    step = max(1, len(labels) // 12)
    ax.set_xticks(range(0, len(labels), step))
    ax.set_xticklabels([Date.fromisoformat(d).strftime("%d %b") for d in labels[::step]], rotation=0)


def _legend(ax):
    leg = ax.legend(facecolor=CHART_BG, edgecolor="#4E5058", fontsize=9)
    for t in leg.get_texts():
        t.set_color(CHART_TEXT)


def chart_daily(title: str, day_names: list[str], game: list[float], duty: list[float]) -> discord.File:
    """hours in game per day, with the on duty part in gold"""
    fig, ax = _figure()
    x = range(len(day_names))
    ax.bar(x, game, color=GAME_COLOUR, label="In game")
    ax.bar(x, duty, color=DUTY_COLOUR, label="On duty", width=0.5)
    ax.set_ylabel("Hours")
    ax.set_title(title)
    _date_ticks(ax, day_names)
    _legend(ax)
    return _file(fig, "daily.png")


def chart_overview(title: str, together_stats: dict) -> discord.File:
    """top: hours per day and how many staff were on; bottom: busiest hours of the day"""
    fig, (top, bottom) = _figure(height=7.2, rows=2)
    names = list(together_stats["per_day"])
    rows = list(together_stats["per_day"].values())
    x = range(len(names))
    top.bar(x, [hours(r["g"]) for r in rows], color=GAME_COLOUR, label="Hours in game")
    top.bar(x, [hours(r["d"]) for r in rows], color=DUTY_COLOUR, width=0.5, label="Hours on duty")
    top.set_ylabel("Hours")
    top.set_title(title)
    _date_ticks(top, names)
    people = top.twinx()
    people.plot(list(x), [r["people"] for r in rows], color="#5865F2", marker="o", markersize=3, label="Staff on")
    people.tick_params(colors=CHART_TEXT, labelsize=9)
    people.set_ylabel("Staff on", color=CHART_TEXT)
    people.spines["right"].set_color("#4E5058")
    for side in ("top", "left", "bottom"):
        people.spines[side].set_visible(False)
    people.set_ylim(bottom=0)
    lines = top.get_legend_handles_labels()
    more = people.get_legend_handles_labels()
    leg = top.legend(lines[0] + more[0], lines[1] + more[1], facecolor=CHART_BG, edgecolor="#4E5058", fontsize=9, loc="upper left")
    for t in leg.get_texts():
        t.set_color(CHART_TEXT)
    bottom.bar(range(24), [hours(h) for h in together_stats["hour"]], color=GAME_COLOUR)
    bottom.set_xticks(range(0, 24, 2))
    bottom.set_xticklabels([f"{h:02d}:00" for h in range(0, 24, 2)])
    bottom.set_ylabel("Hours")
    bottom.set_title("Busiest times of day (UK)")
    return _file(fig, "overview.png")


def chart_bars(title: str, labels: list[str], values: list[float], xlabel: str, colour=GAME_COLOUR,
               second: list[float] | None = None, second_label: str = "") -> discord.File:
    """sideways bars, biggest at the top"""
    height = max(2.6, 0.42 * len(labels) + 1.2)
    fig, ax = _figure(height=height)
    ax.grid(axis="x", color="#3F4147", linewidth=0.6)
    ax.grid(axis="y", visible=False)
    y = list(range(len(labels)))[::-1]
    ax.barh(y, values, color=colour, label="In game" if second else None)
    if second:
        ax.barh(y, second, color=DUTY_COLOUR, height=0.45, label=second_label)
        _legend(ax)
    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.set_xlabel(xlabel)
    ax.set_title(title)
    return _file(fig, "bars.png")


def chart_ranks(title: str, rows: list[dict]) -> discord.File:
    """total hours per rank, and the average per active member"""
    fig, (left, right) = plt.subplots(1, 2, figsize=(11, max(3, 0.5 * len(rows) + 1.4)), facecolor=CHART_BG)
    labels = [r["role"] for r in rows][::-1]
    y = range(len(labels))
    for ax, key, duty_key, name in ((left, "game", "duty", "Total hours"), (right, "avg", "avg_duty", "Average per active member")):
        ax.set_facecolor(CHART_BG)
        ax.tick_params(colors=CHART_TEXT, labelsize=9)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#4E5058")
        ax.barh(y, [hours(r[key]) for r in rows][::-1], color=GAME_COLOUR, label="In game")
        ax.barh(y, [hours(r[duty_key]) for r in rows][::-1], color=DUTY_COLOUR, height=0.45, label="On duty")
        ax.set_yticks(list(y))
        ax.set_yticklabels(labels if ax is left else [""] * len(labels))
        ax.set_title(name, color=CHART_TEXT)
        ax.grid(axis="x", color="#3F4147", linewidth=0.6)
        ax.set_axisbelow(True)
    _legend(right)
    fig.suptitle(title, color=CHART_TEXT)
    return _file(fig, "ranks.png")


def chart_heatmap(title: str, heat: list[list[float]]) -> discord.File:
    fig, ax = _figure(height=3.8)
    ax.grid(visible=False)
    image = ax.imshow([[hours(v) for v in row] for row in heat], aspect="auto", cmap="YlGn")
    ax.set_yticks(range(7))
    ax.set_yticklabels(WEEKDAYS)
    ax.set_xticks(range(0, 24, 2))
    ax.set_xticklabels([f"{h:02d}" for h in range(0, 24, 2)])
    ax.set_xlabel("Hour of the day (UK)")
    ax.set_title(title)
    bar = fig.colorbar(image, ax=ax)
    bar.set_label("Hours", color=CHART_TEXT)
    bar.ax.tick_params(colors=CHART_TEXT)
    return _file(fig, "heatmap.png")


async def draw(fn, *args) -> discord.File | None:
    """charts take a moment to draw, so do it off the main thread. None if matplotlib isn't installed."""
    if plt is None:
        return None
    try:
        return await asyncio.to_thread(fn, *args)
    except Exception as e:  # a broken chart shouldn't stop the numbers being shown
        print(f"[activity] chart failed: {e}")
        return None


# ---------------------------------------------------------------- reading the game's data
class ActivityStore:
    def __init__(self):
        self.cache: list[dict] = []
        self.last_read = (0, 0)  # (staff keys listed, records read) last time, for /activity sheet and the console
        self.cached_at = 0.0
        self.lock = asyncio.Lock()

    @staticmethod
    def entries(store: str) -> str:
        return f"https://apis.roblox.com/cloud/v2/universes/{roblox.UNIVERSE_ID}/data-stores/{quote(store, safe='')}/entries"

    async def keys(self, store: str, prefix: str) -> list[str]:
        out, token = [], None
        while True:
            params = {"maxPageSize": "256", "filter": f'id.startsWith("{prefix}")'}
            if token:
                params["pageToken"] = token
            debug(f"Roblox: listing {store} keys starting '{prefix}' (universe {roblox.UNIVERSE_ID})")
            data = await roblox.request("GET", self.entries(store), params=params) or {}
            found = data.get("dataStoreEntries", [])
            debug(f"Roblox: -> {len(found)} keys" + ("" if found else f", reply was: {json.dumps(data)[:300]}"))
            for e in found:
                key = e.get("id") or e.get("path", "").rsplit("/", 1)[-1]
                if key:
                    out.append(key)
            token = data.get("nextPageToken")
            if not token:
                return out

    async def get(self, store: str, key: str) -> dict | None:
        data = await roblox.request("GET", f"{self.entries(store)}/{quote(key, safe='')}", missing_ok=True)
        if not data or data.get("state") == "DELETED":
            debug(f"Roblox: get {store}/{key} -> {'not found' if not data else 'deleted'}")
            return None
        value = data.get("value")
        if isinstance(value, str):  # some replies carry the value as a JSON string
            try:
                value = json.loads(value)
            except ValueError:
                return None
        if not isinstance(value, dict):
            debug(f"Roblox: get {store}/{key} -> value isn't a table ({type(value).__name__}): {str(value)[:200]}")
            return None
        debug(f"Roblox: get {store}/{key} -> ok ({len(json.dumps(value))} bytes)")
        return value

    async def delete(self, store: str, key: str):
        await roblox.request("DELETE", f"{self.entries(store)}/{quote(key, safe='')}", missing_ok=True)
        debug(f"Roblox: deleted {store}/{key}")

    async def get_many(self, store: str, keys: list[str]) -> list[tuple[str, dict | None]]:
        gate = asyncio.Semaphore(READ_AT_ONCE)

        async def one(k):
            async with gate:
                for attempt in range(1, READ_TRIES + 1):
                    try:
                        return k, await self.get(store, k)
                    except (asyncio.TimeoutError, TimeoutError):  # one slow reply shouldn't spoil the rest
                        if attempt == READ_TRIES:
                            raise
                        debug(f"Roblox: {store}/{k} timed out, trying again ({attempt} of {READ_TRIES - 1})")
                        await asyncio.sleep(attempt * 2)

        tasks_ = [asyncio.create_task(one(k)) for k in keys]
        try:
            return await asyncio.gather(*tasks_)
        finally:  # if one failed, don't leave the others running into the next try
            for t in tasks_:
                t.cancel()

    async def staff_keys(self) -> list[str]:
        """u_<id> for everyone tracked: from the game's index entry, plus a search for any the index missed"""
        keys = []
        index = await self.get(STORE, "index")
        ids = (index or {}).get("ids") or []
        debug(f"staff: index lists {len(ids)} people")
        keys += [f"u_{i}" for i in ids]
        try:
            for k in await self.keys(STORE, "u_"):
                if k not in keys:
                    keys.append(k)
        except roblox.ERRORS as e:  # the index is enough on its own
            debug(f"staff: searching for u_ keys failed ({describe(e)}), using the index only")
        return keys

    async def staff(self, fresh: bool = False) -> list[dict]:
        """everyone the game has tracked, cached for a minute"""
        async with self.lock:
            if not fresh and self.cache and time.monotonic() - self.cached_at < 60:
                return self.cache
            keys = await self.staff_keys()
            found = await self.get_many(STORE, keys)
            self.cache = [v for _, v in found if v and v.get("userId")]
            self.cached_at = time.monotonic()
            self.last_read = (len(keys), len(self.cache))
            debug(f"staff: {len(keys)} keys listed, {len(self.cache)} records read: "
                  + ", ".join(f"{r.get('name')} (rank {r.get('rank')})" for r in self.cache[:20]))
            return self.cache

    async def live(self) -> list[dict]:
        """who's in game now, from every running server"""
        now = time.time()
        servers = list(((await self.get(STORE, "live")) or {}).get("servers", {}).values())
        try:  # servers still running the old game script write live_<JobId> instead
            servers += [v for _, v in await self.get_many(STORE, await self.keys(STORE, "live_")) if v]
        except roblox.ERRORS as e:
            debug(f"live: searching for live_ keys failed ({describe(e)})")
        players = {}
        for v in servers:
            if isinstance(v, dict) and now - v.get("updated", 0) < LIVE_STALE:
                for p in v.get("players") or []:
                    p.setdefault("team", True)  # lists from before team was added only had people on the team
                    players[p.get("id")] = p
        debug(f"live: {len(servers)} servers, {len(players)} staff in game")
        return sorted(players.values(), key=lambda p: (-p.get("rank", 0), p.get("name", "").lower()))


# ---------------------------------------------------------------- Google Sheets
SHEET_TABS = {
    "Log": ["Time (UK)", "Event", "Roblox user", "User ID", "Rank", "Role", "Length", "Hours"],
    "Staff": ["Roblox user", "User ID", "Rank", "Role", "First seen", "Last seen",
              "Hours (7 days)", "Duty hours (7 days)", "Shifts (7 days)",
              "Hours (30 days)", "Duty hours (30 days)", "Shifts (30 days)",
              "Hours (all time)", "Duty hours (all time)", "Shifts (all time)", "Sessions (all time)", "Average session (h)"],
    "Daily": ["Date", "Weekday", "Hours in game", "Hours on duty", "Staff on", "Shifts", "Sessions"],
    "Ranks": ["Rank", "Role", "Members", "Active (7 days)", "Hours (7 days)", "Duty hours (7 days)",
              "Average per active (h)", "Most active"],
}
EVENT_NAMES = {"join": "Joined staff team", "leave": "Left staff team", "duty_on": "On duty", "duty_off": "Off duty"}


def uk_time(ts: float) -> str:
    return datetime.fromtimestamp(ts, dates.UK).strftime("%Y-%m-%d %H:%M:%S")


def log_rows(events: list[dict]) -> list[list]:
    rows = []
    for e in sorted(events, key=lambda e: e.get("t", 0)):
        secs = e.get("secs")
        rows.append([uk_time(e.get("t", 0)), EVENT_NAMES.get(e.get("e"), e.get("e")), e.get("name", ""),
                     str(e.get("id", "")), e.get("rank", ""), e.get("role", ""),
                     hm(secs) if secs is not None else "", hours(secs) if secs is not None else ""])
    return rows


def staff_rows(records: list[dict]) -> list[list]:
    rows = []
    for r in sorted(records, key=lambda r: (-r.get("rank", 0), r.get("name", "").lower())):
        w, m, a = person(r, "7d"), person(r, "30d"), person(r, "all")
        rows.append([r.get("name", ""), str(r.get("userId", "")), r.get("rank", ""), r.get("role", ""),
                     uk_time(r["firstSeen"]) if r.get("firstSeen") else "", uk_time(r["lastSeen"]) if r.get("lastSeen") else "",
                     hours(w["game"]), hours(w["duty"]), w["shifts"],
                     hours(m["game"]), hours(m["duty"]), m["shifts"],
                     hours(a["game"]), hours(a["duty"]), a["shifts"], a["sessions"], hours(a["avg_session"])])
    return rows


def daily_rows(records: list[dict]) -> list[list]:
    stats = together(records, "all")
    return [[d, WEEKDAYS[Date.fromisoformat(d).weekday()], hours(r["g"]), hours(r["d"]), r["people"], r["sh"], r["s"]]
            for d, r in reversed(list(stats["per_day"].items()))]


def rank_rows(records: list[dict]) -> list[list]:
    return [[g["rank"], g["role"], g["members"], g["active"], hours(g["game"]), hours(g["duty"]), hours(g["avg"]), g["top"] or ""]
            for g in by_rank(records, "7d")]


def service_email() -> str:
    """the service account's email, which the sheet has to be shared with"""
    try:
        with open(SERVICE_ACCOUNT_FILE, encoding="utf-8") as f:
            return json.load(f).get("client_email", "") or "the service account"
    except (OSError, ValueError):
        return "the service account"


def describe(err: Exception) -> str:
    """an error as text, even the ones with no message (a timeout prints as nothing otherwise)"""
    text = str(err).strip()
    if isinstance(err, (asyncio.TimeoutError, TimeoutError)):
        return "timed out waiting for a reply" + (f" ({text})" if text else "")
    return f"{type(err).__name__}: {text}" if text else type(err).__name__


def sheet_problem(err: Exception) -> str:
    """what went wrong with the Google Sheet, in words someone can act on"""
    name = type(err).__name__
    cause = err.__cause__
    if isinstance(err, PermissionError) and gspread and isinstance(cause, gspread.exceptions.APIError):
        # gspread turns Google's 403 into a bare PermissionError: use Google's own answer instead
        return sheet_problem(cause)
    if isinstance(err, FileNotFoundError):
        return (f"can't find the key file '{SERVICE_ACCOUNT_FILE}'. Put the service account's JSON key next to bot.py "
                "with that name (or set GOOGLE_SERVICE_ACCOUNT_FILE to where it is).")
    if gspread and isinstance(err, gspread.exceptions.SpreadsheetNotFound):
        return (f"Google can't find the sheet '{SHEET_ID}'. Share it with {service_email()} as an Editor, "
                "and check ACTIVITY_SHEET_ID is the part of the link between /d/ and /edit.")
    if gspread and isinstance(err, gspread.exceptions.APIError):
        code = getattr(getattr(err, "response", None), "status_code", "?")
        try:
            detail = err.response.json().get("error", {}).get("message", "")
        except Exception:
            detail = str(err)
        if code == 403 and ("has not been used" in detail or "is disabled" in detail):
            return "the Google Sheets API is switched off. Turn it on for the project in Google Cloud (APIs & Services > Library)."
        if code == 403:
            return (f"Google said no ({detail}). Check the Google Sheets API is on for the key's project, and that "
                    f"the sheet is shared with {service_email()} as an Editor.")
        if code == 429:
            return "Google's write limit was hit. It'll try again shortly."
        return f"Google said {code}: {detail}"
    if name == "RefreshError":
        return ("Google rejected the key (it was deleted, or the file is wrong). Make a new JSON key for the "
                "service account and replace the file.")
    if isinstance(err, (ValueError, KeyError)):
        return f"the key file '{SERVICE_ACCOUNT_FILE}' isn't a service account JSON key ({err})."
    return describe(err)


class Sheet:
    """the Google Sheet. Every call blocks, so they're run in a thread."""

    def __init__(self):
        self.book = None

    @property
    def enabled(self) -> bool:
        return bool(gspread and SHEET_ID and SERVICE_ACCOUNT_FILE)

    @property
    def url(self) -> str:
        return f"https://docs.google.com/spreadsheets/d/{SHEET_ID}"

    def _open(self):
        if self.book is None:
            debug(f"Sheet: logging in with {SERVICE_ACCOUNT_FILE} as {service_email()}")
            client = gspread.service_account(filename=SERVICE_ACCOUNT_FILE)
            debug(f"Sheet: opening {SHEET_ID}")
            self.book = client.open_by_key(SHEET_ID)
            debug(f"Sheet: opened '{self.book.title}', tabs: {[w.title for w in self.book.worksheets()]}")
        return self.book

    def forget(self):
        """after an error, open the sheet afresh next time (the key or sharing may have been fixed)"""
        self.book = None

    def _tab(self, name: str):
        book = self._open()
        try:
            ws = book.worksheet(name)
        except gspread.WorksheetNotFound:
            ws = book.add_worksheet(title=name, rows=1000, cols=len(SHEET_TABS[name]))
        if ws.row_values(1) != SHEET_TABS[name]:
            ws.update(range_name="A1", values=[SHEET_TABS[name]])
            ws.freeze(rows=1)
        return ws

    def _append(self, rows: list[list]):
        if rows:
            debug(f"Sheet: adding {len(rows)} rows to Log")
            self._tab("Log").append_rows(rows, value_input_option="USER_ENTERED")
            debug("Sheet: Log done")

    def _replace(self, name: str, rows: list[list]):
        debug(f"Sheet: rewriting {name} with {len(rows)} rows")
        ws = self._tab(name)
        ws.batch_clear([f"A2:Z{max(ws.row_count, 2)}"])
        if rows:
            if ws.row_count < len(rows) + 1:
                ws.add_rows(len(rows) + 1 - ws.row_count)
            ws.update(range_name="A2", values=rows, value_input_option="USER_ENTERED")

    async def append(self, rows: list[list]):
        await asyncio.to_thread(self._append, rows)

    async def refresh(self, records: list[dict]):
        await asyncio.to_thread(self._replace, "Staff", staff_rows(records))
        await asyncio.to_thread(self._replace, "Daily", daily_rows(records))
        await asyncio.to_thread(self._replace, "Ranks", rank_rows(records))


# ---------------------------------------------------------------- embeds
def base_embed(title: str, description: str | None = None, log: bool = False) -> discord.Embed:
    return style.embed(title, description, section=SECTION, log=log)


def overview_embed(records: list[dict], period: str, live: list[dict] | None = None) -> tuple[discord.Embed, dict]:
    t = together(records, period)
    e = base_embed(f"Staff activity | {period_label(period)}")
    e.add_field(name="Time in game", value=hm(t["game"]))
    e.add_field(name="Time on duty", value=f"{hm(t['duty'])} ({t['duty_share']:.0%})")
    e.add_field(name="Shifts", value=str(t["shifts"]))
    e.add_field(name="Staff active", value=f"{t['active']} of {t['staff']}")
    e.add_field(name="Average per active member", value=hm(t["avg_per_active"]))
    e.add_field(name="Average session", value=hm(t["avg_session"]))
    busiest = []
    if t["busiest_day"]:
        d, row = t["busiest_day"]
        busiest.append(f"Day: **{Date.fromisoformat(d).strftime('%a %d %b')}** ({hm(row['g'])}, {row['people']} staff)")
    if t["busiest_weekday"]:
        busiest.append(f"Weekday: **{t['busiest_weekday']}**")
    if t["busiest_hour"] is not None:
        busiest.append(f"Time: **{t['busiest_hour']:02d}:00 to {(t['busiest_hour'] + 1) % 24:02d}:00**")
    if busiest:
        e.add_field(name="Busiest", value="\n".join(busiest), inline=False)
    top = sorted(((person(r, period), r) for r in records), key=lambda x: -x[0]["game"])[:5]
    top = [f"{i}. **{r.get('name')}** {hm(s['game'])} ({hm(s['duty'])} on duty)" for i, (s, r) in enumerate(top, 1) if s["game"] > 0]
    if top:
        e.add_field(name="Most active", value="\n".join(top), inline=False)
    if live is not None:
        team = [p for p in live if p.get("team")]
        on = [p for p in team if p.get("duty")]
        e.add_field(name="Right now", value=f"{len(live)} staff in game, {len(team)} on the Staff team, {len(on)} on duty", inline=False)
    return e, t


def ranks_embed(records: list[dict], period: str) -> tuple[discord.Embed, list[dict]]:
    rows = by_rank(records, period)
    e = base_embed(f"Activity by rank | {period_label(period)}")
    for g in rows:
        e.add_field(
            name=f"{g['role']} (rank {g['rank']})",
            value=(f"{g['active']} of {g['members']} active\n"
                   f"{hm(g['game'])} in game, {hm(g['duty'])} on duty\n"
                   f"{g['shifts']} shifts, {hm(g['avg'])} each on average"
                   + (f"\nMost active: **{g['top']}**" if g["top"] and g["top_game"] > 0 else "")),
        )
    if not rows:
        e.description = "Nobody has been tracked yet. Staff show up here once they've been in game."
    return e, rows


# ---------------------------------------------------------------- the cog
class Activity(commands.GroupCog, group_name="activity", group_description="Staff activity from the game, with charts"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = ActivityStore()
        self.sheet = Sheet()
        self.data = jsonfile.load(DATA_FILE, {"last_report": "", "sheet_refreshed": 0, "log_read": 0})
        self.sheet_dirty = True   # the summary tabs need rewriting (also once when the bot starts)
        self.sheet_written = 0.0  # time.monotonic() of the last rewrite
        self.sheet_error = ""     # the last sheet problem printed, so it isn't printed every few seconds
        self.posted: set[str] = set()
        self.missing: dict[int, float] = {}  # log numbers not written yet: when first seen missing  # log batches already posted in the log channel
        super().__init__()

    async def cog_load(self):
        debug("starting up with these settings:")
        debug(f"  ROBLOX_API_KEY {'set (' + str(len(roblox.API_KEY)) + ' characters)' if roblox.API_KEY else 'NOT SET'}")
        debug(f"  universe {roblox.UNIVERSE_ID}, data stores {STORE} and {LOG_STORE}")
        debug(f"  report channel {REPORT_CHANNEL_ID or 'none'}, log channel {LOG_CHANNEL_ID or 'none'}")
        debug(f"  sheet {SHEET_ID or 'NOT SET'}, key file {SERVICE_ACCOUNT_FILE or 'NOT SET'} "
              f"({'found' if SERVICE_ACCOUNT_FILE and os.path.exists(SERVICE_ACCOUNT_FILE) else 'MISSING'} in {os.getcwd()}), "
              f"service account {service_email() if SERVICE_ACCOUNT_FILE else '-'}")
        debug(f"  gspread {'installed' if gspread else 'NOT INSTALLED'}, matplotlib {'installed' if plt else 'NOT INSTALLED'}, "
              f"sheet {'on' if self.sheet.enabled else 'off'}")
        if roblox.API_KEY:
            self.copy_log.start()
            self.weekly_report.start()
            if self.sheet.enabled:
                self.refresh_sheet.start()
        elif SHEET_ID or REPORT_CHANNEL_ID:
            print("[activity] ROBLOX_API_KEY isn't set, so activity can't be read from the game.")
        if SHEET_ID and not gspread:
            print("[activity] ACTIVITY_SHEET_ID is set but gspread isn't installed (pip install -r requirements.txt).")

    async def cog_unload(self):
        self.copy_log.cancel()
        self.weekly_report.cancel()
        self.refresh_sheet.cancel()

    def save(self):
        jsonfile.save(DATA_FILE, self.data)

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        original = getattr(error, "original", error)
        if isinstance(error, app_commands.CheckFailure):
            text = str(error)
        elif isinstance(original, roblox.ERRORS):
            text = f"Couldn't read activity from Roblox: {describe(original)}"
        else:
            print(f"[activity] {interaction.command and interaction.command.qualified_name}: {original!r}")
            debug_error(f"/{interaction.command and interaction.command.qualified_name}", original)
            text = "Something went wrong getting activity. Try again in a minute."
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)

    # ---------------- helpers
    async def send(self, interaction: discord.Interaction, embed: discord.Embed, chart: discord.File | None):
        if chart:
            embed.set_image(url=f"attachment://{chart.filename}")
            await interaction.followup.send(embed=embed, file=chart)
        else:
            await interaction.followup.send(embed=embed)

    async def find(self, interaction: discord.Interaction, member: discord.Member | None, username: str | None) -> dict | None:
        """the tracked record for a Discord member (verified, or a link Management made) or a Roblox name"""
        records = await self.store.staff()
        if username:
            name = username.strip().lstrip("@").lower()
            for r in records:
                if r.get("name", "").lower() == name or r.get("display", "").lower() == name:
                    return r
            found = await roblox.find_user(username)  # an old username still finds them
            return next((r for r in records if found and r.get("userId") == found[0]), None)
        member = member or interaction.user
        account = None
        try:
            from commands import hr
            account = await hr.roblox_account(interaction.guild_id, member)
        except ImportError:
            pass
        if account is None:
            found = await roblox.linked_account(interaction.guild_id, member.id)
            account = {"id": found[0]} if found else None
        if account is None:
            return None
        return next((r for r in records if r.get("userId") == int(account["id"])), None)

    # ---------------- commands
    @app_commands.command(name="profile", description="One person's activity with a daily chart (yours if you leave it blank)")
    @app_commands.describe(member="Someone in the server (uses their linked Roblox account)",
                           roblox_user="Or their Roblox username", period="How far back to look")
    @app_commands.rename(roblox_user="roblox")
    @app_commands.choices(period=PERIOD_CHOICES)
    @perms.staff_only()
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None,
                      roblox_user: str | None = None, period: str = "30d"):
        await interaction.response.defer()
        rec = await self.find(interaction, member, roblox_user)
        if not rec:
            who = roblox_user or (member or interaction.user).display_name
            await interaction.followup.send(
                f"No activity for **{who}**. They need to have been on the Staff team in game (and rank 30+) since "
                "tracking started, and for Discord members their Roblox account has to be linked with /verify.")
            return
        s, a = person(rec, period), person(rec, "all")
        e = base_embed(f"{rec.get('name')} | {period_label(period)}",
                       f"**{rec.get('role')}** (rank {rec.get('rank')})")
        e.add_field(name="Time in game", value=hm(s["game"]))
        e.add_field(name="Time on duty", value=f"{hm(s['duty'])} ({s['duty_share']:.0%})")
        e.add_field(name="Shifts", value=str(s["shifts"]))
        e.add_field(name="Sessions", value=str(s["sessions"]))
        e.add_field(name="Average session", value=hm(s["avg_session"]))
        e.add_field(name="Days active", value=str(s["days_active"]))
        e.add_field(name="All time", value=f"{hm(a['game'])} in game, {hm(a['duty'])} on duty, {a['shifts']} shifts", inline=False)
        e.add_field(name="Last seen", value=when(rec.get("lastSeen")))
        e.add_field(name="Tracked since", value=when(rec.get("firstSeen")))
        heat = heat_for(rec, period)
        totals_by_hour = [sum(heat[d][h] for d in range(7)) for h in range(24)]
        if any(totals_by_hour):
            peak = totals_by_hour.index(max(totals_by_hour))
            e.add_field(name="Usually on", value=f"around {peak:02d}:00")
        e.set_thumbnail(url=f"https://www.roblox.com/headshot-thumbnail/image?userId={rec.get('userId')}&width=150&height=150&format=png")
        names = day_list(period, [rec]) if period != "today" else day_list("7d", [rec])
        days = rec.get("days") or {}
        chart = await draw(chart_daily, f"{rec.get('name')}: hours per day", names,
                           [hours(days.get(d, {}).get("g", 0)) for d in names],
                           [hours(days.get(d, {}).get("d", 0)) for d in names])
        await self.send(interaction, e, chart)

    @app_commands.command(name="overview", description="Everyone's activity added up, with charts")
    @app_commands.describe(period="How far back to look")
    @app_commands.choices(period=PERIOD_CHOICES)
    @perms.staff_only()
    async def overview(self, interaction: discord.Interaction, period: str = "7d"):
        await interaction.response.defer()
        records = await self.store.staff()
        live = await self.store.live()
        e, t = overview_embed(records, period, live)
        chart = await draw(chart_overview, f"Staff hours per day | {period_label(period)}", t)
        await self.send(interaction, e, chart)

    @app_commands.command(name="ranks", description="Every group rank side by side, with a chart")
    @app_commands.describe(period="How far back to look")
    @app_commands.choices(period=PERIOD_CHOICES)
    @perms.staff_only()
    async def ranks(self, interaction: discord.Interaction, period: str = "7d"):
        await interaction.response.defer()
        e, rows = ranks_embed(await self.store.staff(), period)
        chart = await draw(chart_ranks, f"Hours by rank | {period_label(period)}", rows) if rows else None
        await self.send(interaction, e, chart)

    async def rank_choices(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        try:
            records = await self.store.staff()
        except roblox.ERRORS:
            return []
        roles = sorted({(r.get("rank", 0), r.get("role", "?")) for r in records}, reverse=True)
        return [app_commands.Choice(name=f"{role} (rank {rank})", value=str(rank))
                for rank, role in roles if current.lower() in role.lower()][:25]

    @app_commands.command(name="rank", description="Everyone on one group rank, with a chart")
    @app_commands.describe(rank="The group rank", period="How far back to look")
    @app_commands.autocomplete(rank=rank_choices)
    @app_commands.choices(period=PERIOD_CHOICES)
    @perms.staff_only()
    async def rank(self, interaction: discord.Interaction, rank: str, period: str = "7d"):
        await interaction.response.defer()
        records = await self.store.staff()
        members = [r for r in records if str(r.get("rank")) == rank.strip() or r.get("role", "").lower() == rank.strip().lower()]
        if not members:
            await interaction.followup.send("Nobody tracked on that rank yet. Pick one from the list.")
            return
        stats = sorted(((person(r, period), r) for r in members), key=lambda x: -x[0]["game"])
        role = members[0].get("role")
        g = by_rank(members, period)[0]
        e = base_embed(f"{role} | {period_label(period)}",
                       f"{g['active']} of {g['members']} active, {hm(g['game'])} in game, {hm(g['duty'])} on duty, "
                       f"{g['shifts']} shifts, {hm(g['avg'])} each on average")
        lines = [f"**{r.get('name')}** {hm(s['game'])} in game, {hm(s['duty'])} on duty, {s['shifts']} shifts, "
                 f"last seen {when(r.get('lastSeen'))}" for s, r in stats]
        e.add_field(name="Members", value="\n".join(lines)[:1024], inline=False)
        shown = stats[:20]
        chart = await draw(chart_bars, f"{role}: hours | {period_label(period)}", [r.get("name") for _, r in shown],
                           [hours(s["game"]) for s, _ in shown], "Hours in game", GAME_COLOUR,
                           [hours(s["duty"]) for s, _ in shown], "On duty")
        await self.send(interaction, e, chart)

    @app_commands.command(name="leaderboard", description="The most active staff, with a chart")
    @app_commands.describe(period="How far back to look", measure="What to rank people by")
    @app_commands.choices(period=PERIOD_CHOICES, measure=MEASURE_CHOICES)
    @perms.staff_only()
    async def leaderboard(self, interaction: discord.Interaction, period: str = "7d", measure: str = "game"):
        await interaction.response.defer()
        records = await self.store.staff()
        ranked = sorted(((person(r, period), r) for r in records), key=lambda x: -measure_of(x[0], measure))
        ranked = [(s, r) for s, r in ranked if measure_of(s, measure) > 0][:15]
        e = base_embed(f"Leaderboard | {MEASURES[measure]} | {period_label(period)}")
        if not ranked:
            e.description = "Nobody yet for this period."
            await interaction.followup.send(embed=e)
            return
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        fmt = (lambda s: f"{s['shifts']} shifts") if measure == "shifts" else (lambda s: hm(s[measure]))
        e.description = "\n".join(f"{medals.get(i, f'`{i:>2}`')} **{r.get('name')}** ({r.get('role')}) {fmt(s)}"
                                  for i, (s, r) in enumerate(ranked, 1))
        values = [s["shifts"] if measure == "shifts" else hours(s[measure]) for s, _ in ranked]
        chart = await draw(chart_bars, f"{MEASURES[measure]} | {period_label(period)}", [r.get("name") for _, r in ranked],
                           values, "Shifts" if measure == "shifts" else "Hours",
                           DUTY_COLOUR if measure == "duty" else GAME_COLOUR)
        await self.send(interaction, e, chart)

    @app_commands.command(name="heatmap", description="When staff are on, by weekday and hour (everyone, or one person)")
    @app_commands.describe(period="How far back to look", member="Just this person", roblox_user="Or their Roblox username")
    @app_commands.rename(roblox_user="roblox")
    @app_commands.choices(period=PERIOD_CHOICES)
    @perms.staff_only()
    async def heatmap(self, interaction: discord.Interaction, period: str = "30d",
                      member: discord.Member | None = None, roblox_user: str | None = None):
        await interaction.response.defer()
        if member or roblox_user:
            rec = await self.find(interaction, member, roblox_user)
            if not rec:
                await interaction.followup.send("No activity for them yet.")
                return
            heat, who = heat_for(rec, period), rec.get("name")
        else:
            heat, who = together(await self.store.staff(), period)["heat"], "All staff"
        e = base_embed(f"When {who} {'is' if member or roblox_user else 'are'} on | {period_label(period)}",
                       "Darker green = more hours in game at that time (UK time).")
        if not any(any(row) for row in heat):
            e.description = "No hours recorded for this period yet."
            await interaction.followup.send(embed=e)
            return
        chart = await draw(chart_heatmap, f"{who}: hours by weekday and time", heat)
        await self.send(interaction, e, chart)

    @app_commands.command(name="live", description="Staff in game right now: on duty, on the Staff team, or neither")
    @perms.staff_only()
    async def live(self, interaction: discord.Interaction):
        await interaction.response.defer()
        players = await self.store.live()
        e = base_embed("Staff in game right now")
        if not players:
            e.description = ("No staff are in game at the moment.\n"
                             "-# Staff show up a few seconds after they join. Only rank 30+ in the Roblox group count.")
            await interaction.followup.send(embed=e)
            return
        groups = (
            ("On duty", [p for p in players if p.get("team") and p.get("duty")]),
            ("On the Staff team, off duty", [p for p in players if p.get("team") and not p.get("duty")]),
            ("In game, not on the Staff team (not counted)", [p for p in players if not p.get("team")]),
        )
        e.description = (f"**{len(players)}** staff in game, **{len(groups[0][1]) + len(groups[1][1])}** on the Staff team, "
                         f"**{len(groups[0][1])}** on duty")
        for name, people in groups:
            if people:
                e.add_field(name=f"{name} ({len(people)})",
                            value="\n".join(f"**{p['name']}** ({p.get('role')})" for p in people)[:1024], inline=False)
        await interaction.followup.send(embed=e)

    @app_commands.command(name="inactive", description="Staff who haven't been in game for a while")
    @app_commands.describe(days="How many days counts as inactive (default 7)")
    @perms.staff_only()
    async def inactive(self, interaction: discord.Interaction, days: app_commands.Range[int, 1, 120] = 7):
        await interaction.response.defer()
        cutoff = time.time() - days * 86400
        quiet = sorted((r for r in await self.store.staff() if (r.get("lastSeen") or 0) < cutoff),
                       key=lambda r: (r.get("lastSeen") or 0))
        e = base_embed(f"Not in game for {days}+ days")
        if not quiet:
            e.description = "Everyone has been in game recently. 🎉"
        else:
            e.description = "\n".join(f"**{r.get('name')}** ({r.get('role')}) last seen {when(r.get('lastSeen'))}"
                                      for r in quiet)[:4000]
            style.set_note(e, f"{len(quiet)} people", SECTION)
        await interaction.followup.send(embed=e)

    @app_commands.command(name="sheet", description="(Management) The Google Sheet with the full activity log, updated now")
    @perms.management_only()
    async def sheet_cmd(self, interaction: discord.Interaction):
        if not self.sheet.enabled:
            await interaction.response.send_message(
                "The Google Sheet isn't set up. Add GOOGLE_SERVICE_ACCOUNT_FILE and ACTIVITY_SHEET_ID to config.json "
                "(see the Activity section of the README).", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            copied = await self.copy_log_once()
            await self.write_sheet()
        except Exception as e:
            self.sheet.forget()
            await interaction.followup.send(f"Couldn't update the sheet: {sheet_problem(e)}", ephemeral=True)
            return
        self.sheet_error = ""
        listed, read = self.store.last_read
        note = ""
        if listed == 0:
            note = ("\n⚠️ Roblox returned **no staff records** for universe "
                    f"`{roblox.UNIVERSE_ID}`, data store `{STORE}`. Check ROBLOX_UNIVERSE_ID is the game's universe ID "
                    "(10774935156) and that ROBLOX_API_KEY's data store permission covers this data store.")
        elif read < listed:
            note = f"\n⚠️ {listed - read} of {listed} staff records couldn't be read."
        await interaction.followup.send(
            f"Updated: {read} staff, {copied} new log entries. {self.sheet.url}{note}", ephemeral=True)

    # ---------------- background jobs
    async def copy_entry(self, key: str, value: dict | None, channel) -> int:
        """one log entry to the log channel and the sheet, then deleted in Roblox. Returns how many events."""
        events = (value or {}).get("events") or []
        debug(f"log: {key} has {len(events)} events: " + ", ".join(f"{e.get('name')} {e.get('e')}" for e in events[:10]))
        if events:
            if channel is not None and key not in self.posted:
                await self.post_events(channel, events)
                debug(f"log: posted {key} in #{getattr(channel, 'name', channel)}")
                self.posted.add(key)  # so a retry after a sheet error doesn't post it again
            if self.sheet.enabled:
                await self.sheet.append(log_rows(events))  # if this fails the entry stays and is tried again
        await self.store.delete(LOG_STORE, key)
        self.posted.discard(key)
        return len(events)

    async def copy_log_once(self) -> int:
        """copy new events from the game to the sheet and the log channel, then delete them in Roblox"""
        channel = self.bot.get_channel(LOG_CHANNEL_ID) if LOG_CHANNEL_ID else None
        if LOG_CHANNEL_ID and channel is None:
            debug(f"log channel {LOG_CHANNEL_ID} not found (wrong ID, or the bot can't see it)")
        keep = self.sheet.enabled or channel is not None
        copied = 0

        # numbered entries: log_<last read + 1> up to log_<counter>
        newest = int(((await self.store.get(LOG_STORE, "counter")) or {}).get("n", 0))
        last = int(self.data.get("log_read", 0))
        if last > newest:  # the counter was reset
            last = 0
        debug(f"log: counter is at {newest}, read up to {last}")
        for n in range(last + 1, newest + 1):
            key = f"log_{n}"
            value = await self.store.get(LOG_STORE, key)
            if value is None:
                # a server took this number but hasn't written it yet; skip it once it's clearly not coming
                first = self.missing.setdefault(n, time.monotonic())
                if time.monotonic() - first < 120:
                    debug(f"log: {key} not written yet, waiting for it")
                    break
                debug(f"log: {key} never arrived, skipping it")
            elif keep:
                copied += await self.copy_entry(key, value, channel)
            else:
                await self.store.delete(LOG_STORE, key)
            self.missing.pop(n, None)
            self.data["log_read"] = n
            self.save()

        # entries from servers still running the old game script (batch_<time>_<server>_<n>)
        try:
            keys = sorted(await self.store.keys(LOG_STORE, "batch_"),
                          key=lambda k: (int(k.split("_")[1]) if k.split("_")[1].isdigit() else 0, k))
        except roblox.ERRORS as e:
            debug(f"log: searching for old batch_ entries failed ({describe(e)})")
            keys = []
        if keys:
            debug(f"log: {len(keys)} old batch_ entries waiting")
        for key, value in await self.store.get_many(LOG_STORE, keys):
            if keep:
                copied += await self.copy_entry(key, value, channel)
            else:
                part = key.split("_")[1]
                if part.isdigit() and int(part) < time.time() - OLD_LOG_DAYS * 86400:
                    await self.store.delete(LOG_STORE, key)
        return copied

    async def post_events(self, channel, events: list[dict]):
        icons = {"join": "📥", "leave": "📤", "duty_on": "🟢", "duty_off": "🔴"}
        lines = []
        for e in sorted(events, key=lambda e: e.get("t", 0)):
            extra = f" after {hm(e['secs'])}" if e.get("secs") is not None else ""
            lines.append(f"{icons.get(e.get('e'), '•')} <t:{int(e.get('t', 0))}:t> **{e.get('name')}** "
                         f"({e.get('role')}) {EVENT_NAMES.get(e.get('e'), e.get('e')).lower()}{extra}")
        for i in range(0, len(lines), 20):
            try:
                await channel.send(embed=base_embed("Activity log", "\n".join(lines[i:i + 20]), log=True))
            except discord.HTTPException as err:
                print(f"[activity] couldn't post to the log channel: {err}")

    def report_read(self, batches: int | None = None):
        """print what was read from Roblox when it changes, so an empty sheet has an explanation"""
        listed, read = self.store.last_read
        summary = (listed, read)
        if summary != getattr(self, "_last_summary", None):
            self._last_summary = summary
            where = f"universe {roblox.UNIVERSE_ID}, data store {STORE}"
            if listed == 0:
                print(f"[activity] Roblox returned no staff records ({where}). Staff appear after they've been "
                      "on the Staff team in game; if they have, check ROBLOX_UNIVERSE_ID and the API key's data store access.")
            else:
                print(f"[activity] read {read} of {listed} staff records from Roblox ({where}).")

    async def write_sheet(self):
        debug("Sheet: updating the Staff, Daily and Ranks tabs")
        await self.sheet.refresh(await self.store.staff(fresh=True))
        debug("Sheet: all tabs updated")
        self.report_read()
        self.sheet_dirty = False
        self.sheet_written = time.monotonic()
        self.data["sheet_refreshed"] = time.time()
        self.save()

    def report_sheet(self, err: Exception | None):
        """print sheet problems once (not every few seconds), and say when it works again"""
        if err is None:
            if self.sheet_error:
                print("[activity] the Google Sheet is working again.")
            self.sheet_error = ""
            return
        self.sheet.forget()
        problem = sheet_problem(err)
        if problem != self.sheet_error:
            print(f"[activity] couldn't update the Google Sheet: {problem}")
            self.sheet_error = problem

    @tasks.loop(seconds=SYNC_EVERY)
    async def copy_log(self):
        """every few seconds: copy anything new from the game, and rewrite the sheet's tabs if it changed"""
        if self.sheet_error and time.monotonic() - self.sheet_written < SHEET_GAP:
            debug("sync: waiting before trying the sheet again")
            return  # the sheet is broken: don't hammer Google, try again in a bit
        try:
            if await self.copy_log_once():
                self.sheet_dirty = True
        except roblox.ERRORS as e:
            print(f"[activity] couldn't read the log from Roblox: {describe(e)}")
            debug_error("reading the log from Roblox", e)
            return
        except Exception as e:  # keep the loop alive; it tries again shortly
            self.sheet_written = time.monotonic()
            self.report_sheet(e)
            debug_error("copying the log", e)
            return
        if self.sheet.enabled and self.sheet_dirty and time.monotonic() - self.sheet_written >= SHEET_GAP:
            try:
                await self.write_sheet()
                self.report_sheet(None)
            except roblox.ERRORS as e:
                self.sheet_written = time.monotonic()  # wait SHEET_GAP before reading everyone again
                print(f"[activity] couldn't read activity from Roblox: {describe(e)}")
                debug_error("reading staff records from Roblox", e)
            except Exception as e:
                self.sheet_written = time.monotonic()  # wait SHEET_GAP before trying again
                self.report_sheet(e)
                debug_error("updating the sheet", e)
        elif self.sheet_dirty:
            debug(f"sync: sheet update due in {max(0, SHEET_GAP - (time.monotonic() - self.sheet_written)):.0f}s")

    @tasks.loop(minutes=5)
    async def refresh_sheet(self):
        """time on the team keeps adding up between events, so the tabs are also rewritten every 5 minutes"""
        self.sheet_dirty = True

    @tasks.loop(minutes=10)
    async def weekly_report(self):
        now = dates.now()
        week = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
        if not REPORT_CHANNEL_ID or now.weekday() != 0 or now.hour < 9 or self.data.get("last_report") == week:
            return
        channel = self.bot.get_channel(REPORT_CHANNEL_ID)
        if channel is None:
            return
        try:
            records = await self.store.staff(fresh=True)
            e, t = overview_embed(records, "7d")
            e.title = "Weekly activity report | last 7 days"
            chart = await draw(chart_overview, "Staff hours per day | last 7 days", t)
            if chart:
                e.set_image(url=f"attachment://{chart.filename}")
            await channel.send(embed=e, file=chart) if chart else await channel.send(embed=e)
            re, rows = ranks_embed(records, "7d")
            chart = await draw(chart_ranks, "Hours by rank | last 7 days", rows) if rows else None
            if chart:
                re.set_image(url=f"attachment://{chart.filename}")
            await channel.send(embed=re, file=chart) if chart else await channel.send(embed=re)
            self.data["last_report"] = week
            self.save()
        except Exception as e:
            print(f"[activity] weekly report failed: {e}")

    @copy_log.before_loop
    @refresh_sheet.before_loop
    @weekly_report.before_loop
    async def ready(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Activity(bot))

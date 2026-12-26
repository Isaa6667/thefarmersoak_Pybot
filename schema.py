"""
Every setting in config.json: what it's called, what kind of thing it is and its default.

The dashboard draws its forms from this and checks what's saved against it, so to add a setting
you add one line here and read it with settings.get("section")["name"] or settings.text("NAME").

Settings in CAPITALS sit at the top of config.json. The others are inside their section.
Secrets (the bot token and API keys) never go in here: they stay in .env.
"""
import re
from dataclasses import dataclass, field

SNOWFLAKE = re.compile(r"\d{15,21}")


@dataclass
class Field:
    name: str
    kind: str       # bool, number, text, long, choice, words, role, roles, channel, channels, category, types, tags, lines, modules
    label: str
    default: object = ""
    help: str = ""
    low: int = 0
    high: int = 1_000_000_000_000
    choices: dict = field(default_factory=dict)


@dataclass
class Section:
    key: str
    title: str
    about: str
    fields: list
    restart: bool = False   # the bot only reads these when it starts
    flat: bool = False      # at the top of config.json instead of inside "key"


QUESTION = {"label": "What do you need help with?", "long": True, "required": True}

TICKET_TYPES = [
    {"id": "support", "name": "General support", "description": "Questions and help",
     "category_id": "", "staff_role_ids": [], "welcome": "", "questions": [QUESTION]},
    {"id": "report", "name": "Report a player", "description": "Someone breaking the rules",
     "category_id": "", "staff_role_ids": [], "welcome": "Please post any screenshots or clips you have.",
     "questions": [{"label": "Who are you reporting?", "long": False, "required": True},
                   {"label": "What happened?", "long": True, "required": True}]},
    {"id": "appeal", "name": "Appeal a ban", "description": "Game or Discord bans",
     "category_id": "", "staff_role_ids": [], "welcome": "",
     "questions": [{"label": "Your Roblox username", "long": False, "required": True},
                   {"label": "Why should it be lifted?", "long": True, "required": True}]},
]

PANEL_TITLE = "The Farmers Oak | Support Centre"
PANEL_TEXT = """Welcome to The Farmers Oak Support Centre!

Need assistance? Open a support ticket using the button below.

Our team can help with:
\u2022 General enquiries
\u2022 Customer support
\u2022 Staff assistance
\u2022 Complaints and feedback
\u2022 Management enquiries

Please provide as much information as possible when opening your ticket.

Our team will respond as soon as possible."""
CLOSE_REASONS = [
    "Your enquiry has been successfully resolved.",
    "The customer no longer requires support.",
    "No response was received from the ticket creator.",
    "This enquiry has already been raised in another ticket.",
    "The requested information has been provided.",
    "The ticket creator has requested that their enquiry be withdrawn.",
    "The ticket has been closed following a management or staff decision.",
    "The ticket has been closed due to inappropriate behaviour.",
    "The ticket has been closed for another reason.",
]
# {user} is whoever opened the ticket, {staff} is whoever sends the reply
TAGS = {
    "greeting": "Hello {user},\n\nThank you for contacting The Farmers Oak Support Centre. My name is {staff} and I will be "
                "assisting you today.\n\nHow may I help you?",
    "more info": "Hello {user},\n\nSo that we can look into this further, please provide as much detail as possible, including "
                 "any usernames, dates and screenshots that may be relevant.",
    "investigating": "Hello {user},\n\nThank you for the information provided. We are currently looking into your enquiry and "
                     "will update you as soon as possible.",
    "escalated": "Hello {user},\n\nYour enquiry has been passed to a senior member of the team for review. They will respond "
                 "to you in this ticket as soon as they are available.",
    "delay": "Hello {user},\n\nWe apologise for the delay in responding. Your enquiry is important to us and a member of the "
             "team will be with you as soon as possible.",
    "follow up": "Hello {user},\n\nWe have not yet received a response from you. Please let us know whether you still require "
                 "assistance, otherwise this ticket may be closed.",
    "apply": "Hello {user},\n\nThank you for your interest in joining The Farmers Oak team. You can apply on our website:\n"
             "https://thefarmersoak.co.uk/apply\n\nPlease select either the **Trainee** or **Management** application and answer "
             "every question in as much detail as possible. You will need your Roblox username, Discord username and Discord "
             "user ID. Applicants must be 13 or over.\n\nWe wish you the best of luck with your application.",
    "conduct": "Hello {user},\n\nPlease remain respectful towards our team. Continued inappropriate behaviour may result in "
               "this ticket being closed.",
    "anything else": "Hello {user},\n\nIs there anything else we can assist you with today?",
    "closing": "Hello {user},\n\nThank you for contacting The Farmers Oak. As your enquiry has now been dealt with, this ticket "
               "will be closed shortly. We hope to see you at the pub soon.",
}
# what the panel said before. A config.json that still has these gets the new wording.
OLD_PANEL = {"panel_title": "Need a hand?", "panel_text": "Pick what it's about and we'll open a private channel for you."}

GAME = "https://www.roblox.com/games/122905746336727/The-Farmers-Oak"

SECTIONS = [
    Section("roles", "Roles", "Who can do what. Higher ranks can do everything below them.", [
        Field("LANDLORD_ROLE_ID", "roles", "Landlord", [], "The only people who can open this dashboard, along with the server owner."),
        Field("MANAGEMENT_ROLE_ID", "roles", "Management", []),
        Field("MOD_ROLE_ID", "roles", "Moderators", []),
        Field("STAFF_ROLE_ID", "roles", "Staff", []),
    ], flat=True),
    Section("channels", "Channels", "Where the bot posts things.", [
        Field("MOD_LOG_CHANNEL_ID", "channel", "Moderation log"),
        Field("HR_LOG_CHANNEL_ID", "channel", "HR log"),
        Field("BOOKINGS_CHANNEL_ID", "channel", "New and cancelled bookings"),
        Field("RESERVATIONS_CHANNEL_ID", "channel", "Where guests book tables", "1581081799965286503"),
        Field("SUGGESTIONS_CHANNEL_ID", "channel", "Suggestions"),
        Field("LOA_CHANNEL_ID", "channel", "Leave requests"),
        Field("LOA_ROLE_ID", "role", "Role while on leave"),
        Field("SHIFT_CHANNEL_ID", "channel", "Shift announcements"),
        Field("PROMOTIONS_CHANNEL_ID", "channel", "Promotions"),
        Field("PORTAL_LOG_CHANNEL_ID", "channel", "Staff portal actions", help="Blank uses the HR log."),
        Field("ACTIVITY_CHANNEL_ID", "channel", "Weekly activity report"),
        Field("ACTIVITY_LOG_CHANNEL_ID", "channel", "Live activity log"),
        Field("LOYALTY_LOG_CHANNEL_ID", "channel", "Loyalty point changes"),
    ], restart=True, flat=True),
    Section("tickets", "Tickets", "Private channels between a member and staff. Post the panel once with /ticket panel.", [
        Field("status", "choice", "Ticket status", "open", "Shown on the panel. Closed stops new tickets; ones already open carry on.",
              choices={"open": "Green: open", "busy": "Amber: busy, replies may be slow", "closed": "Red: closed"}),
        Field("types", "types", "Ticket types", TICKET_TYPES, "Up to 10. With no staff roles picked, Moderators handle it. Management can always see every ticket."),
        Field("panel_title", "text", "Panel title", PANEL_TITLE),
        Field("panel_text", "long", "Panel text", PANEL_TEXT),
        Field("panel_image", "text", "Panel picture", "web/ticket-panel.jpg", "A picture in the web folder, or an https link. Blank for none."),
        Field("panel_layout", "choice", "Panel layout", "single",
              choices={"single": "One Open Ticket button", "buttons": "A button for each type", "dropdown": "A dropdown"}),
        Field("log_channel_id", "channel", "Transcripts and ticket log", help="Keep this private: transcripts hold what people wrote."),
        Field("category_id", "category", "Category for new tickets", help="A ticket type can have its own instead."),
        Field("max_open", "number", "Open tickets per person", 1, low=1, high=10),
        Field("ping_on_open", "bool", "Ping the member and staff when a ticket opens", False),
        Field("members_can_close", "bool", "Members can close their own ticket", True),
        Field("ask_rating", "bool", "Ask for a rating afterwards", True),
        Field("autoclose_hours", "number", "Close after this many hours without a reply", 0,
              "Only counts while staff are waiting on the member, who gets a warning a day before. 0 turns it off.", high=2000),
        Field("close_reasons", "lines", "Close reasons", CLOSE_REASONS, "One per line, up to 24. Staff pick from these when closing a ticket."),
        Field("tags", "tags", "Saved replies", TAGS, "Staff post these with /tags. {user} becomes the ticket creator and {staff} the sender."),
    ]),
    Section("security", "Security", "Protects the server from spam, raids and rogue staff accounts.", [
        Field("enabled", "bool", "Security is on", True),
        Field("test_mode", "bool", "Test mode", True,
              "Only reports what it would have done. Turn this off when you're happy, or nothing is protected."),
        Field("log_channel_id", "channel", "Security log", help="Blank uses the moderation log."),
        Field("trusted_role_ids", "roles", "Skip the message filters for", [], "Moderators and up are always skipped."),
        Field("ignored_channel_ids", "channels", "Channels without message filters", [], "Tickets and ticket categories are always skipped."),
        Field("timeout_minutes", "number", "Timeout for spam, in minutes", 10, "0 only deletes the messages.", high=40320),
        Field("spam_messages", "number", "Spam: this many messages", 7, "0 turns it off.", high=100),
        Field("spam_seconds", "number", "... within this many seconds", 5, low=1, high=60),
        Field("max_mentions", "number", "Most people or roles in one message", 6, "0 turns it off.", high=100),
        Field("block_invites", "bool", "Delete invites to other servers", True),
        Field("block_links", "bool", "Delete links", False),
        Field("allowed_domains", "words", "Links that are always fine",
              ["roblox.com", "thefarmersoak.co.uk", "discord.com", "tenor.com"]),
        Field("blocked_words", "words", "Blocked words", [], "Matches whole words."),
        Field("raid_joins", "number", "Raid: this many joins", 8, "0 turns it off.", high=500),
        Field("raid_seconds", "number", "... within this many seconds", 15, low=1, high=600),
        Field("raid_minutes", "number", "Kick new joins for this many minutes after", 10, low=1, high=1440),
        Field("min_account_days", "number", "Kick accounts younger than this many days", 0, "0 turns it off.", high=365),
        Field("nuke_actions", "number", "Rogue staff: this many bans, kicks or deletions", 5,
              "Counts bans, kicks, and channels, roles and webhooks deleted or webhooks made. Whoever did it loses their roles. "
              "0 turns it off.", high=100),
        Field("nuke_seconds", "number", "... within this many seconds", 30, low=5, high=3600),
        Field("nuke_trusted_role_ids", "roles", "Never act on", [], "The server owner is always skipped."),
        Field("block_bots", "bool", "Kick bots that weren't added by a Landlord", True),
    ]),
    Section("verify", "Verification", "Links Discord members to their Roblox account.", [
        Field("method", "choice", "How people verify", "bloxlink", "Bloxlink has to stay in the server, with BLOXLINK_API_KEY in .env. "
              "Without a key it uses the Roblox About instead.",
              choices={"bloxlink": "Through Bloxlink", "about": "Words in their Roblox About (no Bloxlink needed)"}),
        Field("panel_title", "text", "Panel title", "Verify your Roblox account"),
        Field("panel_text", "long", "Panel text", "Link your Roblox account to get into the rest of the server."),
        Field("verified_role_id", "role", "Role for verified members"),
        Field("unverified_role_id", "role", "Role until they verify", help="Given on joining, removed once verified."),
        Field("nickname", "text", "Nickname", "{roblox}",
              "{roblox} is their username, {display} their Roblox display name. Blank leaves nicknames alone."),
        Field("log_channel_id", "channel", "Verification log"),
    ]),
    Section("game", "Roblox and game", "Bookings, group ranks and roles that follow Roblox.", [
        Field("ROBLOX_UNIVERSE_ID", "text", "Universe ID", "10774935156"),
        Field("ROBLOX_GROUP_ID", "text", "Group ID", "972666931"),
        Field("GAME_LINK", "text", "Game link", GAME),
        Field("ROLE_SYNC_GROUP", "text", "Roles by group rank", help="Rank number:role ID, separated by commas. Like 30:1111, 70:2222"),
        Field("ROLE_SYNC_LOYALTY", "text", "Roles by loyalty tier", help="Like Silver:1111, Gold:2222"),
        Field("ROLE_SYNC_MINUTES", "number", "Minutes between role syncs", 60, low=10, high=10080),
        Field("PUBLIC_BOOKINGS", "bool", "Anyone can book", True, "Off means only staff can."),
        Field("BOOKING_REMINDER_MINUTES", "number", "Remind guests this many minutes before", 60, "0 turns it off.", high=10080),
        Field("PRESENCE_SECONDS", "number", "Seconds between status changes", 30, low=15, high=3600),
        Field("PRESENCE_EXTRA", "text", "Extra status lines", help="Split with |"),
        Field("ACTIVITY_SHEET_ID", "text", "Activity Google Sheet ID"),
        Field("GOOGLE_SERVICE_ACCOUNT_FILE", "text", "Google service account file"),
        Field("ACTIVITY_DEBUG", "bool", "Print activity steps in the console", True),
    ], restart=True, flat=True),
    Section("system", "System", "How the bot itself runs.", [
        Field("DISABLED_MODULES", "modules", "Parts of the bot to switch off", []),
        Field("PORTAL_URL", "text", "Website address", "https://thefarmersoak.co.uk"),
        Field("DASHBOARD_PORT", "number", "Dashboard port", 0, "0 uses the port your host gives the bot, or 8080.", high=65535),
        Field("DASHBOARD_URL", "text", "Dashboard address",
              help="Blank works it out. Set it if you put the dashboard behind https, like https://dash.example.com"),
    ], restart=True, flat=True),
]

BY_KEY = {s.key: s for s in SECTIONS}
FLAT = {f.name: f for s in SECTIONS if s.flat for f in s.fields}
FLAT["GUILD_ID"] = Field("GUILD_ID", "text", "Server ID")


class Invalid(ValueError):
    """what someone typed isn't allowed. The message is shown to them."""


def _ids(value) -> list[str]:
    parts = value if isinstance(value, list) else str(value or "").replace(" ", "").split(",")
    return list(dict.fromkeys(str(p) for p in parts if str(p)))


def _text(value, limit: int) -> str:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise Invalid("should be text")
    value = str(value).strip()
    if len(value) > limit:
        raise Invalid(f"is too long (the most is {limit} characters)")
    return value


def _number(value, low: int, high: int) -> int:
    try:
        n = int(str(value).strip())
    except ValueError:
        raise Invalid("should be a whole number")
    if not low <= n <= high:
        raise Invalid(f"should be between {low} and {high}")
    return n


def _bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes", "on")


def _snowflakes(value) -> list[str]:
    ids = _ids(value)
    if any(not SNOWFLAKE.fullmatch(i) for i in ids):
        raise Invalid("has something that isn't a Discord ID")
    return ids


def _types(value) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= 10:
        raise Invalid("needs between 1 and 10 ticket types")
    out, seen = [], set()
    for t in value:
        if not isinstance(t, dict):
            raise Invalid("has a broken ticket type")
        name = _text(t.get("name", ""), 60)
        if not name:
            raise Invalid("has a type with no name")
        # the id is what panel buttons carry, so it's kept when a type is renamed
        key = re.sub(r"[^a-z0-9]+", "-", str(t.get("id") or name).lower()).strip("-")[:40] or "type"
        base, n = key, 2
        while key in seen:
            key, n = f"{base}-{n}", n + 1
        seen.add(key)
        questions = []
        for q in t.get("questions") or []:
            label = _text(q.get("label", "") if isinstance(q, dict) else "", 45)
            if label:
                questions.append({"label": label, "long": _bool(q.get("long", False)), "required": _bool(q.get("required", True))})
        if len(questions) > 5:
            raise Invalid(f"has too many questions on {name} (Discord allows 5)")
        category = _snowflakes(t.get("category_id", ""))
        out.append({"id": key, "name": name, "description": _text(t.get("description", ""), 100), "category_id": category[0] if category else "",
                    "staff_role_ids": _snowflakes(t.get("staff_role_ids", [])),
                    "welcome": _text(t.get("welcome", ""), 1000), "questions": questions})
    return out


def _tags(value) -> dict:
    if not isinstance(value, dict) or len(value) > 50:
        raise Invalid("can have up to 50 saved replies")
    out = {}
    for name, body in value.items():
        name, body = _text(name, 50).lower(), _text(body, 1900)
        if name and body:
            out[name] = body
    return out


def clean(f: Field, value):
    """the value in the shape config.json keeps it in, or Invalid if it isn't allowed"""
    if f.kind == "bool":
        return _bool(value)
    if f.kind == "number":
        return f.default if value == "" else _number(value, f.low, f.high)
    if f.kind in ("role", "channel", "category"):
        # 0 was how .env files said "none"
        ids = [] if str(value).strip() == "0" else _snowflakes(value)
        return ids[0] if ids else ""
    if f.kind in ("roles", "channels"):
        return _snowflakes(value)
    if f.kind == "choice":
        if value not in f.choices:
            raise Invalid("isn't one of the choices")
        return value
    if f.kind == "words":
        parts = value if isinstance(value, list) else str(value).split(",")
        return list(dict.fromkeys(w for w in (_text(p, 100).lower() for p in parts) if w))[:500]
    if f.kind == "lines":
        lines = value if isinstance(value, list) else str(value).split("\n")
        lines = list(dict.fromkeys(line for line in (_text(v, 100) for v in lines) if line))
        if len(lines) > 24:  # Discord lists hold 25, and one is for writing your own
            raise Invalid("can have up to 24 lines")
        return lines
    if f.kind == "modules":
        return [m.removesuffix(".py") for m in _ids(value) if re.fullmatch(r"\w+(\.py)?", m)]
    if f.kind == "types":
        return _types(value)
    if f.kind == "tags":
        return _tags(value)
    return _text(value, 2000 if f.kind == "long" else 1000)

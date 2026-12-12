"""
DevJsk - Developer Commands (Owner Only)
Components V2, black accent. Help panel follows the Lumen help UI.

Includes:
  * dev panel (dropdown categories + search)
  * restart that reports "Bot Restarted" + how long it took
  * user blacklist  (can't use Lumen, can't add Lumen)
  * server blacklist (Lumen leaves / refuses to stay)
  * dev antinuke list   -> servers using Lumen's antinuke
  * dev automod rules   -> how many automod rules are loaded
"""
import discord
from discord.ext import commands
from discord import ui
import asyncio
import atexit
import contextlib
import collections
import inspect
import io
import json
import math
import os
import platform
import shlex
import sqlite3
import sys
import tempfile
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path
from io import StringIO

# ── Optional imports ──────────────────────────────────────────────────────────
try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

try:
    import aiosqlite
    HAS_AIOSQLITE = True
except ImportError:
    HAS_AIOSQLITE = False

# ── Emojis ────────────────────────────────────────────────────────────────────
from utils.config import BOT_NAME, DEVELOPER_ID, OWNER_IDS, add_developer, remove_developer
from brand.emojis import E as _EMGR
import re as _re

# Local key -> central emojis.json key (sourced from brand/emojis.py)
_LOCAL_KEY_MAP = {
    "success": "SUCCESS",
    "error": "ERROR",
    "reload": "RELOAD",
    "info": "INFO",
    "dot": "DOT",
    "bot": "BOT_ICON",
    "stats": "STATS",
    "ping": "PING",
    "ram": "RAM",
    "cpu": "CPU",
    "timer": "CLOCK",
    "python": "PYTHON",
    "discord": "DISCORD_ICO",
    "code": "CODE",
    "terminal": "TERMINAL",
    "db": "DB",
    "shutdown": "SHUTDOWN",
    "user": "USER",
    "channel": "CHANNEL",
    "settings": "SETTINGS",
    "trash": "TRASH",
    "load": "LOAD",
    "unload": "UNLOAD",
}



def E(key: str) -> discord.PartialEmoji:
    """Returns a discord.PartialEmoji for buttons/select options."""
    s = _EMGR[_LOCAL_KEY_MAP.get(key, key.upper())]
    m = _re.match(r'<(a)?:([A-Za-z0-9_]+):(\d+)>', s)
    if m:
        return discord.PartialEmoji(name=m.group(2), id=int(m.group(3)), animated=bool(m.group(1)))
    return discord.PartialEmoji(name=s)  # Unicode fallback


def ES(key: str) -> str:
    """Returns the raw emoji string for text/embeds."""
    return _EMGR[_LOCAL_KEY_MAP.get(key, key.upper())]


# Arrow used in panel text (cogs load after the emoji sync, so this is the uploaded one).
ARROW = _EMGR["ARROW"]


# ── Config ────────────────────────────────────────────────────────────────────
DEVELOPER_IDS = OWNER_IDS  # same shared set: adding a dev here applies bot-wide

DEFAULT_ACCENT = discord.Colour(0xE0C3FC)
DB_DIR = Path("db")
DB_PATH = DB_DIR / "core.db"
RESTART_FILE = DB_DIR / "restart.json"

# Banner shown on top of the dev panel (optional - panel works without it).
HELP_BANNER = Path("assets/devjsk_banner.png")

# `dev py/pyi/sh/run/sql/sudo` can be switched off with ENABLE_DEV_EXEC=false in .env
DEV_EXEC_ENABLED = os.getenv("ENABLE_DEV_EXEC", "true").strip().lower() in {"1", "true", "yes", "on"}
_EXEC_COMMANDS = {"dev py", "dev pyi", "dev sh", "dev run", "dev sql", "dev sudo"}


def _redact(text: str) -> str:
    """Keep the bot token and other secrets out of dev output."""
    for key in ("DISCORD_TOKEN", "LAVALINK_PASSWORD"):
        secret = os.getenv(key)
        if secret and len(secret) > 6:
            text = text.replace(secret, "[REDACTED]")
    return text

# `dev get` parsing: <:name:id> / <a:name:id> tags, or bare emoji IDs
_EMOJI_TAG_RE = _re.compile(r"<(a?):([A-Za-z0-9_]{2,32}):(\d{15,21})>")
_EMOJI_ID_RE = _re.compile(r"(?<!\d)\d{15,21}(?!\d)")

# DB auto-detection (antinuke / automod lookups)
_GUILD_COLS = ("guild_id", "guildid", "guild", "server_id", "serverid")
_ENABLED_COLS = ("enabled", "enable", "is_enabled", "active", "is_active",
                 "status", "state", "toggle", "antinuke", "anti_nuke")
_FALSY = ("0", "false", "off", "disabled", "no", "none", "null", "")
_SKIP_TOKENS = {
    "whitelist", "whitelisted", "wl", "log", "logs", "history", "cache", "bypass",
    "punishment", "punishments", "backup", "backups", "audit", "trusted", "extra",
    "immune", "owners", "admins",
}


def _ensure_db_dir():
    DB_DIR.mkdir(exist_ok=True)


def _q(name: str) -> str:
    """Escape an SQLite identifier (used inside double quotes)."""
    return name.replace('"', '""')


BOT_SLUG = "".join(ch for ch in BOT_NAME.lower() if ch.isalnum()) or "bot"
AUTOMOD_BADGE_GOAL = 100          # rules the app must own for Discord's "Uses AutoMod" badge
AUTOMOD_BADGE_FLAG = 1 << 6       # APPLICATION_AUTO_MODERATION_RULE_CREATE_BADGE
KEY_PERMISSIONS = (               # what Lumen's modules need, in the order they matter
    "administrator", "manage_guild", "moderate_members", "ban_members", "kick_members",
    "manage_roles", "manage_channels", "manage_messages", "manage_webhooks",
    "view_audit_log", "manage_nicknames", "manage_emojis_and_stickers",
)


def _bar(done: int, total: int, width: int = 10) -> str:
    done = max(0, min(done, total))
    filled = round(width * done / total) if total else 0
    return "█" * filled + "░" * (width - filled)


def _make_backup() -> tuple[io.BytesIO, int]:
    """Consistent copy of every db/*.db (SQLite backup API, safe while the bot is running)."""
    buf, count = io.BytesIO(), 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf, tempfile.TemporaryDirectory() as tmp:
        for path in sorted(DB_DIR.glob("*.db")):
            dst = Path(tmp) / path.name
            src = sqlite3.connect(str(path))
            try:
                out = sqlite3.connect(str(dst))
                try:
                    src.backup(out)
                finally:
                    out.close()
            finally:
                src.close()
            zf.write(dst, path.name)
            count += 1
    buf.seek(0)
    return buf, count


def _tail(path: Path, lines: int) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return "".join(collections.deque(f, maxlen=lines))


# ── CV2 Builders ──────────────────────────────────────────────────────────────
def _err(text: str) -> ui.LayoutView:
    v = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES('error')} {text}"))
    v.add_item(c)
    return v


def _ok(text: str) -> ui.LayoutView:
    v = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES('success')} {text}"))
    v.add_item(c)
    return v


def _info(title: str, body: str, emoji_key: str = "info") -> ui.LayoutView:
    v = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES(emoji_key)} **{title}**"))
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(body))
    v.add_item(c)
    return v


def _code_view(title: str, code: str, lang: str = "py", emoji_key: str = "code") -> ui.LayoutView:
    v = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES(emoji_key)} **{title}**"))
    c.add_item(ui.Separator())
    code = _redact(code)
    truncated = code[:3800]
    if len(code) > 3800:
        truncated += f"\n\n... (truncated, {len(code) - 3800} chars more)"
    c.add_item(ui.TextDisplay(f"```{lang}\n{truncated}\n```"))
    v.add_item(c)
    return v


def _fmt_took(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 60:
        return f"{seconds:.2f}s"
    m, s = divmod(int(seconds), 60)
    return f"{m}m {s}s"


async def _dev_only(interaction: discord.Interaction) -> bool:
    if interaction.user.id in DEVELOPER_IDS:
        return True
    await interaction.response.send_message("This panel isn't for you.", ephemeral=True)
    return False


# ── Help categories ───────────────────────────────────────────────────────────
# (key, label, emoji_key, description, [(syntax, description), ...])
# `{p}` is replaced with the current prefix.
CATEGORIES = [
    ("info", "Info & Status", "info", "Bot stats, latency and system details", [
        ("dev botinfo", "Full bot statistics"),
        ("dev ping", "Latency breakdown"),
        ("dev uptime", "Bot uptime"),
        ("dev sys", "System info"),
        ("dev rtt", "Round-trip latency"),
    ]),
    ("control", "Bot Control", "settings", "Restart, shutdown, presence and sync", [
        ("dev restart", "Restart the bot (reports how long it took)"),
        ("dev shutdown", "Shut the bot down"),
        ("dev setgame <text>", "Change activity"),
        ("dev setstatus <status>", "Change status"),
        ("dev sync", "Sync slash commands"),
    ]),
    ("ext", "Extensions", "load", "Load, unload and reload cogs", [
        ("dev load <ext>", "Load a cog"),
        ("dev unload <ext>", "Unload a cog"),
        ("dev reload <ext|~>", "Reload one cog, or all with `~`"),
        ("dev listcogs", "List all cogs"),
    ]),
    ("code", "Code & Shell", "python", "Run Python and shell commands", [
        ("dev py <code>", "Execute Python"),
        ("dev pyi <expr>", "Inspect an expression"),
        ("dev sh <cmd>", "Shell command (30s limit)"),
        ("dev run <cmd>", "Run on the host, 5 min (`pip install ...` works)"),
    ]),
    ("db", "Database", "db", "Inspect and query the databases", [
        ("dev sql <query>", "Run SQL on core.db"),
        ("dev dbinfo", "List all DB files"),
    ]),
    ("guild", "Guild Tools", "discord", "Servers the bot is in", [
        ("dev guilds", "List all guilds"),
        ("dev guildinfo <id>", "Guild info"),
        ("dev leaveserver <id>", "Leave a guild"),
        ("dev generate invite <id> [hours]", "Create an invite to a server"),
        ("dev announce <msg>", "DM all server owners"),
        ("dev findguild <name>", "Search servers by name"),
        ("dev perms <id>", "Check the bot's key permissions in a server"),
    ]),
    ("user", "User Tools", "user", "Look up and message users", [
        ("dev userinfo <id>", "User lookup"),
        ("dev dm <id> <msg>", "DM any user"),
    ]),
    ("blacklist", "Blacklist", "trash", f"Block users and servers from {BOT_NAME}", [
        ("dev blacklist <id>", "Blacklist a user (no commands, can't add the bot)"),
        ("dev unblacklist <id>", "Remove a user from the blacklist"),
        ("dev blacklist list", "List blacklisted users"),
        ("dev blacklistserver <id>", "Blacklist a server (bot leaves it)"),
        ("dev unblacklistserver <id>", "Remove a server from the blacklist"),
        ("dev blacklistserver list", "List blacklisted servers"),
    ]),
    ("security", "Security", "settings", "Antinuke and automod overview", [
        ("dev antinuke list", f"Servers using {BOT_NAME}'s antinuke"),
        ("dev antinuke tables", "Show the DB tables used for the list"),
        ("dev automod rules", "Automod rules loaded (from the DB)"),
        ("dev automod badge", "Live rule count from Discord, progress to the 100-rule badge"),
        ("dev automod fill", "Create missing native rules in every server"),
    ]),
    ("emoji", "Emoji Tools", "discord", "Upload emojis to the Developer Portal", [
        ("dev get <emoji/id> [more...]", "Upload specific emoji(s)"),
        ("dev getall [guild_id]", "Upload all server emojis (app emojis)"),
        ("dev emojis", "Emoji health: resolved, missing and stale IDs, preview"),
        ("dev emojis reload", "Reload the emoji map without a restart"),
    ]),
    ("misc", "Misc", "terminal", "Cache, tasks and utilities", [
        ("dev logs [lines]", "Tail the newest log file (default 30, max 200)"),
        ("dev backup", "DM a consistent zip of every database"),
        ("dev clearcache", "Clear message cache"),
        ("dev tasks", "View asyncio tasks"),
        ("dev cancel <id>", "Cancel a task"),
        ("dev source <cmd>", "Show a command's source"),
        ("dev sudo @user <cmd>", "Run a command as another user"),
    ]),
]


# ── Search modal ──────────────────────────────────────────────────────────────
class DevSearchModal(ui.Modal, title="Search Commands"):
    query = ui.TextInput(
        label="Command or keyword",
        placeholder="e.g. blacklist, antinuke, restart",
        min_length=1,
        max_length=40,
    )

    def __init__(self, panel: "DevHelpView"):
        super().__init__()
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.panel.page = "search"
        self.panel.query = str(self.query.value).strip()
        self.panel._build()
        await interaction.response.edit_message(view=self.panel)


# ── Help panel (Lumen help UI style) ───────────────────────────────────────
class DevHelpView(ui.LayoutView):
    """Dropdown-driven DevJsk panel: Home + one page per category + search."""

    def __init__(self, bot: commands.Bot, prefix: str):
        super().__init__(timeout=300)
        self.bot = bot
        self.prefix = prefix
        self.page = "home"
        self.query = ""
        self.message: discord.Message | None = None
        self.has_banner = HELP_BANNER.is_file()
        self._disabled = False
        self._build()

    # -- data -------------------------------------------------------------
    def _command_count(self) -> int:
        dev = self.bot.get_command("dev")
        try:
            return len(list(dev.walk_commands())) if dev else 0
        except Exception:
            return sum(len(c[4]) for c in CATEGORIES)

    def _lines(self, cmds) -> str:
        p = self.prefix
        return "\n".join(f"{ARROW} `{p}{syn}` — {desc}" for syn, desc in cmds)

    # -- components -------------------------------------------------------
    def _select(self) -> ui.Select:
        options = [discord.SelectOption(
            label="Home", value="home",
            description="Back to the main panel",
            default=self.page == "home",
        )]
        for key, label, emoji_key, desc, _cmds in CATEGORIES:
            options.append(discord.SelectOption(
                label=label, value=key, description=desc[:100],
                emoji=E(emoji_key), default=self.page == key,
            ))
        placeholder = "Search results" if self.page == "search" else "Home"
        sel = ui.Select(placeholder=placeholder, options=options,
                        min_values=1, max_values=1, disabled=self._disabled)
        sel.callback = self._on_select
        return sel

    def _search_button(self) -> ui.Button:
        btn = ui.Button(label="Search", style=discord.ButtonStyle.secondary, disabled=self._disabled)
        btn.callback = self._on_search
        return btn

    def _build(self) -> None:
        self.clear_items()
        c = ui.Container(accent_color=DEFAULT_ACCENT)

        if self.has_banner:
            c.add_item(ui.MediaGallery(discord.MediaGalleryItem(media=f"attachment://{HELP_BANNER.name}")))

        if self.page == "home":
            if not self.has_banner:
                c.add_item(ui.TextDisplay(f"## {ES('settings')} DevJsk"))
            c.add_item(ui.TextDisplay(
                "> Select a **category** from the dropdown menu below to explore the **developer** commands."
            ))
            c.add_item(ui.ActionRow(self._search_button()))
            c.add_item(ui.Separator())
            stats = (
                f"### {ARROW} **Prefix** · `{self.prefix}` | {self.bot.user.mention}\n"
                f"### {ARROW} **Commands** · `{self._command_count()}`\n"
                f"### {ARROW} **Categories** · `{len(CATEGORIES)}`\n"
                f"### {ARROW} **Developers** · `{len(DEVELOPER_IDS)}`"
            )
            c.add_item(ui.Section(
                ui.TextDisplay(stats),
                accessory=ui.Thumbnail(media=discord.UnfurledMediaItem(url=self.bot.user.display_avatar.url)),
            ))

        elif self.page == "search":
            q = self.query.lower()
            hits = [
                (label, syn, desc)
                for _k, label, _e, _d, cmds in CATEGORIES
                for syn, desc in cmds
                if q in syn.lower() or q in desc.lower() or q in label.lower()
            ]
            safe_q = self.query.replace("`", "")[:40]
            c.add_item(ui.TextDisplay(f"### {ES('info')} Search · `{safe_q}`"))
            c.add_item(ui.Separator())
            if hits:
                body = "\n".join(
                    f"{ARROW} `{self.prefix}{syn}` — {desc}\n-# {label}"
                    for label, syn, desc in hits[:15]
                )
                if len(hits) > 15:
                    body += f"\n-# ... and {len(hits) - 15} more, try a narrower keyword"
                c.add_item(ui.TextDisplay(body))
            else:
                c.add_item(ui.TextDisplay("No commands matched your search."))
            c.add_item(ui.ActionRow(self._search_button()))

        else:
            cat = next((x for x in CATEGORIES if x[0] == self.page), None)
            if cat is None:
                self.page = "home"
                return self._build()
            _key, label, emoji_key, desc, cmds = cat
            c.add_item(ui.TextDisplay(f"### {ES(emoji_key)} {label}\n-# {desc}"))
            c.add_item(ui.Separator())
            c.add_item(ui.TextDisplay(self._lines(cmds)))

        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.ActionRow(self._select()))
        c.add_item(ui.TextDisplay("-# Owner only • Developer ID required"))
        self.add_item(c)

    # -- callbacks --------------------------------------------------------
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await _dev_only(interaction)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        self.page = interaction.data["values"][0]
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_search(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(DevSearchModal(self))

    async def on_timeout(self) -> None:
        self._disabled = True
        self._build()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


# ── Paginated list (guilds, blacklists, antinuke list, ...) ───────────────────
LIST_PER_PAGE = 10


class PagedView(ui.LayoutView):
    """Generic paginated list (10 per page) with Prev / Next buttons."""

    def __init__(self, title: str, emoji_key: str, lines: list, footer: str = "",
                 per_page: int = LIST_PER_PAGE):
        super().__init__(timeout=180)
        self.title = title
        self.emoji_key = emoji_key
        self.lines = lines
        self.footer = footer
        self.per_page = per_page
        self.page = 0
        self.message: discord.Message | None = None
        self.pages = max(1, -(-len(lines) // per_page))
        self._disabled = False
        self._build()

    def _build(self) -> None:
        self.clear_items()
        start = self.page * self.per_page
        chunk = self.lines[start:start + self.per_page]

        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES(self.emoji_key)} **{self.title} [{len(self.lines)}]**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay("\n".join(chunk) if chunk else "Nothing here yet."))
        c.add_item(ui.Separator())
        foot = (
            f"-# Showing {start + 1 if chunk else 0}-{start + len(chunk)} "
            f"of {len(self.lines)} \u2022 Page {self.page + 1}/{self.pages}"
        )
        if self.footer:
            foot += f"\n-# {self.footer}"
        c.add_item(ui.TextDisplay(foot))

        if self.pages > 1:
            first = ui.Button(label="\u00ab", style=discord.ButtonStyle.secondary,
                              disabled=self._disabled or self.page == 0)
            prev = ui.Button(label="\u2039 Prev", style=discord.ButtonStyle.primary,
                             disabled=self._disabled or self.page == 0)
            indicator = ui.Button(label=f"{self.page + 1}/{self.pages}",
                                  style=discord.ButtonStyle.secondary, disabled=True)
            nxt = ui.Button(label="Next \u203a", style=discord.ButtonStyle.primary,
                            disabled=self._disabled or self.page >= self.pages - 1)
            last = ui.Button(label="\u00bb", style=discord.ButtonStyle.secondary,
                             disabled=self._disabled or self.page >= self.pages - 1)
            first.callback = lambda i: self._go(i, 0)
            prev.callback = lambda i: self._go(i, self.page - 1)
            nxt.callback = lambda i: self._go(i, self.page + 1)
            last.callback = lambda i: self._go(i, self.pages - 1)
            c.add_item(ui.ActionRow(first, prev, indicator, nxt, last))
        self.add_item(c)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await _dev_only(interaction)

    async def _go(self, interaction: discord.Interaction, page: int) -> None:
        self.page = max(0, min(page, self.pages - 1))
        self._build()
        await interaction.response.edit_message(view=self)

    async def on_timeout(self) -> None:
        self._disabled = True
        self._build()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


# ── Cog ───────────────────────────────────────────────────────────────────────
class DevJsk(commands.Cog):
    """Developer/owner-only commands. Full CV2 style."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last_result = None
        self.bl_users: set[int] = set()
        self.bl_guilds: set[int] = set()
        self._orig_get_context = None
        self._patched_get_context = None
        self._orig_tree_check = None
        self._patched_tree_check = None
        self._startup_task: asyncio.Task | None = None
        _ensure_db_dir()

    # Every command in this cog is developer-only.
    async def cog_check(self, ctx: commands.Context) -> bool:
        return ctx.author.id in DEVELOPER_IDS

    async def cog_before_invoke(self, ctx: commands.Context):
        if ctx.command.qualified_name in _EXEC_COMMANDS and not DEV_EXEC_ENABLED:
            raise commands.DisabledCommand("ENABLE_DEV_EXEC is false in .env")

    async def cog_load(self):
        if HAS_AIOSQLITE:
            async with aiosqlite.connect(str(DB_PATH)) as db:
                await db.execute("CREATE TABLE IF NOT EXISTS blacklisted (user_id INTEGER PRIMARY KEY)")
                await db.execute(
                    "CREATE TABLE IF NOT EXISTS blacklisted_servers ("
                    "guild_id INTEGER PRIMARY KEY, name TEXT, added_at INTEGER)"
                )
                await db.commit()
                async with db.execute("SELECT user_id FROM blacklisted") as cur:
                    self.bl_users = {r[0] for r in await cur.fetchall()}
                async with db.execute("SELECT guild_id FROM blacklisted_servers") as cur:
                    self.bl_guilds = {r[0] for r in await cur.fetchall()}
        # Share one set with main.py so (un)blacklisting applies without a restart.
        self.bot.blacklisted_users = self.bl_users
        self._install_blacklist_hooks()
        self._startup_task = asyncio.create_task(self._after_start())

    async def cog_unload(self):
        if self._startup_task and not self._startup_task.done():
            self._startup_task.cancel()
        self._remove_blacklist_hooks()

    # ── Blacklist enforcement ────────────────────────────────────
    def _is_blocked(self, user_id: int | None, guild_id: int | None) -> bool:
        if user_id in DEVELOPER_IDS:
            return False
        return (user_id in self.bl_users) or (guild_id in self.bl_guilds)

    def _install_blacklist_hooks(self) -> None:
        """
        Prefix commands: a blacklisted user's command is dropped silently
        (no 'command not found', no error message, nothing reaches other cogs).
        Slash commands: blocked in the tree's interaction_check with an ephemeral notice.
        """
        bot = self.bot
        orig_ctx = bot.get_context

        async def patched_get_context(origin, /, **kwargs):
            ctx = await orig_ctx(origin, **kwargs)
            author = getattr(ctx, "author", None)
            guild = getattr(ctx, "guild", None)
            if ctx.command is not None and self._is_blocked(
                getattr(author, "id", None), getattr(guild, "id", None)
            ):
                ctx.command = None
                ctx.invoked_with = None
            return ctx

        self._orig_get_context = orig_ctx
        self._patched_get_context = patched_get_context
        bot.get_context = patched_get_context

        orig_tree = bot.tree.interaction_check

        async def patched_tree_check(interaction: discord.Interaction) -> bool:
            if self._is_blocked(interaction.user.id, interaction.guild_id):
                text = (f"You are blacklisted from using {BOT_NAME}."
                        if interaction.user.id in self.bl_users
                        else f"This server is blacklisted from using {BOT_NAME}.")
                try:
                    if interaction.response.is_done():
                        await interaction.followup.send(view=_err(text), ephemeral=True)
                    else:
                        await interaction.response.send_message(view=_err(text), ephemeral=True)
                except discord.HTTPException:
                    pass
                return False
            return await orig_tree(interaction)

        self._orig_tree_check = orig_tree
        self._patched_tree_check = patched_tree_check
        bot.tree.interaction_check = patched_tree_check

    def _remove_blacklist_hooks(self) -> None:
        if self._patched_get_context is not None and self.bot.get_context is self._patched_get_context:
            self.bot.get_context = self._orig_get_context
        if self._patched_tree_check is not None and self.bot.tree.interaction_check is self._patched_tree_check:
            self.bot.tree.interaction_check = self._orig_tree_check

    async def _find_adder(self, guild: discord.Guild):
        """Who added the bot? Needs View Audit Log; returns None if it can't be found."""
        me = guild.me
        if me is None or not me.guild_permissions.view_audit_log:
            return None
        for delay in (1.0, 3.0):
            await asyncio.sleep(delay)
            try:
                async for entry in guild.audit_logs(limit=10, action=discord.AuditLogAction.bot_add):
                    fresh = (discord.utils.utcnow() - entry.created_at).total_seconds() < 180
                    if fresh and entry.target is not None and entry.target.id == self.bot.user.id:
                        return entry.user
            except (discord.Forbidden, discord.HTTPException):
                return None
        return None

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        reason, notify = None, None

        if guild.id in self.bl_guilds:
            reason = f"This server is blacklisted from {BOT_NAME}."
        elif guild.owner_id in self.bl_users and guild.owner_id not in DEVELOPER_IDS:
            reason = f"The owner of this server is blacklisted from {BOT_NAME}."
        else:
            adder = await self._find_adder(guild)
            if adder is not None and adder.id in self.bl_users and adder.id not in DEVELOPER_IDS:
                reason = f"You are blacklisted, so you can't add {BOT_NAME} to a server."
                notify = adder

        if reason is None:
            return

        target = notify or guild.owner
        if target is not None:
            try:
                await target.send(view=_err(f"I left **{guild.name}**. {reason}"))
            except (discord.HTTPException, AttributeError):
                pass
        try:
            await guild.leave()
        except discord.HTTPException:
            pass

    # ── Startup tasks (restart notice + blacklisted guild sweep) ─
    async def _after_start(self):
        await self.bot.wait_until_ready()

        # 1) "Bot Restarted" notice
        if RESTART_FILE.exists():
            try:
                data = json.loads(RESTART_FILE.read_text())
            except (OSError, ValueError):
                data = None
            try:
                RESTART_FILE.unlink()
            except OSError:
                pass
            if data:
                took = time.time() - float(data.get("started_at", time.time()))
                view = _info(
                    "Bot Restarted",
                    f"{ES('success')} **{self.bot.user.name}** is back online.\n"
                    f"{ES('timer')} **Restart time:** `{_fmt_took(took)}`\n"
                    f"{ES('ping')} **Latency:** `{round(self.bot.latency * 1000)}ms`\n"
                    f"{ES('discord')} **Guilds:** `{len(self.bot.guilds)}`",
                    "reload",
                )
                try:
                    channel = self.bot.get_channel(data["channel_id"]) or \
                        await self.bot.fetch_channel(data["channel_id"])
                    try:
                        old = await channel.fetch_message(data["message_id"])
                        await old.edit(view=view)
                    except discord.HTTPException:
                        await channel.send(view=view)
                except Exception:
                    pass

        # 2) Leave any server that got blacklisted while the bot was offline
        for guild in list(self.bot.guilds):
            if guild.id in self.bl_guilds:
                try:
                    await guild.leave()
                    await asyncio.sleep(0.5)
                except discord.HTTPException:
                    pass

    # ── DB scan helpers (antinuke / automod auto-detect) ─────────
    async def _schema(self) -> list:
        """Every table of every db file in db/: [(path, table, [columns])]."""
        out = []
        if not HAS_AIOSQLITE or not DB_DIR.exists():
            return out
        seen = set()
        for pattern in ("*.db", "*.sqlite", "*.sqlite3"):
            for path in sorted(DB_DIR.rglob(pattern)):
                if path in seen:
                    continue
                seen.add(path)
                try:
                    uri = f"{path.resolve().as_uri()}?mode=ro"
                    async with aiosqlite.connect(uri, uri=True) as db:
                        async with db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        ) as cur:
                            tables = [r[0] for r in await cur.fetchall()]
                        for t in tables:
                            async with db.execute(f'PRAGMA table_info("{_q(t)}")') as cur:
                                cols = [r[1] for r in await cur.fetchall()]
                            out.append((path, t, cols))
                except Exception:
                    continue
        return out

    @staticmethod
    def _pick_guild_col(cols):
        low = {c.lower(): c for c in cols}
        return next((low[c] for c in _GUILD_COLS if c in low), None)

    async def _antinuke_source(self):
        """
        Find where antinuke state lives. Returns dict(path, table, gcol, ecol) or None.
        Looks for tables named *antinuke* (or a *antinuke* column) that have a guild column.
        """
        best, best_score = None, -1
        for path, table, cols in await self._schema():
            gcol = self._pick_guild_col(cols)
            if not gcol:
                continue
            tl = table.lower()
            tokens = set(_re.split(r"[^a-z0-9]+", tl))
            low = {c.lower(): c for c in cols}
            name_hit = "antinuke" in tl or "anti_nuke" in tl or {"anti", "nuke"} <= tokens
            col_hit = next((o for l, o in low.items() if "antinuke" in l or "anti_nuke" in l), None)
            if not (name_hit or col_hit):
                continue
            if name_hit and tokens & _SKIP_TOKENS:
                continue
            if name_hit:
                ecol = next((low[c] for c in _ENABLED_COLS if c in low), None)
                score = 10 + (10 if ecol else 0) + (5 if tl in ("antinuke", "antinuke_settings",
                                                                 "antinuke_config", "antinuke_guilds") else 0)
            else:
                ecol, score = col_hit, 18
            if score > best_score:
                best_score = score
                best = {"path": path, "table": table, "gcol": gcol, "ecol": ecol}
        return best

    async def _antinuke_guild_ids(self):
        src = await self._antinuke_source()
        if not src:
            return None, None
        sql = f'SELECT DISTINCT "{_q(src["gcol"])}" FROM "{_q(src["table"])}"'
        params = ()
        if src["ecol"]:
            sql += (f' WHERE "{_q(src["ecol"])}" IS NOT NULL AND '
                    f'LOWER(CAST("{_q(src["ecol"])}" AS TEXT)) NOT IN ({",".join("?" * len(_FALSY))})')
            params = _FALSY
        uri = f"{src['path'].resolve().as_uri()}?mode=ro"
        async with aiosqlite.connect(uri, uri=True) as db:
            async with db.execute(sql, params) as cur:
                rows = await cur.fetchall()
        ids = []
        for (g,) in rows:
            try:
                ids.append(int(g))
            except (TypeError, ValueError):
                continue
        return ids, src

    # ── Helpers ──────────────────────────────────────────────────
    def cleanup_code(self, content: str) -> str:
        if content.startswith("```") and content.endswith("```"):
            content = "\n".join(content.split("\n")[1:-1])
        return content.strip("`\n ")

    async def send_long(self, ctx, title: str, text: str, lang: str = "py", emoji_key: str = "code"):
        """Send long output, paginated into multiple CV2 views if needed."""
        text = _redact(text)  # before chunking, so a secret can't be split across pages
        chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)] or [""]
        for i, chunk in enumerate(chunks, 1):
            t = title if len(chunks) == 1 else f"{title} ({i}/{len(chunks)})"
            await ctx.send(view=_code_view(t, chunk, lang, emoji_key))

    async def _prefix(self, ctx) -> str:
        p = ctx.prefix or "!"
        if p.strip().startswith("<@"):
            try:
                got = await self.bot.get_prefix(ctx.message)
                if isinstance(got, str):
                    got = [got]
                for x in got:
                    if not x.startswith("<@"):
                        return x
            except Exception:
                pass
            return "!"
        return p

    async def _user_label(self, user_id: int) -> str:
        user = self.bot.get_user(user_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(user_id)
            except discord.HTTPException:
                return "unknown user"
        return str(user)

    # ── Help ─────────────────────────────────────────────────────
    async def _send_panel(self, ctx):
        view = DevHelpView(self.bot, await self._prefix(ctx))
        kwargs = {}
        if view.has_banner:
            kwargs["file"] = discord.File(HELP_BANNER, filename=HELP_BANNER.name)
        view.message = await ctx.send(view=view, allowed_mentions=discord.AllowedMentions.none(), **kwargs)

    @commands.command(name="devjsk")
    async def devjsk(self, ctx):
        """DevJsk: developer panel."""
        await self._send_panel(ctx)

    @commands.group(name="dev", invoke_without_command=True)
    async def dev(self, ctx):
        """Developer command group."""
        await self._send_panel(ctx)

    # ── Python Eval ──────────────────────────────────────────────
    @dev.command(name="py", aliases=["eval"])
    async def dev_py(self, ctx, *, code: str):
        """Execute Python code."""
        code = self.cleanup_code(code)
        env = {
            "bot": self.bot,
            "ctx": ctx,
            "guild": ctx.guild,
            "channel": ctx.channel,
            "author": ctx.author,
            "message": ctx.message,
            "_": self._last_result,
            "discord": discord,
            "commands": commands,
            "asyncio": asyncio,
        }
        stdout = StringIO()
        to_compile = "async def __exec():\n" + "\n".join(f"  {l}" for l in code.splitlines())
        try:
            exec(compile(to_compile, "<dev>", "exec"), env)
        except SyntaxError as e:
            return await ctx.send(view=_code_view("Syntax Error", str(e), "py", "error"))
        func = env["__exec"]
        try:
            with contextlib.redirect_stdout(stdout):
                ret = await func()
        except Exception:
            value = stdout.getvalue()
            return await self.send_long(ctx, "Exception", f"{value}{traceback.format_exc()}", "py", "error")
        value = stdout.getvalue()
        if ret is not None:
            self._last_result = ret
            result = f"{value}{ret}"
        else:
            result = value or "Executed (no output)"
        await self.send_long(ctx, "Python Output", result, "py", "python")

    @dev.command(name="pyi")
    async def dev_pyi(self, ctx, *, code: str):
        """Inspect an expression."""
        code = self.cleanup_code(code)
        env = {"bot": self.bot, "ctx": ctx, "guild": ctx.guild, "_": self._last_result}
        try:
            result = eval(code, env)
            output = (
                f"Type    : {type(result).__name__}\n"
                f"Value   : {result!r}\n"
                f"Module  : {getattr(type(result), '__module__', 'N/A')}\n"
                f"MRO     : {[c.__name__ for c in type(result).__mro__]}"
            )
            await ctx.send(view=_code_view("Inspect", output, "py", "python"))
        except Exception:
            await ctx.send(view=_code_view("Error", traceback.format_exc(), "py", "error"))

    @dev.command(name="sh")
    async def dev_sh(self, ctx, *, cmd: str):
        """Run a shell command (30s limit)."""
        proc = None
        try:
            proc = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            output = (stdout.decode(errors="replace") + stderr.decode(errors="replace")).strip() or "No output"
            await self.send_long(ctx, f"Shell: {cmd[:40]}", output, "sh", "terminal")
        except asyncio.TimeoutError:
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await ctx.send(view=_err("Command timed out (30s) and was killed."))
        except Exception as e:
            await ctx.send(view=_err(f"Error: `{e}`"))

    @dev.command(name="run")
    async def dev_run(self, ctx, *, cmd: str):
        """Run a command on the host (5 min limit). `pip ...` always uses the bot's own Python."""
        cmd = self.cleanup_code(cmd).strip()
        if not cmd:
            return await ctx.send(view=_err("Give me a command, e.g. `dev run pip install numpy`."))

        parts = cmd.split(None, 1)
        is_pip = parts[0].lower() in ("pip", "pip3")
        if is_pip:
            cmd = f"{shlex.quote(sys.executable)} -m pip" + (f" {parts[1]}" if len(parts) > 1 else "")

        status = await ctx.send(view=_info("Running", f"```sh\n{cmd[:300]}\n```", "reload"))
        started = time.monotonic()
        proc = None
        try:
            proc = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=300)
            output = out.decode(errors="replace").strip() or "No output"
            took = time.monotonic() - started
            ok = proc.returncode == 0
            try:
                await status.delete()
            except discord.HTTPException:
                pass
            await self.send_long(
                ctx,
                f"{'Done' if ok else 'Failed'} (exit {proc.returncode}, {took:.1f}s)",
                _redact(output)[-6000:], "sh", "success" if ok else "error",
            )
            if ok and is_pip and "install" in cmd.lower():
                await ctx.send(view=_info(
                    "Next step",
                    "Package installed. Run `dev reload <ext>` (or `dev restart`) so the bot can import it.",
                    "info",
                ))
        except asyncio.TimeoutError:
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await status.edit(view=_err("Command timed out (5 min) and was killed."))
        except Exception as e:
            await status.edit(view=_err(f"Error: `{e}`"))

    # ── Bot Info ─────────────────────────────────────────────────
    @dev.command(name="botinfo")
    async def dev_botinfo(self, ctx):
        """Full bot statistics."""
        if not HAS_PSUTIL:
            return await ctx.send(view=_err("`psutil` not installed. Run: `pip install psutil`"))
        proc = psutil.Process()
        mem = proc.memory_info().rss / 1024 ** 2
        cpu = psutil.cpu_percent(interval=0.5)
        uptime_s = int(time.time() - proc.create_time())
        h, r = divmod(uptime_s, 3600)
        m, s = divmod(r, 60)
        total_members = sum(g.member_count or 0 for g in self.bot.guilds)
        text_channels = sum(len(g.text_channels) for g in self.bot.guilds)
        voice_channels = sum(len(g.voice_channels) for g in self.bot.guilds)
        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        header = ui.TextDisplay(f"{ES('bot')} **Bot Statistics**")
        if self.bot.user.avatar:
            c.add_item(ui.Section(header, accessory=ui.Thumbnail(
                media=discord.UnfurledMediaItem(url=self.bot.user.display_avatar.url))))
        else:
            c.add_item(header)
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            f"{ES('bot')} **Bot:** `{self.bot.user}`\n"
            f"{ES('dot')} **ID:** `{self.bot.user.id}`"
        ))
        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.TextDisplay(
            f"**{ES('stats')} Stats**\n"
            f"{ES('dot')} **Guilds:** `{len(self.bot.guilds)}`\n"
            f"{ES('dot')} **Members:** `{total_members:,}`\n"
            f"{ES('dot')} **Text Channels:** `{text_channels}`\n"
            f"{ES('dot')} **Voice Channels:** `{voice_channels}`\n"
            f"{ES('dot')} **Commands:** `{len(self.bot.commands)}`\n"
            f"{ES('dot')} **Cogs:** `{len(self.bot.cogs)}`"
        ))
        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.TextDisplay(
            f"**{ES('cpu')} Performance**\n"
            f"{ES('ping')} **Latency:** `{round(self.bot.latency * 1000)}ms`\n"
            f"{ES('timer')} **Uptime:** `{h}h {m}m {s}s`\n"
            f"{ES('ram')} **RAM:** `{mem:.1f} MB`\n"
            f"{ES('cpu')} **CPU:** `{cpu}%`"
        ))
        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.TextDisplay(
            f"**{ES('code')} Versions**\n"
            f"{ES('python')} **Python:** `{sys.version.split()[0]}`\n"
            f"{ES('discord')} **discord.py:** `{discord.__version__}`"
        ))
        v.add_item(c)
        await ctx.send(view=v)

    @dev.command(name="ping")
    async def dev_ping(self, ctx):
        """Latency breakdown."""
        ws = round(self.bot.latency * 1000)
        t1 = time.perf_counter()
        msg = await ctx.send(view=_info("Ping", "Measuring...", "ping"))
        rest = round((time.perf_counter() - t1) * 1000)
        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('ping')} **Pong!**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            f"{ES('dot')} **Websocket:** `{ws}ms`\n"
            f"{ES('dot')} **REST:** `{rest}ms`"
        ))
        v.add_item(c)
        await msg.edit(view=v)

    @dev.command(name="uptime")
    async def dev_uptime(self, ctx):
        """Bot uptime."""
        if not HAS_PSUTIL:
            return await ctx.send(view=_err("`psutil` not installed."))
        proc = psutil.Process()
        uptime_s = int(time.time() - proc.create_time())
        h, r = divmod(uptime_s, 3600)
        m, s = divmod(r, 60)
        d, h = divmod(h, 24)
        await ctx.send(view=_info("Uptime", f"`{d}d {h}h {m}m {s}s`", "timer"))

    @dev.command(name="sys")
    async def dev_sys(self, ctx):
        """System info."""
        if not HAS_PSUTIL:
            return await ctx.send(view=_err("`psutil` not installed."))
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('cpu')} **System Information**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            f"{ES('dot')} **OS:** `{platform.system()} {platform.release()}`\n"
            f"{ES('cpu')} **CPU:** `{psutil.cpu_percent()}%` ({psutil.cpu_count()} cores)\n"
            f"{ES('ram')} **RAM:** `{mem.used / 1024 ** 2:.0f}/{mem.total / 1024 ** 2:.0f} MB` ({mem.percent}%)\n"
            f"{ES('db')} **Disk:** `{disk.used / 1024 ** 3:.1f}/{disk.total / 1024 ** 3:.1f} GB` ({disk.percent}%)\n"
            f"{ES('python')} **Python:** `{sys.version.split()[0]}`\n"
            f"{ES('dot')} **PID:** `{os.getpid()}`"
        ))
        v.add_item(c)
        await ctx.send(view=v)

    @dev.command(name="rtt")
    async def dev_rtt(self, ctx):
        """Round-trip latency test (5 samples)."""
        results = []
        msg = await ctx.send(view=_info("RTT", "Measuring...", "ping"))
        for i in range(5):
            t = time.perf_counter()
            await msg.edit(view=_info("RTT", f"Sample {i + 1}/5...", "ping"))
            results.append(round((time.perf_counter() - t) * 1000))
            await asyncio.sleep(0.3)
        avg = sum(results) / len(results)
        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('ping')} **RTT Results**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            f"{ES('dot')} **Samples:** `{results}`\n"
            f"{ES('dot')} **Average:** `{avg:.1f}ms`\n"
            f"{ES('dot')} **Min/Max:** `{min(results)}ms` / `{max(results)}ms`"
        ))
        v.add_item(c)
        await msg.edit(view=v)

    # ── Bot Control ──────────────────────────────────────────────
    @dev.command(name="restart", aliases=["reboot"])
    async def dev_restart(self, ctx):
        """Restart the bot. When it's back, it reports how long the restart took."""
        msg = await ctx.send(view=_info("Restarting", f"{ES('reload')} Bot is restarting...", "reload"))
        _ensure_db_dir()
        try:
            RESTART_FILE.write_text(json.dumps({
                "channel_id": ctx.channel.id,
                "message_id": msg.id,
                "author_id": ctx.author.id,
                "started_at": time.time(),
            }))
        except OSError:
            pass

        def _exec():
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:
                pass
            os.execv(sys.executable, [sys.executable] + sys.argv)

        # If the task gets cancelled while the bot is closing, this still restarts the process.
        atexit.register(_exec)
        try:
            await self.bot.close()
        finally:
            _exec()

    @dev.command(name="shutdown")
    async def dev_shutdown(self, ctx):
        """Shut down the bot."""
        await ctx.send(view=_info("Shutting Down", f"{ES('shutdown')} Goodbye.", "shutdown"))
        await self.bot.close()

    @dev.command(name="setgame")
    async def dev_setgame(self, ctx, *, text: str):
        """Change bot's activity."""
        await self.bot.change_presence(activity=discord.CustomActivity(name=text))
        await ctx.send(view=_ok(f"Activity set to: `{text}`"))

    @dev.command(name="setstatus")
    async def dev_setstatus(self, ctx, status: str):
        """Change bot's status."""
        statuses = {
            "online": discord.Status.online,
            "idle": discord.Status.idle,
            "dnd": discord.Status.dnd,
            "invis": discord.Status.invisible,
            "invisible": discord.Status.invisible,
        }
        s = statuses.get(status.lower())
        if not s:
            return await ctx.send(view=_err(f"Unknown status. Use: `{', '.join(statuses)}`"))
        await self.bot.change_presence(status=s)
        await ctx.send(view=_ok(f"Status set to `{status}`"))

    @dev.command(name="sync")
    async def dev_sync(self, ctx):
        """Sync slash commands."""
        try:
            synced = await self.bot.tree.sync()
            await ctx.send(view=_ok(f"Synced `{len(synced)}` slash commands globally."))
        except Exception as e:
            await ctx.send(view=_err(f"Sync failed: `{e}`"))

    # ── Extensions ───────────────────────────────────────────────
    @dev.command(name="load")
    async def dev_load(self, ctx, *, ext: str):
        """Load a cog."""
        try:
            await self.bot.load_extension(ext)
            await ctx.send(view=_ok(f"Loaded `{ext}`"))
        except Exception as e:
            await ctx.send(view=_err(f"`{ext}`: `{e}`"))

    @dev.command(name="unload")
    async def dev_unload(self, ctx, *, ext: str):
        """Unload a cog."""
        try:
            await self.bot.unload_extension(ext)
            await ctx.send(view=_ok(f"Unloaded `{ext}`"))
        except Exception as e:
            await ctx.send(view=_err(f"`{ext}`: `{e}`"))

    @dev.command(name="reload")
    async def dev_reload(self, ctx, *, ext: str = "~"):
        """Reload a cog. Use `~` for all."""
        if ext == "~":
            loaded = list(self.bot.extensions.keys())
            ok, fail = [], []
            for e in loaded:
                try:
                    await self.bot.reload_extension(e)
                    ok.append(e)
                except Exception as err:
                    fail.append(f"{e}: {err}")
            v = ui.LayoutView()
            c = ui.Container(accent_color=DEFAULT_ACCENT)
            c.add_item(ui.TextDisplay(f"{ES('reload')} **Reload All Cogs**"))
            c.add_item(ui.Separator())
            c.add_item(ui.TextDisplay(f"{ES('success')} **Reloaded:** `{len(ok)}`"))
            if fail:
                c.add_item(ui.Separator(visible=False))
                fail_text = "\n".join(f"{ES('error')} `{f}`" for f in fail[:10])
                c.add_item(ui.TextDisplay(f"**Failed:**\n{fail_text}"))
            v.add_item(c)
            await ctx.send(view=v)
        else:
            try:
                await self.bot.reload_extension(ext)
                await ctx.send(view=_ok(f"{ES('reload')} Reloaded `{ext}`"))
            except Exception as e:
                await ctx.send(view=_err(f"`{ext}`: `{e}`"))

    @dev.command(name="listcogs")
    async def dev_listcogs(self, ctx):
        """List all cogs."""
        loaded = set(self.bot.extensions.keys())
        files = set(
            f"cogs.{p.stem}"
            for p in Path("cogs").glob("*.py")
            if not p.name.startswith("_")
        )
        unloaded = files - loaded
        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('load')} **Cog Status**"))
        c.add_item(ui.Separator())
        if loaded:
            loaded_text = "\n".join(f"{ES('success')} `{e}`" for e in sorted(loaded))
            c.add_item(ui.TextDisplay(f"**Loaded ({len(loaded)}):**\n{loaded_text}"))
        if unloaded:
            c.add_item(ui.Separator(visible=False))
            unloaded_text = "\n".join(f"{ES('error')} `{e}`" for e in sorted(unloaded))
            c.add_item(ui.TextDisplay(f"**Unloaded ({len(unloaded)}):**\n{unloaded_text}"))
        v.add_item(c)
        await ctx.send(view=v)

    # ── Database ─────────────────────────────────────────────────
    @dev.command(name="sql")
    async def dev_sql(self, ctx, *, query: str):
        """Run raw SQL on core.db."""
        if not HAS_AIOSQLITE:
            return await ctx.send(view=_err("`aiosqlite` not installed."))
        _ensure_db_dir()
        try:
            async with aiosqlite.connect(str(DB_PATH)) as db:
                async with db.execute(query) as cursor:
                    rows = await cursor.fetchmany(20)
                    if cursor.description:
                        headers = [d[0] for d in cursor.description]
                        lines = [" | ".join(headers)]
                        lines += ["-" * len(lines[0])]
                        lines += [" | ".join(str(x) for x in row) for row in rows]
                        result = "\n".join(lines) or "No rows returned."
                    else:
                        await db.commit()
                        result = f"Query OK. Rows affected: {cursor.rowcount}"
            await self.send_long(ctx, "SQL Result", result, "", "db")
        except Exception as e:
            await ctx.send(view=_err(f"SQL Error: `{e}`"))

    @dev.command(name="dbinfo")
    async def dev_dbinfo(self, ctx):
        """List all DB files."""
        if not DB_DIR.exists():
            return await ctx.send(view=_err("No `db/` directory found."))
        files = sorted(DB_DIR.glob("*.db"))
        if not files:
            return await ctx.send(view=_err("No databases found."))
        lines = [f"{ES('dot')} `{f.name}` — `{f.stat().st_size / 1024:.1f} KB`" for f in files]
        await ctx.send(view=_info("Databases", "\n".join(lines), "db"))

    # ── Guild Tools ──────────────────────────────────────────────
    @dev.command(name="guilds")
    async def dev_guilds(self, ctx):
        """List all guilds (10 per page, with buttons)."""
        guilds = sorted(self.bot.guilds, key=lambda g: g.member_count or 0, reverse=True)
        lines = [f"{ES('dot')} `{g.id}` — **{g.name}** ({g.member_count or 0})" for g in guilds]
        v = PagedView("Guilds", "discord", lines)
        v.message = await ctx.send(view=v)

    @dev.command(name="guildinfo")
    async def dev_guildinfo(self, ctx, guild_id: int):
        """Info about a specific guild."""
        guild = self.bot.get_guild(guild_id)
        if not guild:
            return await ctx.send(view=_err(f"Guild `{guild_id}` not found."))
        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        header = ui.TextDisplay(f"{ES('discord')} **{guild.name}**")
        if guild.icon:
            c.add_item(ui.Section(header, accessory=ui.Thumbnail(
                media=discord.UnfurledMediaItem(url=guild.icon.url))))
        else:
            c.add_item(header)
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            f"{ES('dot')} **ID:** `{guild.id}`\n"
            f"{ES('user')} **Owner:** `{guild.owner}` (`{guild.owner_id}`)\n"
            f"{ES('stats')} **Members:** `{guild.member_count}`\n"
            f"{ES('channel')} **Channels:** Text `{len(guild.text_channels)}` | Voice `{len(guild.voice_channels)}`\n"
            f"{ES('dot')} **Roles:** `{len(guild.roles)}`\n"
            f"{ES('dot')} **Boosts:** `{guild.premium_subscription_count}`\n"
            f"{ES('timer')} **Created:** <t:{int(guild.created_at.timestamp())}:R>"
        ))
        v.add_item(c)
        await ctx.send(view=v)

    @dev.command(name="leaveserver")
    async def dev_leaveserver(self, ctx, guild_id: int):
        """Leave a guild."""
        guild = self.bot.get_guild(guild_id)
        if not guild:
            return await ctx.send(view=_err(f"Guild `{guild_id}` not found."))
        await ctx.send(view=_ok(f"Left guild `{guild.name}` (`{guild_id}`)"))
        await guild.leave()

    @dev.group(name="generate", aliases=["gen"], invoke_without_command=True)
    async def dev_generate(self, ctx):
        """Generate things (invites, ...)."""
        await ctx.send(view=_info(
            "Generate",
            f"{ES('dot')} `{ctx.prefix}dev generate invite <serverid> [hours]` — "
            f"Create an invite link to a server (hours: 1-168, `0` = never expires; default 24)",
            "info"
        ))

    @dev_generate.command(name="invite", aliases=["inv"])
    async def dev_generate_invite(self, ctx, guild_id: int, hours: int = 24):
        """Create an invite link to any server the bot is in."""
        guild = self.bot.get_guild(guild_id)
        if not guild:
            return await ctx.send(view=_err(f"Guild `{guild_id}` not found."))
        if not 0 <= hours <= 168:
            return await ctx.send(view=_err("`hours` must be `0` (never) or from `1` to `168` (7 days)."))

        me = guild.me
        if me is None:
            return await ctx.send(view=_err("I can't see my own member in that server yet. Try again."))

        # Best channels first: system channel, rules channel, then everything else.
        invitable = (discord.TextChannel, discord.VoiceChannel,
                     discord.StageChannel, discord.ForumChannel)
        ordered = [c for c in (guild.system_channel, guild.rules_channel) if c]
        ordered += [c for c in guild.channels if isinstance(c, invitable) and c not in ordered]
        candidates = [
            c for c in ordered
            if c.permissions_for(me).create_instant_invite and c.permissions_for(me).view_channel
        ]

        url, via, note = None, None, ""
        for ch in candidates[:6]:
            try:
                inv = await ch.create_invite(
                    max_age=hours * 3600,
                    max_uses=0,
                    unique=True,
                    reason=f"Dev invite requested by {ctx.author} ({ctx.author.id})"
                )
                url, via = inv.url, ch
                break
            except (discord.Forbidden, discord.HTTPException):
                continue

        # Fallback: reuse an existing invite if I can read them.
        if url is None and me.guild_permissions.manage_guild:
            try:
                for inv in await guild.invites():
                    if not inv.revoked and (inv.max_uses in (0, None) or inv.uses < inv.max_uses):
                        url, via = inv.url, inv.channel
                        note = "\n-# No new invite could be created, so an existing one was reused."
                        break
            except (discord.Forbidden, discord.HTTPException):
                pass

        if url is None:
            return await ctx.send(view=_err(
                f"Couldn't create an invite for **{guild.name}**.\n"
                f"I need **Create Invite** on at least one channel there (invites may also be paused)."
            ))

        expires = "never" if hours == 0 else f"in `{hours}h`"
        via_text = getattr(via, "mention", None) or f"`{getattr(via, 'name', 'unknown')}`"
        await ctx.send(view=_info(
            f"Invite — {guild.name}",
            f"{ES('dot')} **Server:** `{guild.name}` (`{guild.id}`)\n"
            f"{ES('channel')} **Channel:** {via_text}\n"
            f"{ES('timer')} **Expires:** {expires}\n"
            f"{ES('dot')} **Link:** {url}{note}",
            "discord"
        ))

    @dev.command(name="announce")
    async def dev_announce(self, ctx, *, message: str):
        """DM all guild owners."""
        ok, fail = 0, 0
        for guild in self.bot.guilds:
            try:
                if guild.owner:
                    v = ui.LayoutView()
                    c = ui.Container(accent_color=DEFAULT_ACCENT)
                    c.add_item(ui.TextDisplay(f"{ES('info')} **Announcement from {self.bot.user.name}**"))
                    c.add_item(ui.Separator())
                    c.add_item(ui.TextDisplay(message))
                    v.add_item(c)
                    await guild.owner.send(view=v)
                    ok += 1
                    await asyncio.sleep(0.5)
            except Exception:
                fail += 1
        await ctx.send(view=_info(
            "Announcement Sent",
            f"{ES('success')} Sent to `{ok}` owners\n{ES('error')} Failed: `{fail}`", "info"))

    # ── Developers (add / remove from Discord) ───────────────────
    @dev.group(name="developers", aliases=["devs"], invoke_without_command=True)
    async def dev_developers(self, ctx):
        """List the bot's developers."""
        lines = [
            f"{ES('dot')} <@{uid}> (`{uid}`)" + (" — **primary**" if uid == DEVELOPER_ID else "")
            for uid in sorted(DEVELOPER_IDS, key=lambda u: (u != DEVELOPER_ID, u))
        ]
        v = PagedView("Developers", "code", lines)
        v.message = await ctx.send(view=v, allowed_mentions=discord.AllowedMentions.none())

    @dev.command(name="adddev", aliases=["addowner"])
    async def dev_adddev(self, ctx, user: discord.User):
        """Give a user developer access (primary developer only)."""
        if ctx.author.id != DEVELOPER_ID:
            return await ctx.send(view=_err("Only the primary developer can add developers."))
        if user.bot:
            return await ctx.send(view=_err("A bot can't be a developer."))
        if not add_developer(user.id):
            return await ctx.send(view=_err(f"**{user}** is already a developer."))
        await ctx.send(view=_ok(
            f"{ES('success')} **{user}** (`{user.id}`) is now a developer.\n"
            f"-# They can use every developer command. Remove with `{ctx.prefix}dev removedev`."
        ), allowed_mentions=discord.AllowedMentions.none())

    @dev.command(name="removedev", aliases=["rmdev", "removeowner"])
    async def dev_removedev(self, ctx, user: discord.User):
        """Remove a user's developer access (primary developer only)."""
        if ctx.author.id != DEVELOPER_ID:
            return await ctx.send(view=_err("Only the primary developer can remove developers."))
        if user.id == DEVELOPER_ID:
            return await ctx.send(view=_err("The primary developer can't be removed."))
        if not remove_developer(user.id):
            return await ctx.send(view=_err(f"**{user}** isn't an additional developer."))
        await ctx.send(view=_ok(f"{ES('success')} **{user}** (`{user.id}`) is no longer a developer."),
                       allowed_mentions=discord.AllowedMentions.none())

    # ── Blacklist (users) ────────────────────────────────────────
    @dev.group(name="blacklist", aliases=["bl"], invoke_without_command=True)
    async def dev_blacklist(self, ctx, user_id: int = None):
        """Blacklist a user: can't use Lumen's commands and can't add Lumen to a server."""
        if user_id is None:
            return await ctx.send(view=_info(
                "Blacklist",
                f"{ES('dot')} `{ctx.prefix}dev blacklist <id>` — Blacklist a user\n"
                f"{ES('dot')} `{ctx.prefix}dev unblacklist <id>` — Remove a user\n"
                f"{ES('dot')} `{ctx.prefix}dev blacklist list` — List blacklisted users\n"
                f"{ES('dot')} `{ctx.prefix}dev blacklistserver <id>` — Blacklist a server",
                "trash",
            ))
        if not HAS_AIOSQLITE:
            return await ctx.send(view=_err("`aiosqlite` not installed."))
        if user_id in DEVELOPER_IDS or user_id == self.bot.user.id:
            return await ctx.send(view=_err("You can't blacklist a developer or the bot itself."))
        if user_id in self.bl_users:
            return await ctx.send(view=_err(f"User `{user_id}` is already blacklisted."))

        _ensure_db_dir()
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("INSERT OR IGNORE INTO blacklisted (user_id) VALUES (?)", (user_id,))
            await db.commit()
        self.bl_users.add(user_id)

        owned = [g for g in self.bot.guilds if g.owner_id == user_id]
        extra = ""
        if owned:
            extra = (f"\n-# They own `{len(owned)}` server(s) I'm in. "
                     f"Use `{ctx.prefix}dev leaveserver <id>` if you want me out of them.")
        name = await self._user_label(user_id)
        await ctx.send(view=_ok(
            f"{ES('trash')} **{name}** (`{user_id}`) is blacklisted.\n"
            f"{ES('dot')} Can't use any {BOT_NAME} command\n"
            f"{ES('dot')} Can't add {BOT_NAME} to a server{extra}"
        ), allowed_mentions=discord.AllowedMentions.none())

    @dev_blacklist.command(name="list", aliases=["all"])
    async def dev_blacklist_list(self, ctx):
        """List blacklisted users."""
        lines = [f"{ES('dot')} `{uid}` — <@{uid}>" for uid in sorted(self.bl_users)]
        v = PagedView("Blacklisted Users", "trash", lines)
        v.message = await ctx.send(view=v, allowed_mentions=discord.AllowedMentions.none())

    @dev.command(name="unblacklist", aliases=["unbl"])
    async def dev_unblacklist(self, ctx, user_id: int):
        """Remove a user from the blacklist."""
        if not HAS_AIOSQLITE:
            return await ctx.send(view=_err("`aiosqlite` not installed."))
        if user_id not in self.bl_users:
            return await ctx.send(view=_err(f"User `{user_id}` isn't blacklisted."))
        _ensure_db_dir()
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("DELETE FROM blacklisted WHERE user_id = ?", (user_id,))
            await db.commit()
        self.bl_users.discard(user_id)
        await ctx.send(view=_ok(f"User `{user_id}` removed from the blacklist."))

    # ── Blacklist (servers) ──────────────────────────────────────
    @dev.group(name="blacklistserver", aliases=["blserver", "bls"], invoke_without_command=True)
    async def dev_blacklistserver(self, ctx, guild_id: int = None):
        """Blacklist a server: commands blocked there, and Lumen leaves / won't stay."""
        if guild_id is None:
            return await ctx.send(view=_info(
                "Blacklist Server",
                f"{ES('dot')} `{ctx.prefix}dev blacklistserver <id>` — Blacklist a server (I leave it)\n"
                f"{ES('dot')} `{ctx.prefix}dev unblacklistserver <id>` — Remove a server\n"
                f"{ES('dot')} `{ctx.prefix}dev blacklistserver list` — List blacklisted servers",
                "trash",
            ))
        if not HAS_AIOSQLITE:
            return await ctx.send(view=_err("`aiosqlite` not installed."))
        if guild_id in self.bl_guilds:
            return await ctx.send(view=_err(f"Server `{guild_id}` is already blacklisted."))

        guild = self.bot.get_guild(guild_id)
        name = guild.name if guild else None
        _ensure_db_dir()
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute(
                "INSERT OR REPLACE INTO blacklisted_servers (guild_id, name, added_at) VALUES (?, ?, ?)",
                (guild_id, name, int(time.time())),
            )
            await db.commit()
        self.bl_guilds.add(guild_id)

        status = f"{ES('dot')} Not in that server, so I'll leave right away if I'm ever added."
        if guild:
            status = f"{ES('dot')} Commands are blocked there and I'm leaving the server now."
        await ctx.send(view=_ok(
            f"{ES('trash')} Server **{name or 'Unknown'}** (`{guild_id}`) is blacklisted.\n{status}"
        ))
        if guild:
            try:
                await guild.leave()
            except discord.HTTPException:
                pass

    @dev_blacklistserver.command(name="list", aliases=["all"])
    async def dev_blacklistserver_list(self, ctx):
        """List blacklisted servers."""
        names = {}
        if HAS_AIOSQLITE:
            try:
                async with aiosqlite.connect(str(DB_PATH)) as db:
                    async with db.execute("SELECT guild_id, name FROM blacklisted_servers") as cur:
                        names = {r[0]: r[1] for r in await cur.fetchall()}
            except Exception:
                pass
        lines = []
        for gid in sorted(self.bl_guilds):
            g = self.bot.get_guild(gid)
            label = (g.name if g else None) or names.get(gid) or "Unknown server"
            lines.append(f"{ES('dot')} `{gid}` — **{label}**")
        v = PagedView("Blacklisted Servers", "trash", lines)
        v.message = await ctx.send(view=v)

    @dev.command(name="unblacklistserver", aliases=["unblserver", "unbls"])
    async def dev_unblacklistserver(self, ctx, guild_id: int):
        """Remove a server from the blacklist."""
        if not HAS_AIOSQLITE:
            return await ctx.send(view=_err("`aiosqlite` not installed."))
        if guild_id not in self.bl_guilds:
            return await ctx.send(view=_err(f"Server `{guild_id}` isn't blacklisted."))
        _ensure_db_dir()
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("DELETE FROM blacklisted_servers WHERE guild_id = ?", (guild_id,))
            await db.commit()
        self.bl_guilds.discard(guild_id)
        await ctx.send(view=_ok(f"Server `{guild_id}` removed from the blacklist."))

    # ── Antinuke ─────────────────────────────────────────────────
    @dev.group(name="antinuke", aliases=["an"], invoke_without_command=True)
    async def dev_antinuke(self, ctx):
        """Antinuke dev tools."""
        await ctx.send(view=_info(
            "Antinuke",
            f"{ES('dot')} `{ctx.prefix}dev antinuke list` — Servers using {BOT_NAME}'s antinuke\n"
            f"{ES('dot')} `{ctx.prefix}dev antinuke tables` — Show which DB tables the list reads from",
            "settings",
        ))

    @dev_antinuke.command(name="list", aliases=["servers", "guilds"])
    async def dev_antinuke_list(self, ctx):
        """List every server that uses Lumen's antinuke."""
        if not HAS_AIOSQLITE:
            return await ctx.send(view=_err("`aiosqlite` not installed."))
        ids, src = await self._antinuke_guild_ids()
        if src is None:
            return await ctx.send(view=_err(
                "I couldn't find the antinuke table in `db/`.\n"
                f"Run `{ctx.prefix}dev antinuke tables` to see what I can detect."
            ))

        known = {g.id: g for g in self.bot.guilds}
        in_bot = sorted((i for i in ids if i in known), key=lambda i: known[i].member_count or 0, reverse=True)
        gone = [i for i in ids if i not in known]
        lines = [
            f"{ES('dot')} `{i}` — **{known[i].name}** ({known[i].member_count or 0})"
            for i in in_bot
        ]
        lines += [f"{ES('dot')} `{i}` — *not in server anymore*" for i in gone]
        enabled_note = f" • enabled column: {src['ecol']}" if src["ecol"] else " • no enabled column, every row counted"
        footer = f"Source: {src['path'].name} › {src['table']}{enabled_note}"
        v = PagedView("Antinuke Servers", "settings", lines, footer=footer)
        v.message = await ctx.send(view=v)

    @dev_antinuke.command(name="tables")
    async def dev_antinuke_tables(self, ctx):
        """Show antinuke-related DB tables (for checking what `antinuke list` reads)."""
        src = await self._antinuke_source()
        rows = []
        for path, table, cols in await self._schema():
            tl = table.lower()
            if "antinuke" in tl or "anti_nuke" in tl or any("antinuke" in c.lower() for c in cols):
                rows.append(f"{path.name} › {table}\n    " + ", ".join(cols))
        if not rows:
            return await ctx.send(view=_err("No antinuke-related tables found in `db/`."))
        used = f"{src['path'].name} › {src['table']}" if src else "none"
        await self.send_long(ctx, f"Antinuke tables (list reads: {used})", "\n".join(rows), "", "db")

    # ── Automod ──────────────────────────────────────────────────
    @dev.group(name="automod", aliases=["am"], invoke_without_command=True)
    async def dev_automod(self, ctx):
        """Automod dev tools."""
        await ctx.send(view=_info(
            "Automod",
            f"{ES('dot')} `{ctx.prefix}dev automod rules` — Automod rules loaded (from the DB)\n"
            f"{ES('dot')} `{ctx.prefix}dev automod badge` — Live rule count + progress to the 100-rule badge\n"
            f"{ES('dot')} `{ctx.prefix}dev automod fill` — Create missing native rules in every server",
            "settings",
        ))

    @dev_automod.command(name="rules", aliases=["rule"])
    async def dev_automod_rules(self, ctx):
        """Show the automod rules loaded, who uses them, and how many native Discord rules Lumen holds."""
        mod = sys.modules.get("cogs.automod")
        if mod is None or not hasattr(mod, "RULES"):
            mod = next((m for n, m in sys.modules.items()
                        if n.endswith("automod") and hasattr(m, "RULES")), None)
        if mod is None or not self.bot.get_cog("AutoMod"):
            return await ctx.send(view=_err("The automod cog isn't loaded."))
        if not HAS_AIOSQLITE:
            return await ctx.send(view=_err("`aiosqlite` not installed."))

        rules = list(mod.RULES)
        db_path = getattr(mod, "DB_PATH", "db/automod.db")
        status = await ctx.send(view=_info("Automod Rules", "Counting...", "reload"))

        try:
            async with aiosqlite.connect(db_path) as db:
                async with db.execute("SELECT guild_id FROM automod WHERE enabled = 1") as cur:
                    on_ids = [r[0] for r in await cur.fetchall()]
                async with db.execute("SELECT COUNT(*) FROM automod") as cur:
                    configured = (await cur.fetchone())[0]
                async with db.execute(
                    "SELECT c.key, COUNT(*) FROM automod_rule_cfg c "
                    "JOIN automod a ON a.guild_id = c.guild_id "
                    "WHERE a.enabled = 1 AND c.enabled = 1 GROUP BY c.key"
                ) as cur:
                    per_rule = {r[0]: r[1] for r in await cur.fetchall()}
                async with db.execute(
                    "SELECT c.guild_id, c.key FROM automod_rule_cfg c "
                    "JOIN automod a ON a.guild_id = c.guild_id "
                    "WHERE a.enabled = 1 AND c.enabled = 1"
                ) as cur:
                    cfg_rows = await cur.fetchall()
                async with db.execute("SELECT DISTINCT guild_id FROM automod_blacklist") as cur:
                    has_words = {r[0] for r in await cur.fetchall()}
        except Exception as e:
            return await status.edit(view=_err(f"DB error: `{e}`"))

        # Native Discord rules each server should hold (DB only, no API calls).
        # The Blocked Words rule is only created when the server has words.
        counts: dict[int, int] = {}
        for gid, key in cfg_rows:
            if key == "words" and gid not in has_words:
                continue
            counts[gid] = counts.get(gid, 0) + 1
        native_total, per_guild = 0, []
        for gid, n in counts.items():
            g = self.bot.get_guild(gid)
            if g is None:
                continue
            native_total += n
            per_guild.append((n, g.name))
        per_guild.sort(reverse=True)

        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('settings')} **Automod Rules**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            f"{ARROW} **Rules available:** `{len(rules)}`\n"
            f"{ARROW} **Servers with automod ON:** `{len(on_ids)}` (configured: `{configured}`)\n"
            f"{ARROW} **Native Discord rules (expected):** `{native_total}`\n"
            f"{ARROW} **Max per server:** `{len(rules)}`"
        ))
        c.add_item(ui.Separator(visible=False))
        mod_lines = "\n".join(f"{ARROW} {r.title} · `{per_rule.get(r.key, 0)}`" for r in rules)
        c.add_item(ui.TextDisplay(f"**Rules · servers using it**\n{mod_lines}"))
        if per_guild:
            c.add_item(ui.Separator(visible=False))
            top = "\n".join(f"{ARROW} `{n}` · {discord.utils.escape_markdown(name)[:35]}" for n, name in per_guild[:8])
            c.add_item(ui.TextDisplay(f"**Most native rules**\n{top}"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            "-# Native rules only exist for rules that are switched ON "
            "(Blocked Words also needs at least one word). Run `automod sync` in a server to repair it."
        ))
        v.add_item(c)
        await status.edit(view=v)

    @dev_automod.command(name="badge", aliases=["count", "live", "check"])
    async def dev_automod_badge(self, ctx):
        """Live native-rule count from Discord and progress to the 'Uses AutoMod' badge."""
        cog = self.bot.get_cog("AutoMod")
        if cog is None or not hasattr(cog, "inventory"):
            return await ctx.send(view=_err("The automod cog isn't loaded."))
        status = await ctx.send(view=_info("AutoMod Badge", "Reading rules from Discord...", "reload"))
        rows = await cog.inventory()
        total = sum(r["rules"] for r in rows)
        active = sum(r["enabled"] for r in rows)
        full = sum(1 for r in rows if not r["error"] and not r["missing"])
        short = [r for r in rows if r["error"] or r["missing"]]
        per_guild = len(getattr(sys.modules.get(type(cog).__module__), "RULES", ())) or 10

        flag = "unknown"
        try:
            info = await self.bot.application_info()
            value = getattr(getattr(info, "flags", None), "value", None)
            if value is not None:
                flag = "earned" if value & AUTOMOD_BADGE_FLAG else "not yet"
        except discord.HTTPException:
            pass

        goal = AUTOMOD_BADGE_GOAL
        reached = total >= goal
        servers_needed = max(0, math.ceil((goal - total) / per_guild))
        lines = [
            f"{ARROW} **Rules owned:** `{total}/{goal}`  {_bar(total, goal)}",
            f"{ARROW} **Switched on:** `{active}`",
            f"{ARROW} **Servers:** `{len(rows)}` (full set of {per_guild}: `{full}`)",
            f"{ARROW} **Badge flag on the app:** `{flag}`",
            f"{ARROW} **Threshold:** " + ("`reached`" if reached else
                                          f"`{servers_needed}` more server(s) with a full set needed"),
        ]
        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('settings')} **AutoMod Badge**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay("\n".join(lines)))
        if short:
            c.add_item(ui.Separator(visible=False))
            out = []
            for r in sorted(short, key=lambda r: r["rules"])[:8]:
                name = discord.utils.escape_markdown(r["guild"].name)[:30]
                why = r["error"] or f"missing {len(r['missing'])}"
                out.append(f"{ARROW} `{r['rules']}/{per_guild}` · {name} — {why}")
            more = f"\n-# ... and {len(short) - 8} more" if len(short) > 8 else ""
            c.add_item(ui.TextDisplay("**Servers short of a full set**\n" + "\n".join(out) + more))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            "-# Counts rules that exist now. Discord allows 10 per server (6 keyword, 1 spam, "
            "1 preset, 1 mention, 1 profile), so 10 full servers = 100. The flag can lag behind. "
            f"`{ctx.prefix}dev automod fill` creates what is missing."
        ))
        v.add_item(c)
        await status.edit(view=v)

    @dev_automod.command(name="fill", aliases=["repair", "syncall"])
    @commands.max_concurrency(1, commands.BucketType.default)
    async def dev_automod_fill(self, ctx):
        """Create missing native rules in every server that has AutoMod on."""
        cog = self.bot.get_cog("AutoMod")
        if cog is None or not hasattr(cog, "fill_missing"):
            return await ctx.send(view=_err("The automod cog isn't loaded."))
        status = await ctx.send(view=_info(
            "AutoMod Fill", f"Working through `{len(self.bot.guilds)}` server(s)...", "reload"))
        report = await cog.fill_missing()
        created = sum(r["created"] for r in report)
        touched = sum(1 for r in report if r["created"])
        problems = [r for r in report if r["failed"] or r["note"]]
        lines = [
            f"{ARROW} **Rules created:** `{created}` in `{touched}` server(s)",
            f"{ARROW} **Servers checked:** `{len(report)}`",
        ]
        if problems:
            lines.append("\n**Needs attention**")
            for r in problems[:8]:
                name = discord.utils.escape_markdown(r["guild"].name)[:30]
                lines.append(f"{ARROW} {name} — {r['note'] or r['failed'][0][:80]}")
            if len(problems) > 8:
                lines.append(f"-# ... and {len(problems) - 8} more")
        await status.edit(view=_info("AutoMod Fill", "\n".join(lines), "settings"))

    # ── Guild helpers ────────────────────────────────────────────
    @dev.command(name="findguild", aliases=["gsearch", "fg"])
    async def dev_findguild(self, ctx, *, name: str):
        """Search the servers the bot is in by name."""
        q = name.lower()
        hits = sorted((g for g in self.bot.guilds if q in g.name.lower()),
                      key=lambda g: g.member_count or 0, reverse=True)
        if not hits:
            return await ctx.send(view=_err(f"No server matches `{discord.utils.escape_markdown(name)[:40]}`."))
        lines = [f"{ES('dot')} `{g.id}` — **{discord.utils.escape_markdown(g.name)[:40]}** "
                 f"({g.member_count or 0})" for g in hits[:10]]
        if len(hits) > 10:
            lines.append(f"-# ... and {len(hits) - 10} more, try a longer name")
        await ctx.send(view=_info(f"Servers · {len(hits)} match(es)", "\n".join(lines), "discord"))

    @dev.command(name="perms", aliases=["botperms"])
    async def dev_perms(self, ctx, guild_id: int = None):
        """Check the bot's key permissions in a server (default: this one)."""
        guild = self.bot.get_guild(guild_id) if guild_id else ctx.guild
        if guild is None:
            return await ctx.send(view=_err("Give a server ID, or run this inside a server."))
        perms = guild.me.guild_permissions
        rows = []
        for name in KEY_PERMISSIONS:
            if hasattr(perms, name):
                rows.append(f"{ES('success') if getattr(perms, name) else ES('error')} "
                            f"{name.replace('_', ' ').title()}")
        top = guild.me.top_role
        rows.append(f"{ES('dot')} Top role: **{discord.utils.escape_markdown(top.name)}** "
                    f"(position `{top.position}` of `{len(guild.roles) - 1}`)")
        await ctx.send(view=_info(f"Permissions · {discord.utils.escape_markdown(guild.name)[:40]}",
                                  "\n".join(rows), "shield"))

    # ── Emoji health ─────────────────────────────────────────────
    @dev.group(name="emojis", aliases=["emojicheck"], invoke_without_command=True)
    async def dev_emojis(self, ctx):
        """Emoji health: which keys resolve to uploaded emojis, which are stale, plus a preview."""
        entries = list(_EMGR.items())
        custom = {k: v for k, v in entries if _EMOJI_TAG_RE.fullmatch(v)}
        fallback = sorted(k for k, v in entries if k not in custom)

        stale, app_total = None, None
        if hasattr(self.bot, "fetch_application_emojis"):
            try:
                live = {e.id for e in await self.bot.fetch_application_emojis()}
                stale = sorted(k for k, v in custom.items()
                               if int(_EMOJI_TAG_RE.fullmatch(v).group(3)) not in live)
                app_total = len(live)
            except discord.HTTPException:
                pass

        lines = [
            f"{ARROW} **Keys:** `{len(entries)}` · **uploaded:** `{len(custom)}` · **fallback:** `{len(fallback)}`",
            f"{ARROW} **Application emojis on Discord:** `{app_total if app_total is not None else 'unknown'}`",
        ]
        if stale:
            lines.append(f"{ARROW} **Stale IDs (deleted on Discord):** `{len(stale)}` — "
                         + ", ".join(f"`{k}`" for k in stale[:10]))
        if fallback:
            lines.append(f"{ARROW} **Showing the fallback:** " + ", ".join(f"`{k}`" for k in fallback[:12])
                         + (" ..." if len(fallback) > 12 else ""))
        if not custom:
            lines.append(f"\n{ES('error')} Nothing is uploaded yet. Check `CLIENT_ID` in `.env` and the start-up log.")
        seen, preview = set(), []
        for v in custom.values():
            if v not in seen:
                seen.add(v)
                preview.append(v)
        body = "\n".join(lines)
        if preview:
            body += "\n\n" + " ".join(preview[:70])
        await ctx.send(view=_info("Emoji Health", body, "settings"))

    @dev_emojis.command(name="reload")
    async def dev_emojis_reload(self, ctx):
        """Reload emojis.uploaded.json into memory (new messages use it immediately)."""
        _EMGR.reload()
        ok = sum(1 for _k, v in _EMGR.items() if _EMOJI_TAG_RE.fullmatch(v))
        await ctx.send(view=_ok(f"Emoji map reloaded: `{ok}` uploaded emoji(s) resolved."))

    # ── Logs & backup ────────────────────────────────────────────
    @dev.command(name="logs", aliases=["log", "tail"])
    async def dev_logs(self, ctx, lines: int = 30):
        """Show the end of the newest file in logs/. Usage: dev logs [lines]"""
        files = sorted(Path("logs").glob("*.log"), key=lambda f: f.stat().st_mtime, reverse=True) \
            if Path("logs").is_dir() else []
        if not files:
            return await ctx.send(view=_err("No log file in `logs/`. This bot may only log to the console."))
        path = files[0]
        lines = max(1, min(lines, 200))
        text = _redact(_tail(path, lines)).strip() or "(empty)"
        if len(text) > 3700:
            text = "..." + text[-3700:]
        await ctx.send(view=_code_view(f"{path.name} · last {lines} line(s)", text, "log", "terminal"))

    @dev.command(name="backup")
    @commands.max_concurrency(1, commands.BucketType.default)
    async def dev_backup(self, ctx):
        """DM a consistent zip of every db/*.db file (never posted in the channel)."""
        if not DB_DIR.is_dir() or not any(DB_DIR.glob("*.db")):
            return await ctx.send(view=_err("No databases found in `db/`."))
        try:
            buf, count = await asyncio.to_thread(_make_backup)
        except Exception as exc:
            return await ctx.send(view=_err(f"Backup failed: `{_redact(str(exc))[:150]}`"))
        size = buf.getbuffer().nbytes
        if size > 24 * 1024 * 1024:
            return await ctx.send(view=_err(f"Backup is `{size / 1048576:.1f} MB`, too big for Discord. Copy `db/` by hand."))
        filename = f"{BOT_SLUG}-db-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
        try:
            await ctx.author.send(file=discord.File(buf, filename=filename))
        except discord.HTTPException:
            return await ctx.send(view=_err("I couldn't DM you. Open your DMs and try again."))
        await ctx.send(view=_ok(f"Backup of `{count}` database(s) sent to your DMs (`{size / 1024:.0f} KB`)."))

    # ── Emoji Tools ──────────────────────────────────────────────
    async def _fetch_emoji_image(self, session, emoji_id: int, animated):
        """Download an emoji from the Discord CDN. Returns (bytes, is_animated)."""
        base = f"https://cdn.discordapp.com/emojis/{emoji_id}"
        if animated is not False:
            async with session.get(f"{base}.gif?size=128") as r:
                if r.status == 200:
                    data = await r.read()
                    # A real animated GIF has more than one frame (graphic control ext.)
                    if data[:4] == b"GIF8" and (animated or data.count(b"\x21\xf9\x04") > 1):
                        return data, True
        async with session.get(f"{base}.png?size=128") as r:
            if r.status != 200:
                raise ValueError(f"emoji not found on CDN (HTTP {r.status}), check the ID")
            return await r.read(), False

    @dev.command(name="get")
    async def dev_get(self, ctx, *, targets: str = None):
        """Upload specific emoji(s) straight to the Developer Portal. Usage: dev get <emoji/id> [more...]"""
        if not hasattr(self.bot, "create_application_emoji"):
            return await ctx.send(view=_err("discord.py 2.5+ is required for application emojis."))
        if not targets:
            return await ctx.send(view=_err(
                f"Usage: `{ctx.prefix}dev get <emoji/id> [more...]`\n"
                f"Example: `{ctx.prefix}dev get <:name:123456789012345678>` or `{ctx.prefix}dev get 123456789012345678`"
            ))

        # Parse: (emoji_id, name | None, animated | None)
        items, seen = [], set()
        for m in _EMOJI_TAG_RE.finditer(targets):
            eid = int(m.group(3))
            if eid not in seen:
                seen.add(eid)
                items.append((eid, m.group(2), bool(m.group(1))))
        for m in _EMOJI_ID_RE.finditer(_EMOJI_TAG_RE.sub(" ", targets)):
            eid = int(m.group(0))
            if eid not in seen:
                seen.add(eid)
                items.append((eid, None, None))

        if not items:
            return await ctx.send(view=_err("No valid custom emoji or emoji ID found."))
        if len(items) > 20:
            return await ctx.send(view=_err("Max 20 emojis per command."))

        status = await ctx.send(view=_info(
            "Emoji Get", f"Uploading `{len(items)}` emoji(s) to the Developer Portal...", "reload"
        ))

        try:
            existing = {e.name for e in await self.bot.fetch_application_emojis()}
        except discord.HTTPException as e:
            return await status.edit(view=_err(f"Could not fetch application emojis: `{e}`"))

        import aiohttp
        lines, ok = [], 0
        async with aiohttp.ClientSession() as session:
            for idx, (eid, name, animated) in enumerate(items):
                if name is None:
                    cached = self.bot.get_emoji(eid)
                    if cached:
                        name, animated = cached.name, cached.animated
                    else:
                        name = f"emoji_{eid}"[:32]

                if name in existing:
                    lines.append(f"{ES('dot')} `{name}` ({eid}) — name already exists, skipped")
                    continue

                try:
                    image, _is_anim = await self._fetch_emoji_image(session, eid, animated)
                    created = await self.bot.create_application_emoji(name=name, image=image)
                    existing.add(name)
                    ok += 1
                    lines.append(f"{ES('success')} {created} `{created}`")
                except discord.HTTPException as e:
                    lines.append(f"{ES('error')} `{name}` ({eid}) — {e.text or e.status}")
                except Exception as e:
                    lines.append(f"{ES('error')} `{name}` ({eid}) — {e}")

                if idx < len(items) - 1:
                    await asyncio.sleep(0.7)

        await status.edit(view=_info(
            "Emoji Get Complete",
            "\n".join(lines) + f"\n\n-# Added {ok}/{len(items)} to the Developer Portal",
            "success" if ok else "error",
        ))

    @dev.command(name="getall")
    async def dev_getall(self, ctx, guild_id: int = None):
        """Upload every emoji of a server (default: this one) to the Developer Portal as application emojis."""
        if not hasattr(self.bot, "create_application_emoji"):
            return await ctx.send(view=_err("discord.py 2.5+ is required for application emojis."))

        guild = self.bot.get_guild(guild_id) if guild_id else ctx.guild
        if guild is None:
            return await ctx.send(view=_err(
                "Run this inside a server, or pass a valid guild ID: `dev getall <guild_id>`."
            ))
        if not guild.emojis:
            return await ctx.send(view=_err(f"**{guild.name}** has no custom emojis."))

        status = await ctx.send(view=_info(
            "Emoji Upload", f"Reading emojis from **{guild.name}**...", "reload",
        ))

        try:
            existing = {e.name for e in await self.bot.fetch_application_emojis()}
        except discord.HTTPException as e:
            return await status.edit(view=_err(f"Could not fetch application emojis: `{e}`"))

        total = len(guild.emojis)
        added = skipped = 0
        failed_list = []

        for i, emoji in enumerate(guild.emojis, 1):
            if emoji.name in existing:
                skipped += 1
                continue
            try:
                image = await emoji.read()
                await self.bot.create_application_emoji(name=emoji.name, image=image)
                existing.add(emoji.name)
                added += 1
            except discord.HTTPException as e:
                failed_list.append(f"{emoji.name}: {e.text or e.status}")
            except Exception as e:
                failed_list.append(f"{emoji.name}: {e}")

            # Rate-limit friendly + live progress
            await asyncio.sleep(0.7)
            if i % 10 == 0:
                try:
                    await status.edit(view=_info(
                        "Emoji Upload",
                        f"Progress: `{i}/{total}`\n"
                        f"{ES('success')} Added: `{added}` • Skipped: `{skipped}` • {ES('error')} Failed: `{len(failed_list)}`",
                        "reload",
                    ))
                except discord.HTTPException:
                    pass

        result = (
            f"**Source:** {guild.name} (`{guild.id}`)\n"
            f"{ES('success')} Added: `{added}`\n"
            f"{ES('dot')} Skipped (already exists): `{skipped}`\n"
            f"{ES('error')} Failed: `{len(failed_list)}`"
        )
        if failed_list:
            result += "\n\n**Failed:**\n" + "\n".join(f"• {x}" for x in failed_list[:8])
            if len(failed_list) > 8:
                result += f"\n• ... and {len(failed_list) - 8} more"

        await status.edit(view=_info("Emoji Upload Complete", result, "success"))

    # ── User Tools ───────────────────────────────────────────────
    @dev.command(name="userinfo")
    async def dev_userinfo(self, ctx, user_id: int):
        """Lookup any user."""
        try:
            user = await self.bot.fetch_user(user_id)
        except discord.NotFound:
            return await ctx.send(view=_err(f"User `{user_id}` not found."))
        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        header = ui.TextDisplay(f"{ES('user')} **{user}**")
        if user.avatar:
            c.add_item(ui.Section(header, accessory=ui.Thumbnail(
                media=discord.UnfurledMediaItem(url=user.display_avatar.url))))
        else:
            c.add_item(header)
        c.add_item(ui.Separator())
        bl = "yes" if user.id in self.bl_users else "no"
        c.add_item(ui.TextDisplay(
            f"{ES('dot')} **ID:** `{user.id}`\n"
            f"{ES('bot')} **Bot:** `{user.bot}`\n"
            f"{ES('trash')} **Blacklisted:** `{bl}`\n"
            f"{ES('timer')} **Created:** <t:{int(user.created_at.timestamp())}:R>"
        ))
        v.add_item(c)
        await ctx.send(view=v)

    @dev.command(name="dm")
    async def dev_dm(self, ctx, user_id: int, *, message: str):
        """DM any user."""
        try:
            user = await self.bot.fetch_user(user_id)
            v = ui.LayoutView()
            c = ui.Container(accent_color=DEFAULT_ACCENT)
            c.add_item(ui.TextDisplay(f"{ES('info')} **Message from {self.bot.user.name}**"))
            c.add_item(ui.Separator())
            c.add_item(ui.TextDisplay(message))
            v.add_item(c)
            await user.send(view=v)
            await ctx.send(view=_ok(f"DM sent to `{user}` (`{user_id}`)"))
        except Exception as e:
            await ctx.send(view=_err(f"Failed: `{e}`"))

    # ── Cache & Tasks ────────────────────────────────────────────
    @dev.command(name="clearcache")
    async def dev_clearcache(self, ctx):
        """Clear message cache."""
        self.bot._connection._messages.clear()
        await ctx.send(view=_ok("Message cache cleared."))

    @dev.command(name="tasks")
    async def dev_tasks(self, ctx):
        """View asyncio tasks."""
        tasks = asyncio.all_tasks()
        v = ui.LayoutView()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('terminal')} **Active Tasks [{len(tasks)}]**"))
        c.add_item(ui.Separator())
        if not tasks:
            c.add_item(ui.TextDisplay("-# No tasks running."))
        else:
            lines = []
            for i, task in enumerate(list(tasks)[:30], 1):
                name = task.get_name()
                status = ES("success") if task.done() else ES("reload")
                lines.append(f"`{i:02d}` {status} `{name}`")
            c.add_item(ui.TextDisplay("\n".join(lines)))
            if len(tasks) > 30:
                c.add_item(ui.Separator(visible=False))
                c.add_item(ui.TextDisplay(f"-# ... and {len(tasks) - 30} more"))
        v.add_item(c)
        await ctx.send(view=v)

    @dev.command(name="cancel")
    async def dev_cancel(self, ctx, task_id: int):
        """Cancel a task by index."""
        tasks = list(asyncio.all_tasks())
        if task_id < 1 or task_id > len(tasks):
            return await ctx.send(view=_err("Invalid task ID. Use `dev tasks` to list."))
        task = tasks[task_id - 1]
        task.cancel()
        await ctx.send(view=_ok(f"Cancelled task `{task.get_name()}`"))

    # ── Misc ─────────────────────────────────────────────────────
    @dev.command(name="source")
    async def dev_source(self, ctx, *, cmd_name: str):
        """Show source of a command."""
        cmd = self.bot.get_command(cmd_name)
        if not cmd:
            return await ctx.send(view=_err(f"Command `{cmd_name}` not found."))
        try:
            source = inspect.getsource(cmd.callback)
            await self.send_long(ctx, f"Source: {cmd_name}", source, "py", "code")
        except Exception as e:
            await ctx.send(view=_err(f"Could not get source: `{e}`"))

    @dev.command(name="sudo")
    async def dev_sudo(self, ctx, member: discord.Member, *, cmd: str):
        """Run a command as another user."""
        msg = ctx.message
        msg.author = member
        msg.content = ctx.prefix + cmd
        new_ctx = await self.bot.get_context(msg)
        try:
            await self.bot.invoke(new_ctx)
        except Exception as e:
            await ctx.send(view=_err(f"Sudo failed: `{e}`"))


async def setup(bot: commands.Bot):
    await bot.add_cog(DevJsk(bot))

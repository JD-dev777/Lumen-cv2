"""Emoji map: key -> application emoji, filled by the startup sync."""
import json
import re
from pathlib import Path

import discord

_UPLOADED = Path(__file__).resolve().parent.parent / "emojis.uploaded.json"
_EMOJI_RE = re.compile(r"^<(a)?:([A-Za-z0-9_]+):(\d+)>$")
FALLBACK_EMOJI = discord.PartialEmoji(name="▫️")


class _EmojiMap:
    def __init__(self):
        self._map = {}
        self.reload()

    def reload(self):
        try:
            data = json.loads(_UPLOADED.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self._map = {k: f"<:{v['name']}:{v['id']}>" for k, v in data.items()}
        return self

    def __getitem__(self, key):
        return self._map.get(key, "▫️")

    def __getattr__(self, key):
        return self[key]

    def __contains__(self, key):
        return key in self._map

    def get(self, key, default="▫️"):
        return self._map.get(key, default)

    def keys(self):
        return self._map.keys()

    def items(self):
        return self._map.items()


E = _EmojiMap()


def partial(key: str) -> discord.PartialEmoji:
    m = _EMOJI_RE.match(E[key])
    if m:
        return discord.PartialEmoji(name=m.group(2), id=int(m.group(3)))
    return FALLBACK_EMOJI

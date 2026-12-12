"""Deletes EVERY application emoji of this bot, then uploads assets/emojis/*.png."""
import asyncio
import base64
import json
import os
from pathlib import Path

import aiohttp
from dotenv import load_dotenv

load_dotenv()
BASE = Path(__file__).resolve().parent.parent
API = "https://discord.com/api/v10"


async def _request(session, method, url, **kwargs):
    for _ in range(6):
        async with session.request(method, API + url, **kwargs) as r:
            if r.status == 429:
                wait = float((await r.json()).get("retry_after", 2))
                print(f"[Emojis] Rate limited, waiting {wait:.0f}s")
                await asyncio.sleep(wait + 0.5)
                continue
            if r.status >= 300:
                raise RuntimeError(f"{method} {url} -> {r.status}: {await r.text()}")
            return None if r.status == 204 else await r.json()
    raise RuntimeError(f"{method} {url}: still rate limited")


async def run():
    token = os.getenv("DISCORD_TOKEN", "")
    files = sorted((BASE / "assets" / "emojis").glob("*.png"))
    defs = json.loads((BASE / "emojis.json").read_text(encoding="utf-8"))
    # Never delete anything unless every replacement image is on disk.
    missing = set(defs.values()) - {f.stem for f in files}
    if not token or not files or missing:
        raise RuntimeError(f"Emoji sync aborted (token or images missing: {sorted(missing)[:5]})")

    async with aiohttp.ClientSession(headers={"Authorization": f"Bot {token}"}) as s:
        app = os.getenv("CLIENT_ID") or (await _request(s, "GET", "/oauth2/applications/@me"))["id"]
        base = f"/applications/{app}/emojis"
        old = (await _request(s, "GET", base))["items"]
        (BASE / "emojis.uploaded.json").write_text("{}")
        print(f"[Emojis] Deleting {len(old)} old emoji(s)...")
        for e in old:
            await _request(s, "DELETE", f"{base}/{e['id']}")

        print(f"[Emojis] Uploading {len(files)} emoji(s)...")
        done = {}
        for f in files:
            image = "data:image/png;base64," + base64.b64encode(f.read_bytes()).decode()
            try:
                e = await _request(s, "POST", base, json={"name": f.stem, "image": image})
                done[f.stem] = e["id"]
            except RuntimeError as err:
                print(f"[Emojis] {f.stem}: {err}")

    uploaded = {k: {"name": n, "id": done[n]} for k, n in defs.items() if n in done}
    (BASE / "emojis.uploaded.json").write_text(json.dumps(uploaded, indent=1))
    print(f"[Emojis] Done: {len(done)}/{len(files)}")


if __name__ == "__main__":
    asyncio.run(run())

<h1 align="center">Lumen-Cv2</h1>


<img width="1919" height="1079" alt="image" src="https://github.com/JD-dev777/Kuroo-aio/blob/main/assets/branding/banner.png" />

<p align="center">
  An all-in-one Discord bot built with <b>discord.py</b>.<br>
  Moderation, security, tickets, giveaways, music and more, in a single bot.
</p>

---

## Table of Contents
- [Setup](#setup)
- [Features](#features)
- [Credits](#credits)

---

## Setup

### Requirements
- **Python 3.10 or newer** (recommended)
- **pip** (comes with Python)
- A **Discord account** with access to the [Discord Developer Portal](https://discord.com/developers/applications)
- A machine or host that can keep the bot running (PC, VPS, or any Python-capable host)
- For music playback: **FFmpeg** installed and available in your system `PATH`

### 1. Get the files
Download or clone the project, then open a terminal inside the project folder.

### 2. (Recommended) Create a virtual environment
```bash
python -m venv venv

# Windows
venv\Scripts\activate

# Linux / macOS
source venv/bin/activate
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Create your Discord application
1. Open the [Developer Portal](https://discord.com/developers/applications) and click **New Application**.
2. Go to the **Bot** tab, click **Reset Token**, and copy the token. Keep it secret.
3. On the same tab, enable the **Privileged Gateway Intents** the bot needs:
   - Presence Intent
   - Server Members Intent
   - Message Content Intent
4. Go to **General Information** and copy the **Application ID**. This is your `CLIENT_ID`.

### 5. Configure the environment
Copy the example file and fill it in:
```bash
cp .env.example .env
```

| Variable        | Required | Description                                                        |
|-----------------|----------|--------------------------------------------------------------------|
| `DISCORD_TOKEN` | Yes      | The bot token from the Developer Portal.                           |
| `CLIENT_ID`     | Yes      | The Application ID of your bot.                                    |
| `OWNER_IDS`     | Yes      | Discord user ID(s) of the bot owner(s). Separate several with commas. |
| `BOT_NAME`      | No       | The display name used across the bot (embeds, menus, footers).     |

> Never share your `.env` file or your token. If a token leaks, reset it immediately in the Developer Portal.

> To find a user ID: enable **Developer Mode** in Discord (Settings, Advanced), then right-click a user and choose **Copy User ID**.

### 6. Invite the bot to your server
In the Developer Portal, open **OAuth2, URL Generator**, select the scopes `bot` and `applications.commands`, give the bot the permissions it needs (Administrator is the simplest for an all-in-one bot), and open the generated link.

### 7. Run the bot
```bash
python main.py
```

### Emojis
Every time the bot starts, it **deletes ALL application emojis of this bot** and uploads everything in `assets/emojis/` again. The SVG sources are in `assets/svg/`.
- Only use this bot application for Lumen-Cv2. Do not reuse an application whose emojis you want to keep.
- A start can take a few extra seconds while the emojis upload.

### Troubleshooting
| Problem | What to check |
|---------|---------------|
| Bot does not start | Check that `DISCORD_TOKEN` is correct and that `.env` is in the project root. |
| Bot is online but ignores commands | Make sure the privileged intents are enabled in the Developer Portal. |
| Slash commands do not appear | Re-invite the bot with the `applications.commands` scope and wait a few minutes. |
| No music | Install FFmpeg and make sure it is in your `PATH`. |
| Missing module error | Run `pip install -r requirements.txt` again, inside your virtual environment. |

---

## Features

### Moderation
Keep your community clean with the tools moderators need every day.
- Kick, ban and unban members
- Timeout (mute) and untimeout members
- Warn members and keep track of warnings
- Bulk-delete messages to clear spam quickly
- Lock and unlock channels, and set slowmode
- Clear reasons attached to every action for accountability

### Security
Protect your server from raids, spam and abuse.
- Anti-spam and anti-raid protection
- Protection against unwanted links and mass mentions
- Safeguards against dangerous actions such as mass channel or role deletion
- Whitelist for trusted users and roles
- Automatic punishments when a protection is triggered

### Tickets
A clean support system for your members.
- Members open a private ticket channel with one click
- Only the member and your staff can see the ticket
- Staff can claim, close and review tickets
- Configurable support roles and ticket category
- Keeps support organized instead of scattered across public channels

### Giveaways
Run giveaways without third-party bots.
- Start a giveaway with a prize, duration and number of winners
- Members join by reacting or pressing a button
- Winners are picked fairly and at random when time runs out
- End a giveaway early or reroll the winners if needed

### Music
Play music in your voice channels.
- Play songs by name or link
- Queue, skip, pause, resume and stop controls
- Volume control and loop options
- Powered by FFmpeg for audio playback

### Menus and Design
- Minimal **single-dropdown help menu**: pick a category and see its commands, with no cluttered pages
- Consistent embeds with your bot's name set by `BOT_NAME`
- Custom, recolored icon set uploaded automatically as application emojis

### And more
Lumen-Cv2 also includes extra utility and fun commands so you do not need a separate bot for every small job. Use the help menu in Discord to see everything available.

---

## Credits

<table align="center">
<tr>
<td align="center" width="500">ORBIT DEVELOPMENT

<br>Developed by

<a href="https://discord.com/users/1560653297482731542">
  <b>\_.\_natsuki.\_.subaru\_.\_</b>
</a><br><sub>Discord ID: 1560653297482731542</sub>

</td>
</tr>
</table>

### Third-party
- [discord.py](https://github.com/Rapptz/discord.py): the library Lumen-Cv2 is built on
- [Lucide](https://lucide.dev): icons (ISC license), recolored for this project
- [FFmpeg](https://ffmpeg.org): audio processing for music playback

### Contact and permission
For commercial use, publishing a modified version, or custom bot work, contact **ORBIT DEVELOPMENT** on Discord: `_._natsuki._.subaru_._` (ID `1560653297482731542`).

### License
Licensed under **ODNC v1.0**, non-commercial only. See [LICENSE](LICENSE) for the full terms.

<p align="center">
  <sub>© 2026 ORBIT DEVELOPMENT · Lumen-Cv2</sub>
</p>

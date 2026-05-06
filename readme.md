# 🎬 PromoCourier

A Telegram bot that broadcasts promotional messages to chats organized in folders. Compose promos on the fly or reuse saved messages, schedule runs with repeat intervals, scan your folders for dead chats, and manage your broadcast lists — all from inline menus.

---

## ✨ Features

### Broadcasting
- **Compose Promo** — Send a text, image, video, or any media message to the bot to use as your promo
- **Load Saved Msg** — Pulls the most recent message from your Saved Messages as the promo
- **Repeat Last Run** — Re-broadcast the last promo to the same set of folders with one tap
- **Plan Promo Run** — Schedule broadcasts for later with configurable repeat intervals
- **Abort Broadcast** — Stop a running broadcast mid-flight

### Folder Management
- **Combine** — Merge multiple folders into one
- **Rename** — Change folder names from the bot
- **Remove** — Delete folders without leaving Telegram
- **Refresh** — Reload the folder list at any time

### Scan & Clean
- **Scan Dead** — Find chats where you're banned, restricted, or no longer have access
- **Scan Admin** — List all chats where you hold admin or owner permissions
- **Scan Groups** — List every group-type chat in your folders
- **Scan Channels** — List every channel-type chat in your folders
- **Scan Size** — Sort groups by member count (largest first)
- **Scan Active** — Sort groups by most recent activity
- **Scan Help** — Full reference for all scan commands
- **Clean Dead** — Remove dead chats from all folders in one pass
- **Create Folders from Scans** — Build new broadcast lists directly from scan results (including Top 50 / Top 100 for size and activity)

### Scheduling
- **Broadcast Now** — Start immediately
- **Delay** — 30 min, 60 min, or custom delay
- **Repeat Intervals** — Every 15, 30, 60 minutes or custom
- **Repeat Count** — 1 to 10 automatic repeats
- **Summary Confirmation** — Review all settings before committing

---

## 📋 Prerequisites

- **Python 3.7+**
- A **Telegram account** with chat folders configured
- A **Telegram Bot Token** from [@BotFather](https://t.me/BotFather)

---

## 🚀 Setup

### 1. Install Dependencies

```bash
pip install telethon
```

### 2. Get API Credentials

1. Go to [my.telegram.org](https://my.telegram.org)
2. Log in with your phone number
3. Click **API development tools**
4. Create a new application
5. Copy your **API ID** and **API Hash**

### 3. Generate a Session String

Run the included generator:

```bash
python gen_string.py
```

Enter your API ID, API Hash, and phone number when prompted. A code will be sent to your Telegram — enter it to get your session string.

### 4. Create Your Bot

1. Open Telegram and search for **@BotFather**
2. Send `/newbot` and follow the prompts
3. Copy the **Bot Token**

### 5. Configure

Create a `.env` file in the same directory as `pb.py`:

```env
BOT_TOKEN=123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11
USER_API_ID=12345678
USER_API_HASH=your_api_hash_here
USER_SESSION_STRING=your_session_string_here
ALLOWED_USERS=123456789
MY_GROUP_LINK=https://t.me/your_group_or_channel
```

| Variable | Description |
|---|---|
| `BOT_TOKEN` | Token from @BotFather |
| `USER_API_ID` | Your API ID from my.telegram.org (integer, no quotes) |
| `USER_API_HASH` | Your API hash from my.telegram.org |
| `USER_SESSION_STRING` | String session from `gen_string.py` |
| `ALLOWED_USERS` | Comma-separated Telegram user IDs who can use the bot |
| `MY_GROUP_LINK` | Link to your group or channel — appears as a button on the main menu |

To find your Telegram user ID, message [@userinfobot](https://t.me/userinfobot).

### 6. Create Chat Folders

PromoCourier broadcasts to **Telegram Chat Folders** (not groups). Create them in your Telegram app:

- **Settings** → **Chat Folders** → **Create New Folder** → Name it and add the chats you want to broadcast to

---

## ▶️ Running the Bot

```bash
python pb.py
```

You should see:
```
Starting user client...
Starting bot client...
PromoCourier is READY!
```

To run in the background (Windows):
```bash
pythonw pb.py
```

Or use a service manager like PM2:
```bash
pm2 start pb.py --name promocourier --interpreter python
```

---

## 📖 Menu Structure

```
/start
├── 🔄 Repeat Last Run          — Re-broadcast last promo to same folders
├── 📅 Plan Promo Run
│   ├── ✏️ Compose Promo        — Send a new message to use as promo
│   └── 📥 Load Saved Msg       — Pull latest message from Saved Messages
│       └── 📁 Select Folders   — Multi-select target folders
│           ├── 🚀 Broadcast Now
│           ├── ⏰ in 30 min
│           ├── ⏰ in 60 min
│           └── ⏱️ Custom Delay — Send number of minutes
│               └── 🔁 Repeat Interval (optional)
│                   ├── Every 15 / 30 / 60 min
│                   └── Custom — Send seconds between repeats
│                       └── 🔢 Repeat Count (optional)
│                           ├── 1–10 times
│                           └── No Repeat
│                               └── ✅ Summary & Confirm
├── 👥 My Group                 — Opens your custom group link
├── 📂 Folder MGMT
│   ├── 🔗 Combine              — Merge folders: "1, 2 > NewName"
│   ├── ✏️ Rename               — Rename: "old > new"
│   ├── 🗑️ Remove              — Delete by number or name
│   └── 🔄 Refresh              — Reload folder list
└── 📊 Scan & Clean
    ├── 💀 Scan Dead Chats      — Find banned/restricted/inaccessible
    ├── 👑 Scan Admin           — Where you're admin/owner
    ├── 👥 Scan Groups          — All group-type chats
    ├── 📺 Scan Channels        — All channel-type chats
    ├── 📏 Scan Size            — Sorted by member count
    │   ├── 📁 Folder All       — Create folder from all
    │   ├── 📁 Top 50           — Create folder from top 50
    │   └── 📁 Top 100          — Create folder from top 100
    ├── 🔥 Scan Active          — Sorted by recent activity
    │   ├── 📁 Folder All       — Create folder from all
    │   ├── 📁 Top 50           — Create folder from top 50
    │   └── 📁 Top 100          — Create folder from top 100
    ├── 📖 Scan Help            — Command reference
    └── 🧹 Clean Dead Chats     — Remove dead from all folders
```

---

## 🔧 Commands

| Command | Description |
|---|---|
| `/start` | Open the main menu |
| `/scan` | Show scan dashboard with unique chat count |
| `/scan dead` | Find inaccessible chats |
| `/scan admin` | Find chats where you're admin |
| `/scan groups` | List all groups |
| `/scan channels` | List all channels |
| `/scan size` | Sort groups by member count |
| `/scan active` | Sort groups by activity |
| `/scan dead create <name>` | Create folder from dead chats |
| `/scan size top50 create <name>` | Folder from top 50 largest |
| `/scan active top50 create <name>` | Folder from top 50 most active |
| `/scan all create <name>` | Folder from ALL unique chats |
| `/clean dead` | Remove dead chats from all folders |
| `/scanhelp` | Full scan command reference |

> **Tip:** Inline buttons appear after scans so you can create folders without typing commands.

---

## ⚠️ Important Notes

- **Rate Limits:** Built-in delays (0.5–2s between sends, 5s after every 20 messages) prevent flood waits. Do not reduce these.
- **Session Security:** Your session string gives full access to your Telegram account. Never commit it to version control or share it.
- **Folders Required:** You must create chat folders in Telegram first. The bot reads from them but cannot create them.
- **Allowed Users:** Only user IDs listed in `ALLOWED_USERS` can interact with the bot. Everyone else is silently ignored.
- **Persistence:** Scheduled jobs are saved to `scheduled_jobs.json` and survive restarts.

---

## 🛠️ Troubleshooting

| Issue | Solution |
|---|---|
| **No folders found** | Create chat folders in Telegram Settings → Chat Folders and add chats to them |
| **Saved Messages is empty** | Forward a message to your Saved Messages first |
| **Flood wait error** | The bot handles this automatically — it will pause and resume |
| **Session expired** | Run `gen_string.py` again to get a fresh session string |
| **Bot not responding** | Check that `BOT_TOKEN` is correct and the bot is running |
| **Unicode/crash on scan** | Folder names with special characters are sanitized; if it persists, rename the folder without emojis |
| **Peer ID not found** | The bot user client may not have access to that chat. Add the account to the chat or folder |
| **Scheduled jobs lost** | Check `scheduled_jobs.json` exists in the same directory as `pb.py` |

---

## 📁 File Structure

```
promocourier/
├── pb.py              # Main bot script
├── gen_string.py      # Session string generator
├── .env.example       # Template for environment variables
├── .env               # Your credentials (gitignored)
├── .gitignore         # Excludes sessions, secrets, and generated files
├── scheduled_jobs.json # Persistent job queue (created at runtime)
└── README.md          # This file
```

---

## 📄 License

This project is provided as-is for personal use. Use responsibly and respect Telegram's Terms of Service.

---

Built with [Telethon](https://github.com/LonamiWebs/Telethon) — A powerful Python Telegram client library.

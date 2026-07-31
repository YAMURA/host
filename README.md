# Script-Hosting Telegram Bot

A Telegram bot that lets **approved** users upload `.py` / `.js` scripts and
have the bot run them as background processes 24/7 — start, stop, view logs,
delete, and auto-restart on reboot.

## ⚠️ Read this first — security model

This bot's entire job is to **execute code sent by other people**. That is
remote code execution by design. The bot includes:

- A **whitelist**: nobody can upload or run anything until you `/approve`
  their Telegram user ID. Only you (`OWNER_ID`) are auto-approved.
- **CPU-time and memory rlimits** on each spawned process (Unix), so a
  buggy/runaway script gets killed instead of eating the whole box.
- File-size limits and an extension allowlist (`.py`, `.js` only).

What it does **not** do: sandbox the filesystem, network, or syscalls. A
script you approve can still read files, make HTTP requests, spawn more
processes, etc. Treat "approving" a user the same as giving them a shell
account on your server. If you want to let *untrusted* strangers run code,
put real isolation underneath this (Docker container per script, gVisor,
firejail, a dedicated low-privilege VM/user) before removing the whitelist.

## Features

- Upload a script by just sending the file to the bot
- `/run <name>`, `/stop <name>`, `/logs <name>`, `/delete <name>`, `/myscripts`
- Owner/admin commands: `/pending`, `/approve <id>`, `/block <id>`, `/allusers`, `/stopall`
- SQLite persistence — survives bot restarts
- Auto-restart of previously-running scripts on boot (toggle in `config.py`)
- Background watchdog that detects crashed scripts and notifies the owner

## Setup

1. **Create the bot** — message [@BotFather](https://t.me/BotFather) on
   Telegram, run `/newbot`, and copy the token it gives you.

2. **Get your user ID** — message [@userinfobot](https://t.me/userinfobot)
   to get your numeric Telegram ID.

3. **Install dependencies** (Python 3.10+ recommended; install Node.js too
   if you want to host `.js` scripts):

   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```

4. **Configure:**

   ```bash
   cp .env.example .env
   # edit .env and set BOT_TOKEN and OWNER_ID
   ```

5. **Run it:**

   ```bash
   python3 bot.py
   ```

6. Message your bot on Telegram, send `/start`, then upload a `.py` or
   `.js` file. As the owner you're auto-approved. For anyone else, run
   `/pending` then `/approve <user_id>`.

## Keeping it running 24/7

The bot process itself needs to stay alive for it to host anything (and for
auto-restart-on-boot to work). Two common options:

### Option A — systemd (Linux)

Create `/etc/systemd/system/hoster-bot.service`:

```ini
[Unit]
Description=Telegram Script Hosting Bot
After=network.target

[Service]
Type=simple
WorkingDirectory=/path/to/telegram_bot_hoster
ExecStart=/path/to/telegram_bot_hoster/venv/bin/python3 bot.py
Restart=always
RestartSec=5
EnvironmentFile=/path/to/telegram_bot_hoster/.env

[Install]
WantedBy=multi-user.target
```

Then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hoster-bot
sudo journalctl -u hoster-bot -f   # view logs
```

### Option B — Docker

```dockerfile
FROM python:3.12-slim
RUN apt-get update && apt-get install -y nodejs npm && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["python3", "bot.py"]
```

```bash
docker build -t hoster-bot .
docker run -d --name hoster-bot --env-file .env -v $(pwd)/data:/app/user_scripts -v $(pwd)/logs:/app/logs hoster-bot
```

(For real isolation, you'd go a step further and have the *bot* launch each
user script inside its own container rather than as a direct subprocess —
happy to help build that out if you want to go there.)

## Project layout

```
telegram_bot_hoster/
├── bot.py              # Telegram handlers, entrypoint
├── config.py            # all tunables (limits, paths, allowed extensions)
├── database.py           # SQLite: users + scripts
├── process_manager.py    # spawn/stop/monitor subprocesses, resource limits
├── requirements.txt
├── .env.example
├── user_scripts/         # uploaded scripts land here (created at runtime)
└── logs/                 # per-script stdout/stderr logs (created at runtime)
```

## Tuning limits

Edit `config.py`:

| Setting | Meaning |
|---|---|
| `MAX_FILE_SIZE_MB` | max uploaded script size |
| `MAX_SCRIPTS_PER_USER` | how many scripts one user can host at once |
| `CPU_TIME_LIMIT_SEC` | hard CPU-seconds cap before the OS kills a script |
| `MEM_LIMIT_MB` | hard memory cap per script (Unix only) |
| `AUTO_RESTART_ON_BOOT` | relaunch scripts that were running when the bot last stopped |
| `MONITOR_INTERVAL_SEC` | how often the crash-watchdog checks processes |

## Extending

- Add more languages by adding an entry to `ALLOWED_EXTENSIONS` in
  `config.py` (extension → interpreter binary), e.g. `".rb": "ruby"`.
- Want per-script environment variables or a `requirements.txt`
  auto-install step for Python uploads? That's a natural next feature —
  ask and I can add it.

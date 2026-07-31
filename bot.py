"""
Script-Hosting Telegram Bot
============================
Lets approved users upload .py / .js scripts, then start / stop / monitor
them as long-running background processes, with logs available in-chat.

Run:
    python3 bot.py

See README.md for setup, whitelist, and deployment (systemd/Docker) notes.
"""
import asyncio
import functools
import inspect
import logging
import os
import re

from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

import config
import database as db
import process_manager as pm

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("hoster-bot")

router = Router()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def sanitize_name(raw: str) -> str:
    name = os.path.splitext(raw)[0]
    name = re.sub(r"[^a-zA-Z0-9_\-]", "_", name).strip("_")
    return name[:40] or "script"


def require_approved(func):
    # aiogram's DI system injects whatever context data is available
    # (dispatcher, bot, state, event_from_user, command, ...) into any
    # handler whose signature can accept it -- and an open **kwargs on the
    # wrapper looks like it can accept everything. We only want to forward
    # to the *real* handler the specific parameters it actually declares,
    # otherwise it blows up with e.g. "got an unexpected keyword argument
    # 'dispatcher'".
    sig = inspect.signature(func)
    accepted_params = set(sig.parameters.keys())

    @functools.wraps(func)
    async def wrapper(message: Message, **kwargs):
        user_id = message.from_user.id
        db.register_user_if_new(user_id, message.from_user.username)
        status = db.get_user_status(user_id)
        if status != "approved":
            if status == "blocked":
                await message.answer("You've been blocked from using this bot.")
            else:
                await message.answer(
                    "Your access request has been submitted. "
                    "An admin needs to approve you before you can upload or run scripts."
                )
            return
        filtered_kwargs = {k: v for k, v in kwargs.items() if k in accepted_params}
        return await func(message, **filtered_kwargs)
    return wrapper


def is_owner(user_id: int) -> bool:
    return user_id == config.OWNER_ID


# ---------------------------------------------------------------------------
# Basic commands
# ---------------------------------------------------------------------------

@router.message(Command("start"))
async def cmd_start(message: Message):
    db.register_user_if_new(message.from_user.id, message.from_user.username)
    status = db.get_user_status(message.from_user.id)
    text = (
        "👋 <b>Script Hosting Bot</b>\n\n"
        "Send me a <code>.py</code> or <code>.js</code> file and I'll host it for you "
        "as a background process.\n\n"
        "<b>Commands</b>\n"
        "/myscripts – list your scripts\n"
        "/run &lt;name&gt; – start a script\n"
        "/stop &lt;name&gt; – stop a script\n"
        "/logs &lt;name&gt; – show recent output\n"
        "/delete &lt;name&gt; – remove a script\n"
        "/help – show this again\n"
    )
    if status != "approved":
        text += "\n⏳ You're not approved yet. An admin will need to run /approve on your account."
    await message.answer(text)


@router.message(Command("help"))
async def cmd_help(message: Message):
    await cmd_start(message)


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------

@router.message(F.document)
@require_approved
async def handle_document(message: Message):
    doc = message.document
    ext = os.path.splitext(doc.file_name or "")[1].lower()

    if ext not in config.ALLOWED_EXTENSIONS:
        await message.answer(
            f"Unsupported file type '{ext}'. Allowed: {', '.join(config.ALLOWED_EXTENSIONS)}"
        )
        return

    if doc.file_size and doc.file_size > config.MAX_FILE_SIZE_MB * 1024 * 1024:
        await message.answer(f"File too large. Max size is {config.MAX_FILE_SIZE_MB} MB.")
        return

    user_id = message.from_user.id
    if db.count_scripts_by_user(user_id) >= config.MAX_SCRIPTS_PER_USER:
        await message.answer(
            f"You've reached the limit of {config.MAX_SCRIPTS_PER_USER} scripts. "
            f"Delete one with /delete <name> first."
        )
        return

    name = sanitize_name(doc.file_name)
    if db.get_script(user_id, name):
        # de-duplicate name
        i = 2
        while db.get_script(user_id, f"{name}_{i}"):
            i += 1
        name = f"{name}_{i}"

    user_dir = os.path.join(config.SCRIPTS_DIR, str(user_id))
    os.makedirs(user_dir, exist_ok=True)
    dest_path = os.path.join(user_dir, f"{name}{ext}")

    file = await message.bot.get_file(doc.file_id)
    await message.bot.download_file(file.file_path, destination=dest_path)

    interpreter = config.ALLOWED_EXTENSIONS[ext]
    db.add_script(user_id, name, doc.file_name, dest_path, interpreter)

    await message.answer(
        f"✅ Saved as <b>{name}</b>\n"
        f"Start it with:\n<code>/run {name}</code>"
    )


# ---------------------------------------------------------------------------
# Script lifecycle
# ---------------------------------------------------------------------------

@router.message(Command("myscripts"))
@require_approved
async def cmd_myscripts(message: Message):
    scripts = db.get_scripts_by_user(message.from_user.id)
    if not scripts:
        await message.answer("You have no scripts yet. Just send me a .py or .js file.")
        return
    lines = ["<b>Your scripts</b>"]
    for s in scripts:
        running = pm.is_running(s["pid"]) if s["status"] == "running" else False
        state = "🟢 running" if running else ("🔴 crashed" if s["status"] == "running" else "⚪ stopped")
        lines.append(f"• <b>{s['name']}</b> ({s['language']}) — {state}")
    await message.answer("\n".join(lines))


@router.message(Command("run"))
@require_approved
async def cmd_run(message: Message, command: CommandObject):
    name = (command.args or "").strip()
    if not name:
        await message.answer("Usage: /run <name>")
        return
    user_id = message.from_user.id
    script = db.get_script(user_id, name)
    if not script:
        await message.answer(f"No script named '{name}'. See /myscripts.")
        return
    if script["status"] == "running" and pm.is_running(script["pid"]):
        await message.answer(f"'{name}' is already running.")
        return

    log_path = os.path.join(config.LOGS_DIR, f"{user_id}_{name}.log")
    try:
        pid = pm.start_process(script["path"], script["language"], log_path)
    except Exception as e:
        await message.answer(f"Failed to start '{name}': {e}")
        return

    db.update_script_status(script["id"], "running", pid)
    await message.answer(f"▶️ Started '{name}' (pid {pid}).")


@router.message(Command("stop"))
@require_approved
async def cmd_stop(message: Message, command: CommandObject):
    name = (command.args or "").strip()
    if not name:
        await message.answer("Usage: /stop <name>")
        return
    user_id = message.from_user.id
    script = db.get_script(user_id, name)
    if not script:
        await message.answer(f"No script named '{name}'. See /myscripts.")
        return
    if script["status"] != "running":
        await message.answer(f"'{name}' is not running.")
        return

    ok = pm.stop_process(script["pid"])
    db.update_script_status(script["id"], "stopped", None)
    await message.answer(f"⏹ Stopped '{name}'." if ok else f"'{name}' was already stopped.")


@router.message(Command("logs"))
@require_approved
async def cmd_logs(message: Message, command: CommandObject):
    name = (command.args or "").strip()
    if not name:
        await message.answer("Usage: /logs <name>")
        return
    user_id = message.from_user.id
    script = db.get_script(user_id, name)
    if not script:
        await message.answer(f"No script named '{name}'. See /myscripts.")
        return

    log_path = os.path.join(config.LOGS_DIR, f"{user_id}_{name}.log")
    tail = pm.tail_log(log_path, config.LOG_TAIL_LINES)
    if len(tail) > 3500:
        tail = tail[-3500:]
    await message.answer(f"<b>Logs for {name}</b>\n<pre>{tail}</pre>")


@router.message(Command("delete"))
@require_approved
async def cmd_delete(message: Message, command: CommandObject):
    name = (command.args or "").strip()
    if not name:
        await message.answer("Usage: /delete <name>")
        return
    user_id = message.from_user.id
    script = db.get_script(user_id, name)
    if not script:
        await message.answer(f"No script named '{name}'. See /myscripts.")
        return

    if script["status"] == "running":
        pm.stop_process(script["pid"])

    try:
        if os.path.exists(script["path"]):
            os.remove(script["path"])
    except OSError:
        pass

    db.delete_script(script["id"])
    await message.answer(f"🗑 Deleted '{name}'.")


# ---------------------------------------------------------------------------
# Admin commands
# ---------------------------------------------------------------------------

@router.message(Command("pending"))
async def cmd_pending(message: Message):
    if not is_owner(message.from_user.id):
        return
    pending = db.list_users(status="pending")
    if not pending:
        await message.answer("No pending requests.")
        return
    lines = ["<b>Pending approval</b>"]
    for u in pending:
        uname = f"@{u['username']}" if u["username"] else "(no username)"
        lines.append(f"• <code>{u['user_id']}</code> {uname}")
    lines.append("\nApprove with /approve <user_id>")
    await message.answer("\n".join(lines))


@router.message(Command("approve"))
async def cmd_approve(message: Message, command: CommandObject):
    if not is_owner(message.from_user.id):
        return
    if not command.args or not command.args.strip().isdigit():
        await message.answer("Usage: /approve <user_id>")
        return
    uid = int(command.args.strip())
    db.set_user_status(uid, "approved")
    await message.answer(f"✅ Approved user {uid}.")
    try:
        await message.bot.send_message(uid, "🎉 You've been approved! Send /start to begin, then upload a script.")
    except Exception:
        pass


@router.message(Command("block"))
async def cmd_block(message: Message, command: CommandObject):
    if not is_owner(message.from_user.id):
        return
    if not command.args or not command.args.strip().isdigit():
        await message.answer("Usage: /block <user_id>")
        return
    uid = int(command.args.strip())
    db.set_user_status(uid, "blocked")
    # stop any of their running scripts
    for s in db.get_scripts_by_user(uid):
        if s["status"] == "running":
            pm.stop_process(s["pid"])
            db.update_script_status(s["id"], "stopped", None)
    await message.answer(f"🚫 Blocked user {uid} and stopped their scripts.")


@router.message(Command("allusers"))
async def cmd_allusers(message: Message):
    if not is_owner(message.from_user.id):
        return
    users = db.list_users()
    lines = ["<b>All users</b>"]
    for u in users:
        uname = f"@{u['username']}" if u["username"] else "(no username)"
        lines.append(f"• <code>{u['user_id']}</code> {uname} — {u['status']}")
    await message.answer("\n".join(lines))


@router.message(Command("stopall"))
async def cmd_stopall(message: Message):
    if not is_owner(message.from_user.id):
        return
    count = 0
    for s in db.get_all_scripts():
        if s["status"] == "running":
            pm.stop_process(s["pid"])
            db.update_script_status(s["id"], "stopped", None)
            count += 1
    await message.answer(f"⏹ Stopped {count} running script(s).")


# ---------------------------------------------------------------------------
# Background watchdog: detect crashed processes
# ---------------------------------------------------------------------------

async def monitor_loop(bot: Bot):
    while True:
        await asyncio.sleep(config.MONITOR_INTERVAL_SEC)
        try:
            for s in db.get_all_running_scripts():
                if not pm.is_running(s["pid"]):
                    db.update_script_status(s["id"], "crashed", None)
                    try:
                        await bot.send_message(
                            s["user_id"],
                            f"⚠️ Your script '{s['name']}' stopped unexpectedly. "
                            f"Check /logs {s['name']} and restart with /run {s['name']}."
                        )
                    except Exception:
                        pass
        except Exception:
            log.exception("monitor loop error")


async def restart_previously_running(bot: Bot):
    if not config.AUTO_RESTART_ON_BOOT:
        return
    for s in db.get_all_running_scripts():
        log_path = os.path.join(config.LOGS_DIR, f"{s['user_id']}_{s['name']}.log")
        try:
            pid = pm.start_process(s["path"], s["language"], log_path)
            db.update_script_status(s["id"], "running", pid)
            log.info("Restarted script %s for user %s (pid %s)", s["name"], s["user_id"], pid)
        except Exception:
            db.update_script_status(s["id"], "crashed", None)
            log.exception("Failed to restart script %s", s["name"])


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

async def main():
    if not config.BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is not set. Copy .env.example to .env and fill it in.")
    if not config.OWNER_ID:
        log.warning("OWNER_ID is not set — no one will have admin/approve rights.")

    db.init_db(config.OWNER_ID)

    bot = Bot(token=config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)

    await restart_previously_running(bot)
    asyncio.create_task(monitor_loop(bot))

    log.info("Bot starting...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

"""
Central configuration for the Script-Hosting Telegram Bot.
All values can be overridden via environment variables / a .env file.
"""
import os
from dotenv import load_dotenv

load_dotenv()

# --- Telegram ---
BOT_TOKEN = os.getenv("BOT_TOKEN", "8888908784:AAHAOLVnVAYua0PPvZk8p_lBqVixVOkko94")
OWNER_ID = int(os.getenv("OWNER_ID", "8477982865"))  # your Telegram user id -> auto-approved admin

# --- Paths ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.join(BASE_DIR, "user_scripts")
LOGS_DIR = os.path.join(BASE_DIR, "logs")
DB_PATH = os.path.join(BASE_DIR, "bot_data.db")

os.makedirs(SCRIPTS_DIR, exist_ok=True)
os.makedirs(LOGS_DIR, exist_ok=True)

# --- Limits (safety net, NOT a real sandbox) ---
MAX_FILE_SIZE_MB = 5
MAX_SCRIPTS_PER_USER = 5
CPU_TIME_LIMIT_SEC = 3600        # hard CPU-seconds cap per running script (Unix only)
MEM_LIMIT_MB = 256               # hard address-space cap per running script (Unix only)
LOG_TAIL_LINES = 60              # lines shown by /logs

# --- Allowed script types: extension -> interpreter executable ---
ALLOWED_EXTENSIONS = {
    ".py": "python3",
    ".js": "node",
}

# --- Behavior ---
AUTO_RESTART_ON_BOOT = True      # re-launch scripts that were "running" before a bot restart
MONITOR_INTERVAL_SEC = 30        # how often the background watchdog checks processes

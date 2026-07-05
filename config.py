import os
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
TIMEZONE = os.getenv("TIMEZONE", "Africa/Lagos")
OWNER_TELEGRAM_ID = int(os.getenv("OWNER_TELEGRAM_ID", "0"))

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "jarvis.db")

# Default meal check-in times (24h). User can override with /setmeals
DEFAULT_MEAL_TIMES = ["08:00", "13:00", "19:00"]

# Nightly reflection time
DEFAULT_CHECKIN_TIME = "22:00"

# Morning brief time
DEFAULT_MORNING_TIME = "06:30"

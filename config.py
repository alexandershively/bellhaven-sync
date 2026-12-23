import os
from dotenv import load_dotenv

load_dotenv()

WEB_BASE_URL = os.getenv("BH_WEB_BASE", "https://analyst-assessment-production.up.railway.app").rstrip("/")
API_BASE_URL = os.getenv("BH_API_BASE", f"{WEB_BASE_URL}/api/v1").rstrip("/")
API_TOKEN = os.getenv("BH_TOKEN", "")
BELLHAVEN_PARENT_ID = os.getenv("BH_PARENT_ID", "0015QAPLGS3FVYEEEM")
DB_PATH = os.getenv("BH_DB_PATH", "state.db")

if not API_TOKEN:
    raise RuntimeError("BH_TOKEN is not set. Check your .env file.")

import hashlib
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
MODE = os.getenv("ADROBOT_MODE", "demo")
TRACKER = os.getenv("KEITARO_URL", "").strip().rstrip("/")
KEY = os.getenv("KEITARO_API_KEY", "").strip()

if MODE not in {"demo", "live"}:
    raise ValueError("ADROBOT_MODE должен быть demo или live.")
if MODE == "live":
    address = urlsplit(TRACKER)
    if (address.scheme != "https" or not address.hostname or address.username
            or address.password or address.path or address.query or address.fragment or not KEY):
        raise ValueError("Задайте KEITARO_URL (https://ваш-домен) и KEITARO_API_KEY в .env.")

store = Path(os.environ.get("ADROBOT_DATA_DIR", ROOT / "data")).resolve()
store.mkdir(parents=True, exist_ok=True)
namespace = "demo" if MODE == "demo" else hashlib.sha256(TRACKER.encode()).hexdigest()[:16]
DB_PATH = store / f"{namespace}.sqlite3"

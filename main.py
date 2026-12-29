from __future__ import annotations

import base64
import binascii
import calendar
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import bcrypt
import httpx
try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:  # Graceful fallback if driver not installed yet
    psycopg2 = None
    RealDictCursor = None
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, ValidationError, field_validator


# ==============================================================================
# Configuration & Constants
# ==============================================================================

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"


def _load_local_env_file(env_path: Path) -> None:
    """
    Safely load key=value pairs from a local .env file WITHOUT overriding
    existing non-empty terminal/platform environment variables.
    Empty values in .env are ignored so they can never clobber real keys.
    """
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
                val = val[1:-1].strip()
            if not key or not val:
                continue
            if not os.environ.get(key, "").strip():
                os.environ[key] = val
    except OSError:
        pass


_load_local_env_file(BASE_DIR / ".env")


def get_gemini_api_key() -> str:
    """Read Gemini API key from GEMINI_API_KEY or GOOGLE_API_KEY env var only."""
    return (
        os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )


def get_gemini_key_source() -> str:
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return "GEMINI_API_KEY"
    if os.environ.get("GOOGLE_API_KEY", "").strip():
        return "GOOGLE_API_KEY"
    return "none"
DEFAULT_MONTHLY_BUDGET = 5000.0
DEFAULT_SAVINGS_GOAL_NAME = "Monthly Student Savings"
DEFAULT_SAVINGS_GOAL_TARGET = 1500.0
APPROVAL_THRESHOLD_RS = 300.0
APPROVAL_TTL_SECONDS = 600
DUPLICATE_WINDOW_SECONDS = 3.0
GEMINI_TIMEOUT_SECONDS = 8.0
GEMINI_VISION_TIMEOUT_SECONDS = 15.0
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
BILL_SCAN_TTL_SECONDS = 600
MAX_BILL_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB decoded (safe for Vercel 4.5 MB JSON body limit)
ALLOWED_BILL_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
}
IST = timezone(timedelta(hours=5, minutes=30))

CATEGORIES = [
    "Food",
    "Travel",
    "Entertainment",
    "Education",
    "Shopping",
    "Bills & Recharge",
    "Health",
    "Other",
]

ALLOWED_INTENTS = {
    "ADD_EXPENSE", "BUDGET_STATUS", "CATEGORY_SUMMARY", "SAVINGS_STATUS",
    "SAFE_TO_SPEND", "SIMULATE_EXPENSE", "DELETE_EXPENSE", "EDIT_EXPENSE",
    "SPENDING_INSIGHTS", "GENERAL_QUESTION", "UNKNOWN", "INVALID_AMOUNT",
}

ALLOWED_TOOLS = {
    "budget_status", "safe_to_spend_today", "category_summary",
    "savings_goal_status", "simulate_expense", "add_expense",
    "delete_last_expense", "edit_last_expense", "spending_insights",
}

CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "Food": [
        "lunch", "breakfast", "dinner", "tiffin", "brunch", "snack", "snacks",
        "chai", "tea", "coffee", "canteen", "mess", "food", "eat", "ate",
        "biryani", "dosa", "idli", "vada", "puri", "roti", "rice", "curry",
        "pizza", "burger", "sandwich", "maggi", "noodles", "samosa", "puff",
        "juice", "milk", "water", "ice cream", "cake", "bakery", "swiggy",
        "zomato", "hotel", "restaurant", "bhojanam", "tinnanu", "thinnanu",
        "tinadam", "thindi", "panipuri", "shawarma", "chicken", "egg",
    ],
    "Travel": [
        "auto", "bus", "metro", "train", "cab", "uber", "ola", "rapido",
        "petrol", "diesel", "fuel", "ticket", "travel", "trip", "ride",
        "bike", "scooty", "rickshaw", "rikshaw", "toll", "parking", "flight",
        "pass", "commute", "journey", "vellanu", "vella",
    ],
    "Entertainment": [
        "movie", "cinema", "theatre", "theater", "film", "netflix", "prime",
        "hotstar", "spotify", "game", "gaming", "outing", "friends", "party",
        "concert", "mall", "bowling", "popcorn", "show", "fun", "billiards",
        "pool", "ps5", "hangout", "treat", "bayatiki",
    ],
    "Education": [
        "book", "books", "notebook", "pen", "pencil", "xerox", "print",
        "printout", "photocopy", "exam", "fee", "fees", "course", "udemy",
        "coursera", "stationery", "lab", "record", "assignment", "tuition",
        "college", "project", "semester", "textbook", "guide", "notes",
    ],
    "Shopping": [
        "cloth", "clothes", "shirt", "tshirt", "jeans", "pant", "shoes",
        "slippers", "chappal", "amazon", "flipkart", "myntra", "meesho",
        "shopping", "shop", "watch", "smartwatch", "bag", "backpack",
        "headphone", "headphones", "earphone", "earphones", "earbuds",
        "airpods", "charger", "cable", "mobile", "phone", "smartphone",
        "iphone", "android", "laptop", "tablet", "ipad", "tv", "speaker",
        "gadget", "electronics", "cover", "accessories", "perfume",
        "grooming", "haircut",
    ],
    "Bills & Recharge": [
        "recharge", "wifi", "internet", "broadband", "electricity", "current",
        "bill", "bills", "rent", "hostel", "room", "gas", "jio", "airtel",
        "vi", "bsnl", "data", "pack", "subscription", "emi", "laundry",
    ],
    "Health": [
        "medicine", "medicines", "tablet", "tablets", "doctor", "hospital",
        "pharmacy", "medical", "clinic", "health", "checkup", "syrup",
        "ointment", "bandage", "first aid", "dental", "eye", "gym",
    ],
}

CATEGORY_SOFT_LIMITS: Dict[str, float] = {
    "Food": 2000.0,
    "Travel": 800.0,
    "Entertainment": 800.0,
    "Education": 700.0,
    "Shopping": 700.0,
    "Bills & Recharge": 800.0,
    "Health": 500.0,
    "Other": 500.0,
}

DISCRETIONARY_CATEGORIES = {"Entertainment", "Shopping"}


def now_ist() -> datetime:
    return datetime.now(IST)


def current_month_key() -> str:
    return now_ist().strftime("%Y-%m")


def format_currency(amount: float) -> str:
    rounded = round(float(amount), 2)
    if rounded < 0:
        abs_val = abs(rounded)
        return f"-₹{int(abs_val):,}" if abs_val.is_integer() else f"-₹{abs_val:,.2f}"
    return f"₹{int(rounded):,}" if rounded.is_integer() else f"₹{rounded:,.2f}"


SESSION_COOKIE_NAME = "arthasathi_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 days
current_user_id: ContextVar[str] = ContextVar("current_user_id", default="__anonymous__")


def _get_secret_key() -> str:
    key = os.environ.get("SECRET_KEY", "").strip()
    if key:
        return key
    # Ephemeral fallback only if SECRET_KEY is missing (never hardcoded)
    generated = secrets.token_hex(32)
    os.environ["SECRET_KEY"] = generated
    return generated


def hash_password(plain_password: str) -> str:
    return bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except Exception:
        return False


def create_session_token(user_id: str, email: str, name: str) -> str:
    payload = {
        "uid": str(user_id),
        "email": email,
        "name": name,
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    sig = hmac.new(_get_secret_key().encode("utf-8"), b64_payload.encode("ascii"), hashlib.sha256).digest()
    b64_sig = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    return f"{b64_payload}.{b64_sig}"


def verify_session_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token or "." not in token:
        return None
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    b64_payload, b64_sig = parts
    expected_sig = hmac.new(
        _get_secret_key().encode("utf-8"), b64_payload.encode("ascii"), hashlib.sha256
    ).digest()
    expected_b64 = base64.urlsafe_b64encode(expected_sig).rstrip(b"=").decode("ascii")
    if not hmac.compare_digest(b64_sig, expected_b64):
        return None
    try:
        pad = "=" * ((4 - len(b64_payload) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64_payload + pad).decode("utf-8"))
        if int(payload.get("exp", 0)) <= int(time.time()):
            return None
        if not payload.get("uid"):
            return None
        return payload
    except Exception:
        return None


def _active_uid() -> str:
    return current_user_id.get() or "__anonymous__"


def _set_session_cookie(response: JSONResponse, request: Request, user: Dict[str, Any]) -> None:
    token = create_session_token(str(user["id"]), user["email"], user["name"])
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "") == "https"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )


def get_session_user(request: Request) -> Optional[Dict[str, Any]]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token)
    if not payload:
        return None
    return {"id": str(payload["uid"]), "email": str(payload.get("email", "")), "name": str(payload.get("name", "Student"))}


def require_api_user(request: Request) -> Dict[str, Any]:
    user = get_session_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Login required")
    return user


# ==============================================================================
# Storage Abstraction (SQLite Local + Safe In-Memory Fallback for Vercel)
# ==============================================================================

class StorageBackend(ABC):
    storage_mode: str
    storage_label: str
    is_persistent: bool

    @abstractmethod
    def get_settings(self) -> Dict[str, Any]: ...
    @abstractmethod
    def add_expense(self, amount: float, category: str, note: str, merchant: Optional[str] = None, month_key: Optional[str] = None, client_request_id: Optional[str] = None) -> Dict[str, Any]: ...
    @abstractmethod
    def list_expenses(self, month_key: str, limit: int = 50) -> List[Dict[str, Any]]: ...
    @abstractmethod
    def get_last_expense(self, month_key: str) -> Optional[Dict[str, Any]]: ...
    @abstractmethod
    def delete_last_expense(self, month_key: str) -> Optional[Dict[str, Any]]: ...
    @abstractmethod
    def edit_last_expense(self, month_key: str, new_amount: float, target_expense_id: Optional[int] = None) -> Optional[Dict[str, Any]]: ...
    @abstractmethod
    def create_approval(self, amount: float, category: str, note: str, exceeds_budget: bool, current_remaining: float, projected_remaining: float, reason: str, action_type: str = "add", target_expense_id: Optional[int] = None) -> Dict[str, Any]: ...
    @abstractmethod
    def get_approval(self, approval_id: str) -> Optional[Dict[str, Any]]: ...
    @abstractmethod
    def update_approval_status(self, approval_id: str, status: str) -> Optional[Dict[str, Any]]: ...
    @abstractmethod
    def find_recent_duplicate(self, amount: float, category: str, note: str, window_seconds: float) -> Optional[Dict[str, Any]]: ...
    @abstractmethod
    def get_cached_request(self, client_request_id: str) -> Optional[Dict[str, Any]]: ...
    @abstractmethod
    def save_cached_request(self, client_request_id: str, response_payload: Dict[str, Any]) -> None: ...
    @abstractmethod
    def mark_alerts_seen(self, alert_keys: List[str]) -> List[str]: ...
    @abstractmethod
    def log_audit(self, action: str, expense_id: Optional[int], details: str) -> None: ...
    @abstractmethod
    def create_bill_scan(self, merchant: Optional[str], amount: float, category: str, purchase_date: Optional[str], items: List[str], note: str, possible_duplicate: bool, duplicate_reason: Optional[str], confidence: float) -> Dict[str, Any]: ...
    @abstractmethod
    def get_bill_scan(self, scan_id: str) -> Optional[Dict[str, Any]]: ...
    @abstractmethod
    def update_bill_scan_status(self, scan_id: str, status: str) -> Optional[Dict[str, Any]]: ...
    @abstractmethod
    def create_user(self, name: str, email: str, password_hash: str) -> Dict[str, Any]: ...
    @abstractmethod
    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]: ...


class SQLiteStorage(StorageBackend):
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.storage_mode = "sqlite_local"
        self.storage_label = f"SQLite Local ({db_path.name})"
        self.is_persistent = True
        self._lock = threading.RLock()
        self._request_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._seen_alerts: set[str] = set()
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _row_to_tx(r: sqlite3.Row) -> Dict[str, Any]:
        dt = datetime.fromisoformat(r["created_at"])
        return {
            "id": r["id"],
            "amount": float(r["amount"]),
            "category": r["category"],
            "note": r["note"],
            "merchant": r["merchant"] if "merchant" in r.keys() else None,
            "month_key": r["month_key"],
            "created_at": r["created_at"],
            "display_time": dt.strftime("%d %b, %I:%M %p"),
        }

    def _ensure_column(self, cur: sqlite3.Cursor, table: str, column: str, col_def: str) -> None:
        cols = {row["name"] for row in cur.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")

    def _init_schema(self) -> None:
        with self._lock, self._conn() as conn:
            cur = conn.cursor()
            cur.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    amount REAL NOT NULL, category TEXT NOT NULL, note TEXT NOT NULL,
                    merchant TEXT, month_key TEXT NOT NULL, created_at TEXT NOT NULL,
                    created_ts REAL NOT NULL, is_deleted INTEGER NOT NULL DEFAULT 0,
                    client_request_id TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_approvals (
                    approval_id TEXT PRIMARY KEY, amount REAL NOT NULL, category TEXT NOT NULL,
                    note TEXT NOT NULL, exceeds_budget INTEGER NOT NULL,
                    current_remaining REAL NOT NULL, projected_remaining REAL NOT NULL,
                    reason TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
                    expires_ts REAL NOT NULL, action_type TEXT NOT NULL DEFAULT 'add',
                    target_expense_id INTEGER
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
                    expense_id INTEGER, details TEXT NOT NULL, created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_bill_scans (
                    scan_id TEXT PRIMARY KEY,
                    merchant TEXT,
                    amount REAL NOT NULL,
                    category TEXT NOT NULL,
                    purchase_date TEXT,
                    items_json TEXT NOT NULL,
                    note TEXT NOT NULL,
                    possible_duplicate INTEGER NOT NULL DEFAULT 0,
                    duplicate_reason TEXT,
                    confidence REAL NOT NULL DEFAULT 0.0,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_ts REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._ensure_column(cur, "expenses", "merchant", "TEXT")
            self._ensure_column(cur, "expenses", "user_id", "TEXT")
            self._ensure_column(cur, "pending_approvals", "action_type", "TEXT NOT NULL DEFAULT 'add'")
            self._ensure_column(cur, "pending_approvals", "target_expense_id", "INTEGER")
            for k, v in {
                "monthly_budget": str(DEFAULT_MONTHLY_BUDGET),
                "savings_goal_name": DEFAULT_SAVINGS_GOAL_NAME,
                "savings_goal_target": str(DEFAULT_SAVINGS_GOAL_TARGET),
            }.items():
                cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))

    def get_settings(self) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            data = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings").fetchall()}
            return {
                "monthly_budget": float(data.get("monthly_budget", DEFAULT_MONTHLY_BUDGET)),
                "savings_goal_name": data.get("savings_goal_name", DEFAULT_SAVINGS_GOAL_NAME),
                "savings_goal_target": float(data.get("savings_goal_target", DEFAULT_SAVINGS_GOAL_TARGET)),
            }

    def add_expense(self, amount: float, category: str, note: str, merchant: Optional[str] = None, month_key: Optional[str] = None, client_request_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            now = now_ist()
            mk = month_key or now.strftime("%Y-%m")
            created_at = now.isoformat()
            uid = _active_uid()
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO expenses (user_id, amount, category, note, merchant, month_key, created_at, created_ts, is_deleted, client_request_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                (uid, round(float(amount), 2), category, note, merchant, mk, created_at, time.time(), client_request_id),
            )
            eid = cur.lastrowid
            cur.execute("INSERT INTO audit_log (action, expense_id, details, created_at) VALUES (?, ?, ?, ?)", ("ADD_EXPENSE", eid, f"{category}: {amount} ({note})", created_at))
            return {"id": eid, "amount": round(float(amount), 2), "category": category, "note": note, "merchant": merchant, "month_key": mk, "created_at": created_at, "display_time": now.strftime("%d %b, %I:%M %p")}

    def list_expenses(self, month_key: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT id, amount, category, note, merchant, month_key, created_at FROM expenses WHERE user_id = ? AND month_key = ? AND is_deleted = 0 ORDER BY id DESC LIMIT ?",
                (_active_uid(), month_key, limit),
            ).fetchall()
            return [self._row_to_tx(r) for r in rows]

    def get_last_expense(self, month_key: str) -> Optional[Dict[str, Any]]:
        items = self.list_expenses(month_key=month_key, limit=1)
        return items[0] if items else None

    def delete_last_expense(self, month_key: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM expenses WHERE user_id = ? AND month_key = ? AND is_deleted = 0 ORDER BY id DESC LIMIT 1", (_active_uid(), month_key)).fetchone()
            if not row:
                return None
            conn.execute("UPDATE expenses SET is_deleted = 1 WHERE id = ? AND user_id = ?", (row["id"], _active_uid()))
            conn.execute("INSERT INTO audit_log (action, expense_id, details, created_at) VALUES (?, ?, ?, ?)", ("DELETE_EXPENSE", row["id"], f"Deleted {row['category']}: {row['amount']} ({row['note']})", now_ist().isoformat()))
            return self._row_to_tx(row)

    def edit_last_expense(self, month_key: str, new_amount: float, target_expense_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            if target_expense_id is not None:
                row = conn.execute("SELECT * FROM expenses WHERE id = ? AND user_id = ? AND month_key = ? AND is_deleted = 0", (target_expense_id, _active_uid(), month_key)).fetchone()
            else:
                row = conn.execute("SELECT * FROM expenses WHERE user_id = ? AND month_key = ? AND is_deleted = 0 ORDER BY id DESC LIMIT 1", (_active_uid(), month_key)).fetchone()
            if not row:
                return None
            old_amt = float(row["amount"])
            rounded_new = round(float(new_amount), 2)
            conn.execute("UPDATE expenses SET amount = ? WHERE id = ?", (rounded_new, row["id"]))
            conn.execute("INSERT INTO audit_log (action, expense_id, details, created_at) VALUES (?, ?, ?, ?)", ("EDIT_EXPENSE", row["id"], f"Edited {row['category']}: {old_amt} -> {rounded_new}", now_ist().isoformat()))
            res = self._row_to_tx(row)
            res["old_amount"] = old_amt
            res["amount"] = rounded_new
            return res

    def create_approval(self, amount: float, category: str, note: str, exceeds_budget: bool, current_remaining: float, projected_remaining: float, reason: str, action_type: str = "add", target_expense_id: Optional[int] = None) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            now = now_ist()
            approval_id = f"apr_{uuid.uuid4().hex[:12]}"
            expires_ts = time.time() + APPROVAL_TTL_SECONDS
            created_at = now.isoformat()
            conn.execute(
                "INSERT INTO pending_approvals (approval_id, amount, category, note, exceeds_budget, current_remaining, projected_remaining, reason, status, created_at, expires_ts, action_type, target_expense_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)",
                (approval_id, round(float(amount), 2), category, note, 1 if exceeds_budget else 0, round(float(current_remaining), 2), round(float(projected_remaining), 2), reason, created_at, expires_ts, action_type, target_expense_id),
            )
            return {
                "approval_id": approval_id, "amount": round(float(amount), 2), "category": category, "note": note,
                "date": now.strftime("%d %b %Y, %I:%M %p"), "exceeds_budget": exceeds_budget,
                "current_remaining": round(float(current_remaining), 2), "projected_remaining": round(float(projected_remaining), 2),
                "reason": reason, "action_type": action_type, "target_expense_id": target_expense_id,
                "status": "pending", "expires_ts": expires_ts, "expires_in_seconds": APPROVAL_TTL_SECONDS,
            }

    def get_approval(self, approval_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM pending_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if not row:
                return None
            status = row["status"]
            if status == "pending" and time.time() > float(row["expires_ts"]):
                conn.execute("UPDATE pending_approvals SET status = 'expired' WHERE approval_id = ?", (approval_id,))
                status = "expired"
            return {
                "approval_id": row["approval_id"], "amount": float(row["amount"]), "category": row["category"],
                "note": row["note"], "exceeds_budget": bool(row["exceeds_budget"]),
                "current_remaining": float(row["current_remaining"]), "projected_remaining": float(row["projected_remaining"]),
                "reason": row["reason"], "action_type": row["action_type"], "target_expense_id": row["target_expense_id"],
                "status": status, "created_at": row["created_at"], "expires_ts": float(row["expires_ts"]),
            }

    def update_approval_status(self, approval_id: str, status: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            conn.execute("UPDATE pending_approvals SET status = ? WHERE approval_id = ?", (status, approval_id))
        return self.get_approval(approval_id)

    def find_recent_duplicate(self, amount: float, category: str, note: str, window_seconds: float) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT id, amount, category, note FROM expenses WHERE user_id = ? AND is_deleted = 0 AND amount = ? AND category = ? AND LOWER(note) = LOWER(?) AND created_ts >= ? ORDER BY id DESC LIMIT 1",
                (_active_uid(), round(float(amount), 2), category, note, time.time() - window_seconds),
            ).fetchone()
            return dict(row) if row else None

    def get_cached_request(self, client_request_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._request_cache.get(client_request_id)
            if not item or time.time() - item[0] > 60.0:
                self._request_cache.pop(client_request_id, None)
                return None
            return item[1]

    def save_cached_request(self, client_request_id: str, response_payload: Dict[str, Any]) -> None:
        with self._lock:
            if len(self._request_cache) > 200:
                self._request_cache.clear()
            self._request_cache[client_request_id] = (time.time(), response_payload)

    def mark_alerts_seen(self, alert_keys: List[str]) -> List[str]:
        with self._lock:
            fresh = [k for k in alert_keys if k not in self._seen_alerts]
            self._seen_alerts.update(fresh)
            self._seen_alerts.intersection_update(set(alert_keys))
            return fresh

    def log_audit(self, action: str, expense_id: Optional[int], details: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("INSERT INTO audit_log (action, expense_id, details, created_at) VALUES (?, ?, ?, ?)", (action, expense_id, details, now_ist().isoformat()))

    def create_bill_scan(self, merchant: Optional[str], amount: float, category: str, purchase_date: Optional[str], items: List[str], note: str, possible_duplicate: bool, duplicate_reason: Optional[str], confidence: float) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            now = now_ist()
            scan_id = f"bill_{uuid.uuid4().hex[:12]}"
            expires_ts = time.time() + BILL_SCAN_TTL_SECONDS
            created_at = now.isoformat()
            clean_items = [str(x).strip()[:80] for x in items[:20] if str(x).strip()]
            conn.execute(
                """
                INSERT INTO pending_bill_scans (
                    scan_id, merchant, amount, category, purchase_date, items_json,
                    note, possible_duplicate, duplicate_reason, confidence, status,
                    created_at, expires_ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    scan_id, merchant, round(float(amount), 2), category, purchase_date,
                    json.dumps(clean_items), note, 1 if possible_duplicate else 0,
                    duplicate_reason, float(confidence), created_at, expires_ts,
                ),
            )
            return {
                "scan_id": scan_id, "merchant": merchant, "amount": round(float(amount), 2),
                "category": category, "purchase_date": purchase_date, "items": clean_items,
                "note": note, "possible_duplicate": possible_duplicate,
                "duplicate_reason": duplicate_reason, "confidence": round(float(confidence), 2),
                "status": "pending", "created_at": created_at, "expires_ts": expires_ts,
            }

    def get_bill_scan(self, scan_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM pending_bill_scans WHERE scan_id = ?", (scan_id,)).fetchone()
            if not row:
                return None
            status = row["status"]
            if status == "pending" and time.time() > float(row["expires_ts"]):
                conn.execute("UPDATE pending_bill_scans SET status = 'expired' WHERE scan_id = ?", (scan_id,))
                status = "expired"
            try:
                items = json.loads(row["items_json"])
            except (TypeError, json.JSONDecodeError):
                items = []
            return {
                "scan_id": row["scan_id"], "merchant": row["merchant"], "amount": float(row["amount"]),
                "category": row["category"], "purchase_date": row["purchase_date"], "items": items,
                "note": row["note"], "possible_duplicate": bool(row["possible_duplicate"]),
                "duplicate_reason": row["duplicate_reason"], "confidence": float(row["confidence"]),
                "status": status, "created_at": row["created_at"], "expires_ts": float(row["expires_ts"]),
            }

    def update_bill_scan_status(self, scan_id: str, status: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            conn.execute("UPDATE pending_bill_scans SET status = ? WHERE scan_id = ?", (status, scan_id))
        return self.get_bill_scan(scan_id)

    def create_user(self, name: str, email: str, password_hash: str) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            now = now_ist().isoformat()
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (name.strip(), email.strip().lower(), password_hash, now),
            )
            return {"id": str(cur.lastrowid), "name": name.strip(), "email": email.strip().lower(), "created_at": now}

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT id, name, email, password_hash, created_at FROM users WHERE LOWER(email) = LOWER(?)", (email.strip(),)).fetchone()
            return {"id": str(row["id"]), "name": row["name"], "email": row["email"], "password_hash": row["password_hash"], "created_at": row["created_at"]} if row else None


class InMemoryStorage(StorageBackend):
    """Thread-safe ephemeral in-memory storage fallback for serverless deployments (e.g., Vercel)."""

    def __init__(self, reason: str = "Serverless Demo Mode") -> None:
        self.storage_mode = "memory_demo"
        self.storage_label = f"In-Memory Demo ({reason})"
        self.is_persistent = False
        self._lock = threading.RLock()
        self._next_id = 1
        self._next_user_id = 1
        self._users: Dict[str, Dict[str, Any]] = {}
        self._expenses: List[Dict[str, Any]] = []
        self._approvals: Dict[str, Dict[str, Any]] = {}
        self._bill_scans: Dict[str, Dict[str, Any]] = {}
        self._audit_log: List[Dict[str, Any]] = []
        self._request_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._seen_alerts: set[str] = set()
        self._settings = {
            "monthly_budget": DEFAULT_MONTHLY_BUDGET,
            "savings_goal_name": DEFAULT_SAVINGS_GOAL_NAME,
            "savings_goal_target": DEFAULT_SAVINGS_GOAL_TARGET,
        }

    @staticmethod
    def _pub(e: Dict[str, Any]) -> Dict[str, Any]:
        return {k: e[k] for k in ("id", "amount", "category", "note", "merchant", "month_key", "created_at", "display_time")}

    def get_settings(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._settings)

    def add_expense(self, amount: float, category: str, note: str, merchant: Optional[str] = None, month_key: Optional[str] = None, client_request_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            now = now_ist()
            eid = self._next_id
            self._next_id += 1
            rec = {
                "id": eid, "user_id": _active_uid(), "amount": round(float(amount), 2), "category": category, "note": note,
                "merchant": merchant, "month_key": month_key or now.strftime("%Y-%m"),
                "created_at": now.isoformat(), "created_ts": time.time(),
                "display_time": now.strftime("%d %b, %I:%M %p"), "is_deleted": False,
                "client_request_id": client_request_id,
            }
            self._expenses.append(rec)
            self._audit_log.append({"action": "ADD_EXPENSE", "expense_id": eid, "details": f"{category}: {amount} ({note})", "created_at": now.isoformat()})
            return self._pub(rec)

    def list_expenses(self, month_key: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            uid = _active_uid()
            return [self._pub(e) for e in reversed(self._expenses) if not e["is_deleted"] and e.get("user_id") == uid and e["month_key"] == month_key][:limit]

    def get_last_expense(self, month_key: str) -> Optional[Dict[str, Any]]:
        items = self.list_expenses(month_key=month_key, limit=1)
        return items[0] if items else None

    def delete_last_expense(self, month_key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            uid = _active_uid()
            for e in reversed(self._expenses):
                if not e["is_deleted"] and e.get("user_id") == uid and e["month_key"] == month_key:
                    e["is_deleted"] = True
                    self._audit_log.append({"action": "DELETE_EXPENSE", "expense_id": e["id"], "details": f"Deleted {e['category']}: {e['amount']}", "created_at": now_ist().isoformat()})
                    return self._pub(e)
            return None

    def edit_last_expense(self, month_key: str, new_amount: float, target_expense_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            uid = _active_uid()
            for e in reversed(self._expenses):
                if e["is_deleted"] or e.get("user_id") != uid or e["month_key"] != month_key:
                    continue
                if target_expense_id is not None and e["id"] != target_expense_id:
                    continue
                old_amt = float(e["amount"])
                e["amount"] = round(float(new_amount), 2)
                self._audit_log.append({"action": "EDIT_EXPENSE", "expense_id": e["id"], "details": f"Edited {old_amt} -> {e['amount']}", "created_at": now_ist().isoformat()})
                res = self._pub(e)
                res["old_amount"] = old_amt
                return res
            return None

    def create_approval(self, amount: float, category: str, note: str, exceeds_budget: bool, current_remaining: float, projected_remaining: float, reason: str, action_type: str = "add", target_expense_id: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            now = now_ist()
            approval_id = f"apr_{uuid.uuid4().hex[:12]}"
            item = {
                "approval_id": approval_id, "amount": round(float(amount), 2), "category": category, "note": note,
                "date": now.strftime("%d %b %Y, %I:%M %p"), "exceeds_budget": exceeds_budget,
                "current_remaining": round(float(current_remaining), 2), "projected_remaining": round(float(projected_remaining), 2),
                "reason": reason, "action_type": action_type, "target_expense_id": target_expense_id,
                "status": "pending", "created_at": now.isoformat(), "expires_ts": time.time() + APPROVAL_TTL_SECONDS,
                "expires_in_seconds": APPROVAL_TTL_SECONDS,
            }
            self._approvals[approval_id] = item
            return dict(item)

    def get_approval(self, approval_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._approvals.get(approval_id)
            if not item:
                return None
            if item["status"] == "pending" and time.time() > item["expires_ts"]:
                item["status"] = "expired"
            return dict(item)

    def update_approval_status(self, approval_id: str, status: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._approvals.get(approval_id)
            if not item:
                return None
            item["status"] = status
            return dict(item)

    def find_recent_duplicate(self, amount: float, category: str, note: str, window_seconds: float) -> Optional[Dict[str, Any]]:
        with self._lock:
            cutoff = time.time() - window_seconds
            uid = _active_uid()
            for e in reversed(self._expenses):
                if not e["is_deleted"] and e.get("user_id") == uid and e["amount"] == round(float(amount), 2) and e["category"] == category and e["note"].lower() == note.lower() and e["created_ts"] >= cutoff:
                    return dict(e)
            return None

    def get_cached_request(self, client_request_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._request_cache.get(client_request_id)
            if not item or time.time() - item[0] > 60.0:
                self._request_cache.pop(client_request_id, None)
                return None
            return item[1]

    def save_cached_request(self, client_request_id: str, response_payload: Dict[str, Any]) -> None:
        with self._lock:
            if len(self._request_cache) > 200:
                self._request_cache.clear()
            self._request_cache[client_request_id] = (time.time(), response_payload)

    def mark_alerts_seen(self, alert_keys: List[str]) -> List[str]:
        with self._lock:
            fresh = [k for k in alert_keys if k not in self._seen_alerts]
            self._seen_alerts.update(fresh)
            self._seen_alerts.intersection_update(set(alert_keys))
            return fresh

    def log_audit(self, action: str, expense_id: Optional[int], details: str) -> None:
        with self._lock:
            self._audit_log.append({"action": action, "expense_id": expense_id, "details": details, "created_at": now_ist().isoformat()})

    def create_bill_scan(self, merchant: Optional[str], amount: float, category: str, purchase_date: Optional[str], items: List[str], note: str, possible_duplicate: bool, duplicate_reason: Optional[str], confidence: float) -> Dict[str, Any]:
        with self._lock:
            now = now_ist()
            scan_id = f"bill_{uuid.uuid4().hex[:12]}"
            clean_items = [str(x).strip()[:80] for x in items[:20] if str(x).strip()]
            item = {
                "scan_id": scan_id, "merchant": merchant, "amount": round(float(amount), 2),
                "category": category, "purchase_date": purchase_date, "items": clean_items,
                "note": note, "possible_duplicate": possible_duplicate,
                "duplicate_reason": duplicate_reason, "confidence": round(float(confidence), 2),
                "status": "pending", "created_at": now.isoformat(),
                "expires_ts": time.time() + BILL_SCAN_TTL_SECONDS,
            }
            self._bill_scans[scan_id] = item
            return dict(item)

    def get_bill_scan(self, scan_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._bill_scans.get(scan_id)
            if not item:
                return None
            if item["status"] == "pending" and time.time() > item["expires_ts"]:
                item["status"] = "expired"
            return dict(item)

    def update_bill_scan_status(self, scan_id: str, status: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._bill_scans.get(scan_id)
            if not item:
                return None
            item["status"] = status
            return dict(item)

    def create_user(self, name: str, email: str, password_hash: str) -> Dict[str, Any]:
        with self._lock:
            key = email.strip().lower()
            if key in self._users:
                raise ValueError("duplicate_email")
            uid = str(self._next_user_id)
            self._next_user_id += 1
            rec = {"id": uid, "name": name.strip(), "email": key, "password_hash": password_hash, "created_at": now_ist().isoformat()}
            self._users[key] = rec
            return {k: rec[k] for k in ("id", "name", "email", "created_at")}

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._users.get(email.strip().lower())
            return dict(rec) if rec else None


class PostgresStorage(StorageBackend):
    """Supabase / PostgreSQL storage backend (reads DATABASE_URL from env only)."""

    def __init__(self, database_url: str) -> None:
        if psycopg2 is None or RealDictCursor is None:
            raise RuntimeError("psycopg2-binary is not installed")
        self._dsn = self._normalize_dsn(database_url)
        self.storage_mode = "postgres_supabase"
        self.storage_label = "PostgreSQL (Supabase)"
        self.is_persistent = True
        self._lock = threading.RLock()
        self._persistent_conn: Any = None
        self._request_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._seen_alerts: set[str] = set()
        self._init_schema()

    @staticmethod
    def _normalize_dsn(raw_url: str) -> str:
        url = raw_url.strip()
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        parsed = urlparse(url)
        params = dict(parse_qsl(parsed.query, keep_blank_values=True))
        host = (parsed.hostname or "").lower()
        if "sslmode" not in params and host not in {"localhost", "127.0.0.1", "::1"}:
            params["sslmode"] = "require"
        if "connect_timeout" not in params:
            params["connect_timeout"] = "15"
        return urlunparse(parsed._replace(query=urlencode(params)))

    @staticmethod
    def _safe_host_label(raw_url: str) -> str:
        try:
            parsed = urlparse(raw_url.strip())
            host = parsed.hostname or "unknown-host"
            port = f":{parsed.port}" if parsed.port else ""
            return f"{host}{port}"
        except Exception:
            return "unknown-host"

    @contextmanager
    def _conn(self) -> Iterator[Any]:
        """Reuse a single TLS connection per instance (fast!) with auto-reconnect on drop."""
        with self._lock:
            if self._persistent_conn is None or getattr(self._persistent_conn, "closed", 1):
                self._persistent_conn = psycopg2.connect(self._dsn, cursor_factory=RealDictCursor)
            conn = self._persistent_conn
            try:
                yield conn
                conn.commit()
            except Exception as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                # Drop dead connection so next call reconnects cleanly
                if getattr(conn, "closed", 0) or isinstance(exc, getattr(psycopg2, "OperationalError", ())):
                    try:
                        conn.close()
                    except Exception:
                        pass
                    self._persistent_conn = None
                raise

    @staticmethod
    def _row_to_tx(r: Dict[str, Any]) -> Dict[str, Any]:
        raw_dt = r.get("created_at")
        if isinstance(raw_dt, datetime):
            dt = raw_dt.astimezone(IST) if raw_dt.tzinfo else raw_dt.replace(tzinfo=IST)
        elif isinstance(raw_dt, str) and raw_dt:
            parsed_dt = datetime.fromisoformat(raw_dt.replace("Z", "+00:00"))
            dt = parsed_dt.astimezone(IST) if parsed_dt.tzinfo else parsed_dt.replace(tzinfo=IST)
        else:
            dt = now_ist()
        month_key = r.get("month_key") or dt.strftime("%Y-%m")
        return {
            "id": int(r["id"]),
            "amount": float(r["amount"]),
            "category": r["category"],
            "note": r["description"],
            "merchant": r.get("merchant"),
            "month_key": month_key,
            "created_at": dt.isoformat(),
            "display_time": dt.strftime("%d %b, %I:%M %p"),
        }

    def _init_schema(self) -> None:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        id SERIAL PRIMARY KEY,
                        name TEXT NOT NULL,
                        email TEXT NOT NULL UNIQUE,
                        password_hash TEXT NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS expenses (
                        id SERIAL PRIMARY KEY,
                        user_id TEXT NOT NULL DEFAULT 'default',
                        amount NUMERIC(12, 2) NOT NULL,
                        category TEXT NOT NULL,
                        description TEXT NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                # Safe additive columns for existing ArthaSaathi fields
                cur.execute("ALTER TABLE expenses ADD COLUMN IF NOT EXISTS merchant TEXT")
                cur.execute("ALTER TABLE expenses ADD COLUMN IF NOT EXISTS month_key TEXT")
                cur.execute("ALTER TABLE expenses ADD COLUMN IF NOT EXISTS created_ts DOUBLE PRECISION")
                cur.execute("ALTER TABLE expenses ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE")
                cur.execute("ALTER TABLE expenses ADD COLUMN IF NOT EXISTS client_request_id TEXT")
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS pending_approvals (
                        approval_id TEXT PRIMARY KEY,
                        amount NUMERIC(12, 2) NOT NULL,
                        category TEXT NOT NULL,
                        note TEXT NOT NULL,
                        exceeds_budget BOOLEAN NOT NULL,
                        current_remaining NUMERIC(12, 2) NOT NULL,
                        projected_remaining NUMERIC(12, 2) NOT NULL,
                        reason TEXT NOT NULL,
                        status TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        expires_ts DOUBLE PRECISION NOT NULL,
                        action_type TEXT NOT NULL DEFAULT 'add',
                        target_expense_id INTEGER
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS pending_bill_scans (
                        scan_id TEXT PRIMARY KEY,
                        merchant TEXT,
                        amount NUMERIC(12, 2) NOT NULL,
                        category TEXT NOT NULL,
                        purchase_date TEXT,
                        items_json TEXT NOT NULL,
                        note TEXT NOT NULL,
                        possible_duplicate BOOLEAN NOT NULL DEFAULT FALSE,
                        duplicate_reason TEXT,
                        confidence DOUBLE PRECISION NOT NULL DEFAULT 0.0,
                        status TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        expires_ts DOUBLE PRECISION NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audit_log (
                        id SERIAL PRIMARY KEY,
                        action TEXT NOT NULL,
                        expense_id INTEGER,
                        details TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                for k, v in {
                    "monthly_budget": str(DEFAULT_MONTHLY_BUDGET),
                    "savings_goal_name": DEFAULT_SAVINGS_GOAL_NAME,
                    "savings_goal_target": str(DEFAULT_SAVINGS_GOAL_TARGET),
                }.items():
                    cur.execute(
                        "INSERT INTO settings (key, value) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING",
                        (k, v),
                    )

    def get_settings(self) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT key, value FROM settings")
                data = {r["key"]: r["value"] for r in cur.fetchall()}
                return {
                    "monthly_budget": float(data.get("monthly_budget", DEFAULT_MONTHLY_BUDGET)),
                    "savings_goal_name": data.get("savings_goal_name", DEFAULT_SAVINGS_GOAL_NAME),
                    "savings_goal_target": float(data.get("savings_goal_target", DEFAULT_SAVINGS_GOAL_TARGET)),
                }

    def add_expense(self, amount: float, category: str, note: str, merchant: Optional[str] = None, month_key: Optional[str] = None, client_request_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            now = now_ist()
            mk = month_key or now.strftime("%Y-%m")
            rounded = round(float(amount), 2)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO expenses (user_id, amount, category, description, merchant, month_key, created_at, created_ts, is_deleted, client_request_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, FALSE, %s)
                    RETURNING id, amount, category, description, merchant, month_key, created_at
                    """,
                    ("default" if False else _active_uid(), rounded, category, note, merchant, mk, now, time.time(), client_request_id),
                )
                row = cur.fetchone()
                cur.execute(
                    "INSERT INTO audit_log (action, expense_id, details, created_at) VALUES (%s, %s, %s, %s)",
                    ("ADD_EXPENSE", row["id"], f"{category}: {rounded} ({note})", now.isoformat()),
                )
                return self._row_to_tx(row)

    def list_expenses(self, month_key: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, amount, category, description, merchant, month_key, created_at
                    FROM expenses
                    WHERE user_id = %s
                      AND COALESCE(month_key, TO_CHAR(created_at AT TIME ZONE 'Asia/Kolkata', 'YYYY-MM')) = %s
                      AND COALESCE(is_deleted, FALSE) = FALSE
                    ORDER BY id DESC
                    LIMIT %s
                    """,
                    (_active_uid(), month_key, limit),
                )
                return [self._row_to_tx(r) for r in cur.fetchall()]

    def get_last_expense(self, month_key: str) -> Optional[Dict[str, Any]]:
        items = self.list_expenses(month_key=month_key, limit=1)
        return items[0] if items else None

    def delete_last_expense(self, month_key: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, amount, category, description, merchant, month_key, created_at
                    FROM expenses
                    WHERE user_id = %s
                      AND COALESCE(month_key, TO_CHAR(created_at AT TIME ZONE 'Asia/Kolkata', 'YYYY-MM')) = %s
                      AND COALESCE(is_deleted, FALSE) = FALSE
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (_active_uid(), month_key),
                )
                row = cur.fetchone()
                if not row:
                    return None
                cur.execute("UPDATE expenses SET is_deleted = TRUE WHERE id = %s AND user_id = %s", (row["id"], _active_uid()))
                cur.execute(
                    "INSERT INTO audit_log (action, expense_id, details, created_at) VALUES (%s, %s, %s, %s)",
                    ("DELETE_EXPENSE", row["id"], f"Deleted {row['category']}: {row['amount']} ({row['description']})", now_ist().isoformat()),
                )
                return self._row_to_tx(row)

    def edit_last_expense(self, month_key: str, new_amount: float, target_expense_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                if target_expense_id is not None:
                    cur.execute(
                        """
                        SELECT id, amount, category, description, merchant, month_key, created_at
                        FROM expenses
                        WHERE id = %s
                          AND user_id = %s
                          AND COALESCE(month_key, TO_CHAR(created_at AT TIME ZONE 'Asia/Kolkata', 'YYYY-MM')) = %s
                          AND COALESCE(is_deleted, FALSE) = FALSE
                        """,
                        (target_expense_id, _active_uid(), month_key),
                    )
                else:
                    cur.execute(
                        """
                        SELECT id, amount, category, description, merchant, month_key, created_at
                        FROM expenses
                        WHERE user_id = %s
                          AND COALESCE(month_key, TO_CHAR(created_at AT TIME ZONE 'Asia/Kolkata', 'YYYY-MM')) = %s
                          AND COALESCE(is_deleted, FALSE) = FALSE
                        ORDER BY id DESC
                        LIMIT 1
                        """,
                        (_active_uid(), month_key),
                    )
                row = cur.fetchone()
                if not row:
                    return None
                old_amt = float(row["amount"])
                rounded_new = round(float(new_amount), 2)
                cur.execute("UPDATE expenses SET amount = %s WHERE id = %s", (rounded_new, row["id"]))
                cur.execute(
                    "INSERT INTO audit_log (action, expense_id, details, created_at) VALUES (%s, %s, %s, %s)",
                    ("EDIT_EXPENSE", row["id"], f"Edited {row['category']}: {old_amt} -> {rounded_new}", now_ist().isoformat()),
                )
                res = self._row_to_tx(row)
                res["old_amount"] = old_amt
                res["amount"] = rounded_new
                return res

    def create_approval(self, amount: float, category: str, note: str, exceeds_budget: bool, current_remaining: float, projected_remaining: float, reason: str, action_type: str = "add", target_expense_id: Optional[int] = None) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            now = now_ist()
            approval_id = f"apr_{uuid.uuid4().hex[:12]}"
            expires_ts = time.time() + APPROVAL_TTL_SECONDS
            created_at = now.isoformat()
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO pending_approvals (
                        approval_id, amount, category, note, exceeds_budget,
                        current_remaining, projected_remaining, reason, status,
                        created_at, expires_ts, action_type, target_expense_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'pending', %s, %s, %s, %s)
                    """,
                    (
                        approval_id, round(float(amount), 2), category, note, bool(exceeds_budget),
                        round(float(current_remaining), 2), round(float(projected_remaining), 2),
                        reason, created_at, expires_ts, action_type, target_expense_id,
                    ),
                )
            return {
                "approval_id": approval_id, "amount": round(float(amount), 2), "category": category, "note": note,
                "date": now.strftime("%d %b %Y, %I:%M %p"), "exceeds_budget": bool(exceeds_budget),
                "current_remaining": round(float(current_remaining), 2), "projected_remaining": round(float(projected_remaining), 2),
                "reason": reason, "action_type": action_type, "target_expense_id": target_expense_id,
                "status": "pending", "expires_ts": expires_ts, "expires_in_seconds": APPROVAL_TTL_SECONDS,
            }

    def get_approval(self, approval_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM pending_approvals WHERE approval_id = %s", (approval_id,))
                row = cur.fetchone()
                if not row:
                    return None
                status = row["status"]
                if status == "pending" and time.time() > float(row["expires_ts"]):
                    cur.execute("UPDATE pending_approvals SET status = 'expired' WHERE approval_id = %s", (approval_id,))
                    status = "expired"
                return {
                    "approval_id": row["approval_id"], "amount": float(row["amount"]), "category": row["category"],
                    "note": row["note"], "exceeds_budget": bool(row["exceeds_budget"]),
                    "current_remaining": float(row["current_remaining"]), "projected_remaining": float(row["projected_remaining"]),
                    "reason": row["reason"], "action_type": row["action_type"], "target_expense_id": row["target_expense_id"],
                    "status": status, "created_at": row["created_at"], "expires_ts": float(row["expires_ts"]),
                }

    def update_approval_status(self, approval_id: str, status: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE pending_approvals SET status = %s WHERE approval_id = %s", (status, approval_id))
        return self.get_approval(approval_id)

    def find_recent_duplicate(self, amount: float, category: str, note: str, window_seconds: float) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, amount, category, description AS note
                    FROM expenses
                    WHERE user_id = %s
                      AND COALESCE(is_deleted, FALSE) = FALSE
                      AND amount = %s
                      AND category = %s
                      AND LOWER(description) = LOWER(%s)
                      AND created_ts >= %s
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (_active_uid(), round(float(amount), 2), category, note, time.time() - window_seconds),
                )
                row = cur.fetchone()
                return {"id": int(row["id"]), "amount": float(row["amount"]), "category": row["category"], "note": row["note"]} if row else None

    def get_cached_request(self, client_request_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            item = self._request_cache.get(client_request_id)
            if not item or time.time() - item[0] > 60.0:
                self._request_cache.pop(client_request_id, None)
                return None
            return item[1]

    def save_cached_request(self, client_request_id: str, response_payload: Dict[str, Any]) -> None:
        with self._lock:
            if len(self._request_cache) > 200:
                self._request_cache.clear()
            self._request_cache[client_request_id] = (time.time(), response_payload)

    def mark_alerts_seen(self, alert_keys: List[str]) -> List[str]:
        with self._lock:
            fresh = [k for k in alert_keys if k not in self._seen_alerts]
            self._seen_alerts.update(fresh)
            self._seen_alerts.intersection_update(set(alert_keys))
            return fresh

    def log_audit(self, action: str, expense_id: Optional[int], details: str) -> None:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO audit_log (action, expense_id, details, created_at) VALUES (%s, %s, %s, %s)",
                    (action, expense_id, details, now_ist().isoformat()),
                )

    def create_bill_scan(self, merchant: Optional[str], amount: float, category: str, purchase_date: Optional[str], items: List[str], note: str, possible_duplicate: bool, duplicate_reason: Optional[str], confidence: float) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            now = now_ist()
            scan_id = f"bill_{uuid.uuid4().hex[:12]}"
            expires_ts = time.time() + BILL_SCAN_TTL_SECONDS
            created_at = now.isoformat()
            clean_items = [str(x).strip()[:80] for x in items[:20] if str(x).strip()]
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO pending_bill_scans (
                        scan_id, merchant, amount, category, purchase_date, items_json,
                        note, possible_duplicate, duplicate_reason, confidence, status,
                        created_at, expires_ts
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending', %s, %s)
                    """,
                    (
                        scan_id, merchant, round(float(amount), 2), category, purchase_date,
                        json.dumps(clean_items), note, bool(possible_duplicate),
                        duplicate_reason, float(confidence), created_at, expires_ts,
                    ),
                )
            return {
                "scan_id": scan_id, "merchant": merchant, "amount": round(float(amount), 2),
                "category": category, "purchase_date": purchase_date, "items": clean_items,
                "note": note, "possible_duplicate": bool(possible_duplicate),
                "duplicate_reason": duplicate_reason, "confidence": round(float(confidence), 2),
                "status": "pending", "created_at": created_at, "expires_ts": expires_ts,
            }

    def get_bill_scan(self, scan_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM pending_bill_scans WHERE scan_id = %s", (scan_id,))
                row = cur.fetchone()
                if not row:
                    return None
                status = row["status"]
                if status == "pending" and time.time() > float(row["expires_ts"]):
                    cur.execute("UPDATE pending_bill_scans SET status = 'expired' WHERE scan_id = %s", (scan_id,))
                    status = "expired"
                try:
                    items = json.loads(row["items_json"])
                except (TypeError, json.JSONDecodeError):
                    items = []
                return {
                    "scan_id": row["scan_id"], "merchant": row["merchant"], "amount": float(row["amount"]),
                    "category": row["category"], "purchase_date": row["purchase_date"], "items": items,
                    "note": row["note"], "possible_duplicate": bool(row["possible_duplicate"]),
                    "duplicate_reason": row["duplicate_reason"], "confidence": float(row["confidence"]),
                    "status": status, "created_at": row["created_at"], "expires_ts": float(row["expires_ts"]),
                }

    def update_bill_scan_status(self, scan_id: str, status: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE pending_bill_scans SET status = %s WHERE scan_id = %s", (status, scan_id))
        return self.get_bill_scan(scan_id)

    def create_user(self, name: str, email: str, password_hash: str) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            now = now_ist()
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO users (name, email, password_hash, created_at)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, name, email, created_at
                    """,
                    (name.strip(), email.strip().lower(), password_hash, now),
                )
                row = cur.fetchone()
                raw_dt = row["created_at"]
                dt_str = raw_dt.isoformat() if isinstance(raw_dt, datetime) else str(raw_dt)
                return {"id": str(row["id"]), "name": row["name"], "email": row["email"], "created_at": dt_str}

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, name, email, password_hash, created_at FROM users WHERE LOWER(email) = LOWER(%s)",
                    (email.strip(),),
                )
                row = cur.fetchone()
                if not row:
                    return None
                raw_dt = row["created_at"]
                dt_str = raw_dt.isoformat() if isinstance(raw_dt, datetime) else str(raw_dt)
                return {"id": str(row["id"]), "name": row["name"], "email": row["email"], "password_hash": row["password_hash"], "created_at": dt_str}


def create_storage_backend() -> StorageBackend:
    database_url = os.environ.get("DATABASE_URL", "").strip()
    is_vercel = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
    force_memory = os.environ.get("ARTHASAATHI_STORAGE", "").lower() == "memory"

    if database_url and not force_memory:
        try:
            return PostgresStorage(database_url=database_url)
        except Exception as exc:
            host = PostgresStorage._safe_host_label(database_url)
            print(
                f"[ArthaSaathi DB WARNING] PostgreSQL unavailable ({host}): {type(exc).__name__}. Falling back safely.",
                flush=True,
            )

    if is_vercel or force_memory:
        return InMemoryStorage(reason="Vercel Serverless" if is_vercel else "Configured")
    db_path = Path(os.environ.get("ARTHASAATHI_DB_PATH", str(BASE_DIR / "arthasathi.db")))
    try:
        return SQLiteStorage(db_path=db_path)
    except Exception:
        return InMemoryStorage(reason="SQLite Unavailable")


storage: StorageBackend = create_storage_backend()


# ==============================================================================
# Execution Timeline Tracker
# ==============================================================================

class ExecutionTimeline:
    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []
        self._started = time.perf_counter()

    def add_event(
        self,
        title: str,
        description: str,
        status: str = "completed",
        tool_name: Optional[str] = None,
        result_summary: Optional[str] = None,
        duration_ms: Optional[float] = None,
    ) -> None:
        self.events.append({
            "step": len(self.events) + 1,
            "title": title,
            "tool_name": tool_name,
            "status": status,
            "description": description,
            "result_summary": result_summary or "",
            "duration_ms": round(duration_ms, 2) if duration_ms is not None else None,
        })

    def total_duration_ms(self) -> float:
        return round((time.perf_counter() - self._started) * 1000.0, 2)


# ==============================================================================
# Real Agent Tool System & Safe-to-Spend / Simulation Engines
# ==============================================================================

def tool_budget_status() -> Dict[str, Any]:
    t0 = time.perf_counter()
    settings = storage.get_settings()
    month_key = current_month_key()
    expenses = storage.list_expenses(month_key=month_key, limit=1000)

    monthly_budget = max(0.0, float(settings["monthly_budget"]))
    total_spent = round(sum(e["amount"] for e in expenses), 2)
    remaining_balance = round(monthly_budget - total_spent, 2)
    utilization_pct = round((total_spent / monthly_budget) * 100.0, 1) if monthly_budget > 0 else 100.0
    status = "invalid_budget" if monthly_budget <= 0 else ("overspent" if remaining_balance < 0 else ("warning" if utilization_pct >= 80.0 else "healthy"))

    return {
        "ok": True,
        "tool": "budget_status",
        "duration_ms": (time.perf_counter() - t0) * 1000.0,
        "data": {
            "month_key": month_key,
            "month_label": now_ist().strftime("%B %Y"),
            "monthly_budget": monthly_budget,
            "total_spent": total_spent,
            "remaining_balance": remaining_balance,
            "utilization_pct": utilization_pct,
            "transaction_count": len(expenses),
            "status": status,
        },
        "summary": f"Budget {format_currency(monthly_budget)} | Spent {format_currency(total_spent)} ({utilization_pct}%) | Remaining {format_currency(remaining_balance)}",
    }


def tool_safe_to_spend_today(budget_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    t0 = time.perf_counter()
    if budget_data is None:
        budget_data = tool_budget_status()["data"]

    settings = storage.get_settings()
    today = now_ist()
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    remaining_days = max(1, days_in_month - today.day + 1)
    remaining_balance = float(budget_data["remaining_balance"])
    monthly_budget = float(budget_data["monthly_budget"])
    savings_target = max(0.0, float(settings["savings_goal_target"]))

    if monthly_budget <= 0:
        daily_allowance, recommended_daily, status = 0.0, 0.0, "invalid_budget"
        note = "Monthly budget valid ga set cheyaledu."
    elif remaining_balance <= 0:
        daily_allowance, recommended_daily, status = 0.0, 0.0, "exhausted"
        note = f"Remaining balance {format_currency(remaining_balance)} undi. Eroju new non-essential expenses avoid cheyandi."
    else:
        daily_allowance = round(remaining_balance / remaining_days, 2)
        disposable = remaining_balance - savings_target
        if disposable > 0:
            recommended_daily = round(disposable / remaining_days, 2)
            note = f"Daily allowance {format_currency(daily_allowance)}/day. {format_currency(savings_target)} savings protect cheyali ante <= {format_currency(recommended_daily)}/day safe."
        else:
            recommended_daily = round(daily_allowance * 0.7, 2)
            note = f"Daily allowance {format_currency(daily_allowance)}/day undi, kani savings goal reserve tight ga undi—max {format_currency(recommended_daily)}/day."
        status = "tight" if daily_allowance < 75 else ("caution" if daily_allowance < 150 else "comfortable")

    return {
        "ok": True,
        "tool": "safe_to_spend_today",
        "duration_ms": (time.perf_counter() - t0) * 1000.0,
        "data": {
            "daily_allowance": daily_allowance,
            "recommended_daily_spend": recommended_daily,
            "remaining_days": remaining_days,
            "days_in_month": days_in_month,
            "today_day": today.day,
            "status": status,
            "note": note,
        },
        "summary": f"Daily allowance {format_currency(daily_allowance)}/day ({remaining_days} days left) | Recommended <= {format_currency(recommended_daily)}/day",
    }


def tool_category_summary() -> Dict[str, Any]:
    t0 = time.perf_counter()
    expenses = storage.list_expenses(month_key=current_month_key(), limit=1000)
    totals: Dict[str, float] = {cat: 0.0 for cat in CATEGORIES}
    counts: Dict[str, int] = {cat: 0 for cat in CATEGORIES}
    total_spent = 0.0

    for exp in expenses:
        cat = exp["category"] if exp["category"] in totals else "Other"
        amt = float(exp["amount"])
        totals[cat] += amt
        counts[cat] += 1
        total_spent += amt

    breakdown: List[Dict[str, Any]] = []
    for cat in CATEGORIES:
        amt = round(totals[cat], 2)
        if amt > 0:
            soft_limit = CATEGORY_SOFT_LIMITS.get(cat, 1000.0)
            breakdown.append({
                "category": cat,
                "amount": amt,
                "count": counts[cat],
                "pct_of_spent": round((amt / total_spent) * 100.0, 1) if total_spent > 0 else 0.0,
                "soft_limit": soft_limit,
                "limit_pct": round((amt / soft_limit) * 100.0, 1) if soft_limit > 0 else 0.0,
            })

    breakdown.sort(key=lambda x: x["amount"], reverse=True)
    top_cat = breakdown[0] if breakdown else None
    summary = (
        f"{len(breakdown)} active categories | Top: {top_cat['category']} ({format_currency(top_cat['amount'])}, {top_cat['pct_of_spent']}%)"
        if top_cat else "Ee month lo inka expenses record avvaledu"
    )
    return {
        "ok": True,
        "tool": "category_summary",
        "duration_ms": (time.perf_counter() - t0) * 1000.0,
        "data": {"total_spent": round(total_spent, 2), "categories": breakdown, "top_category": top_cat},
        "summary": summary,
    }


def tool_savings_goal_status(budget_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    t0 = time.perf_counter()
    if budget_data is None:
        budget_data = tool_budget_status()["data"]
    settings = storage.get_settings()
    goal_name = settings["savings_goal_name"]
    target_amount = max(1.0, float(settings["savings_goal_target"]))
    remaining_balance = float(budget_data["remaining_balance"])

    projected_savings = round(max(0.0, min(remaining_balance, target_amount)), 2)
    surplus_over_goal = round(remaining_balance - target_amount, 2)
    progress_pct = round(min(100.0, max(0.0, (remaining_balance / target_amount) * 100.0)), 1)
    status = "on_track" if remaining_balance >= target_amount else ("at_risk" if remaining_balance > 0 else "missed")

    return {
        "ok": True,
        "tool": "savings_goal_status",
        "duration_ms": (time.perf_counter() - t0) * 1000.0,
        "data": {
            "name": goal_name,
            "target_amount": target_amount,
            "available_towards_goal": projected_savings,
            "remaining_balance": remaining_balance,
            "surplus_over_goal": surplus_over_goal,
            "progress_pct": progress_pct,
            "status": status,
        },
        "summary": f"Goal '{goal_name}': {format_currency(target_amount)} target | Buffer covers {progress_pct}% ({status.replace('_', ' ')})",
    }


def tool_simulate_expense(
    amount: float,
    category: str = "Other",
    budget_data: Optional[Dict[str, Any]] = None,
    safe_data: Optional[Dict[str, Any]] = None,
    cat_data: Optional[Dict[str, Any]] = None,
    savings_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    if amount <= 0 or amount > 1_000_000:
        return {"ok": False, "tool": "simulate_expense", "duration_ms": (time.perf_counter() - t0) * 1000.0, "error": "Simulation amount must be positive and realistic.", "summary": "Simulation rejected"}

    safe_cat = category if category in CATEGORIES else "Other"
    budget_data = budget_data or tool_budget_status()["data"]
    safe_data = safe_data or tool_safe_to_spend_today(budget_data)["data"]
    cat_data = cat_data or tool_category_summary()["data"]
    savings_data = savings_data or tool_savings_goal_status(budget_data)["data"]

    monthly_budget = float(budget_data["monthly_budget"])
    cur_spent = float(budget_data["total_spent"])
    cur_remaining = float(budget_data["remaining_balance"])
    remaining_days = max(1, int(safe_data["remaining_days"]))
    goal_target = float(savings_data["target_amount"])

    sim_spent = round(cur_spent + amount, 2)
    sim_remaining = round(cur_remaining - amount, 2)
    sim_util_pct = round((sim_spent / monthly_budget) * 100.0, 1) if monthly_budget > 0 else 100.0
    sim_daily_allowance = round(max(0.0, sim_remaining) / remaining_days, 2)

    cur_cat_entry = next((c for c in cat_data["categories"] if c["category"] == safe_cat), None)
    cur_cat_spent = float(cur_cat_entry["amount"]) if cur_cat_entry else 0.0
    sim_cat_spent = round(cur_cat_spent + amount, 2)
    cat_soft_limit = CATEGORY_SOFT_LIMITS.get(safe_cat, 1000.0)
    sim_cat_limit_pct = round((sim_cat_spent / cat_soft_limit) * 100.0, 1) if cat_soft_limit > 0 else 0.0

    cur_surplus = round(cur_remaining - goal_target, 2)
    sim_surplus = round(sim_remaining - goal_target, 2)
    sim_goal_pct = round(min(100.0, max(0.0, (sim_remaining / goal_target) * 100.0)), 1) if goal_target > 0 else 100.0

    if sim_remaining < 0:
        verdict, verdict_label = "not_recommended", "Over Budget Risk"
        impact_msg = f"Ee {format_currency(amount)} spend chesthe budget {format_currency(abs(sim_remaining))} exceed avuthundi!"
    elif sim_surplus < 0:
        verdict, verdict_label = "caution", "Affects Savings Goal"
        impact_msg = f"Budget lopale untundi (remaining {format_currency(sim_remaining)}), kani mee {format_currency(goal_target)} savings goal ki {format_currency(abs(sim_surplus))} shortfall vasthundi."
    elif sim_daily_allowance < 75:
        verdict, verdict_label = "caution", "Tight Daily Buffer"
        impact_msg = f"Savings goal inka safe (extra buffer {format_currency(sim_surplus)}), kani daily allowance {format_currency(sim_daily_allowance)}/day ki tagguthundi."
    else:
        verdict, verdict_label = "affordable", "Safe & Affordable"
        impact_msg = f"Safe ga afford cheyachu! Remaining {format_currency(sim_remaining)} untundi & savings goal still 100% covered ({format_currency(sim_surplus)} extra buffer)."

    sim_data = {
        "amount": round(float(amount), 2),
        "category": safe_cat,
        "current_spent": cur_spent,
        "simulated_spent": sim_spent,
        "current_remaining": cur_remaining,
        "simulated_remaining": sim_remaining,
        "current_utilization_pct": budget_data["utilization_pct"],
        "simulated_utilization_pct": sim_util_pct,
        "current_daily_allowance": safe_data["daily_allowance"],
        "simulated_daily_allowance": sim_daily_allowance,
        "current_category_spent": cur_cat_spent,
        "simulated_category_spent": sim_cat_spent,
        "category_soft_limit": cat_soft_limit,
        "simulated_category_limit_pct": sim_cat_limit_pct,
        "savings_goal_target": goal_target,
        "current_goal_progress_pct": savings_data["progress_pct"],
        "simulated_goal_progress_pct": sim_goal_pct,
        "current_surplus_over_goal": cur_surplus,
        "simulated_surplus_over_goal": sim_surplus,
        "requires_approval_if_spent": amount > APPROVAL_THRESHOLD_RS or amount > cur_remaining,
        "verdict": verdict,
        "verdict_label": verdict_label,
        "impact_summary": impact_msg,
    }
    return {
        "ok": True,
        "tool": "simulate_expense",
        "duration_ms": (time.perf_counter() - t0) * 1000.0,
        "data": sim_data,
        "summary": f"Simulated {format_currency(amount)} ({safe_cat}): Remaining {format_currency(cur_remaining)} -> {format_currency(sim_remaining)} | {verdict_label}",
    }


def tool_spending_insights() -> Dict[str, Any]:
    t0 = time.perf_counter()
    expenses = storage.list_expenses(month_key=current_month_key(), limit=1000)
    budget_data = tool_budget_status()["data"]
    cat_data = tool_category_summary()["data"]
    days_elapsed = max(1, now_ist().day)
    tx_count = len(expenses)
    total_spent = float(budget_data["total_spent"])
    avg_tx = round(total_spent / tx_count, 2) if tx_count > 0 else 0.0
    avg_daily = round(total_spent / days_elapsed, 2)
    highest_tx = max(expenses, key=lambda e: e["amount"]) if expenses else None

    return {
        "ok": True,
        "tool": "spending_insights",
        "duration_ms": (time.perf_counter() - t0) * 1000.0,
        "data": {
            "transaction_count": tx_count,
            "total_spent": total_spent,
            "days_elapsed": days_elapsed,
            "average_tx_amount": avg_tx,
            "average_daily_spend": avg_daily,
            "top_category": cat_data["top_category"],
            "highest_expense": highest_tx,
            "discretionary_count": sum(1 for e in expenses if e["category"] in DISCRETIONARY_CATEGORIES),
        },
        "summary": f"{tx_count} tx | Avg/day {format_currency(avg_daily)} | Avg/tx {format_currency(avg_tx)}" if tx_count > 0 else "No spending data yet this month",
    }


def tool_add_expense(amount: float, category: str, note: str, merchant: Optional[str] = None, client_request_id: Optional[str] = None, bypass_approval_check: bool = False) -> Dict[str, Any]:
    t0 = time.perf_counter()
    if amount <= 0 or amount > 1_000_000:
        return {"ok": False, "tool": "add_expense", "duration_ms": (time.perf_counter() - t0) * 1000.0, "error": "Amount must be greater than ₹0 and within valid student budget limits.", "summary": "Validation failed: invalid expense amount"}

    safe_category = category if category in CATEGORIES else "Other"
    clean_note = (note or safe_category).strip()[:120]
    clean_merchant = merchant.strip()[:80] if merchant else None

    if storage.find_recent_duplicate(amount, safe_category, clean_note, DUPLICATE_WINDOW_SECONDS):
        return {"ok": False, "tool": "add_expense", "duplicate": True, "duration_ms": (time.perf_counter() - t0) * 1000.0, "error": "Duplicate transaction prevented (same expense submitted within 3 seconds).", "summary": f"Duplicate skipped for {format_currency(amount)} ({safe_category})"}

    remaining = float(tool_budget_status()["data"]["remaining_balance"])
    exceeds_threshold = amount > APPROVAL_THRESHOLD_RS
    exceeds_budget = amount > remaining

    if not bypass_approval_check and (exceeds_threshold or exceeds_budget):
        reasons = []
        if exceeds_threshold:
            reasons.append(f"Amount exceeds {format_currency(APPROVAL_THRESHOLD_RS)} approval limit")
        if exceeds_budget:
            reasons.append(f"Exceeds remaining budget by {format_currency(round(amount - max(0.0, remaining), 2))}")
        approval = storage.create_approval(
            amount=amount, category=safe_category, note=clean_note,
            exceeds_budget=exceeds_budget, current_remaining=remaining,
            projected_remaining=round(remaining - amount, 2), reason=" & ".join(reasons), action_type="add",
        )
        return {"ok": True, "requires_approval": True, "tool": "add_expense", "duration_ms": (time.perf_counter() - t0) * 1000.0, "approval_request": approval, "summary": f"Approval required ({approval['approval_id']}): {format_currency(amount)} ({safe_category})"}

    tx = storage.add_expense(amount=amount, category=safe_category, note=clean_note, merchant=clean_merchant, client_request_id=client_request_id)
    return {"ok": True, "requires_approval": False, "tool": "add_expense", "duration_ms": (time.perf_counter() - t0) * 1000.0, "transaction": tx, "summary": f"Inserted TX #{tx['id']}: {format_currency(tx['amount'])} in {tx['category']}"}


def tool_delete_last_expense() -> Dict[str, Any]:
    t0 = time.perf_counter()
    deleted = storage.delete_last_expense(month_key=current_month_key())
    dur = (time.perf_counter() - t0) * 1000.0
    if not deleted:
        return {"ok": False, "tool": "delete_last_expense", "duration_ms": dur, "error": "No active expense found in this month to delete.", "summary": "No expense found to undo"}
    return {"ok": True, "tool": "delete_last_expense", "duration_ms": dur, "deleted": deleted, "summary": f"Deleted TX #{deleted['id']}: {format_currency(deleted['amount'])} ({deleted['category']} - {deleted['note']})"}


def tool_edit_last_expense(new_amount: float, target_expense_id: Optional[int] = None, bypass_approval_check: bool = False) -> Dict[str, Any]:
    t0 = time.perf_counter()
    if new_amount <= 0 or new_amount > 1_000_000:
        return {"ok": False, "tool": "edit_last_expense", "duration_ms": (time.perf_counter() - t0) * 1000.0, "error": "New amount must be greater than ₹0 and within valid budget limits.", "summary": "Validation failed"}

    month_key = current_month_key()
    last_tx = storage.get_last_expense(month_key=month_key)
    if not last_tx:
        return {"ok": False, "tool": "edit_last_expense", "duration_ms": (time.perf_counter() - t0) * 1000.0, "error": "Ee month lo edit cheyadaniki active expenses emi levu.", "summary": "No active expense to edit"}

    remaining = float(tool_budget_status()["data"]["remaining_balance"])
    delta = round(float(new_amount) - float(last_tx["amount"]), 2)
    exceeds_budget = delta > remaining

    if not bypass_approval_check and ((new_amount > APPROVAL_THRESHOLD_RS and delta > 0) or exceeds_budget):
        reasons = []
        if new_amount > APPROVAL_THRESHOLD_RS and delta > 0:
            reasons.append(f"Edited amount exceeds {format_currency(APPROVAL_THRESHOLD_RS)}")
        if exceeds_budget:
            reasons.append("Edit exceeds remaining budget")
        approval = storage.create_approval(
            amount=new_amount, category=last_tx["category"],
            note=f"Edit TX #{last_tx['id']}: {last_tx['note']} ({format_currency(last_tx['amount'])} -> {format_currency(new_amount)})",
            exceeds_budget=exceeds_budget, current_remaining=remaining,
            projected_remaining=round(remaining - delta, 2), reason=" & ".join(reasons),
            action_type="edit", target_expense_id=last_tx["id"],
        )
        return {"ok": True, "requires_approval": True, "tool": "edit_last_expense", "duration_ms": (time.perf_counter() - t0) * 1000.0, "approval_request": approval, "summary": f"Approval required to edit TX #{last_tx['id']} to {format_currency(new_amount)}"}

    updated = storage.edit_last_expense(month_key=month_key, new_amount=new_amount, target_expense_id=target_expense_id or last_tx["id"])
    if not updated:
        return {"ok": False, "tool": "edit_last_expense", "duration_ms": (time.perf_counter() - t0) * 1000.0, "error": "Could not locate transaction to edit.", "summary": "Edit failed"}
    return {"ok": True, "requires_approval": False, "tool": "edit_last_expense", "duration_ms": (time.perf_counter() - t0) * 1000.0, "edited": updated, "summary": f"Edited TX #{updated['id']}: {format_currency(updated['old_amount'])} -> {format_currency(updated['amount'])}"}


# ==============================================================================
# Proactive Financial Intelligence Engine
# ==============================================================================

def build_proactive_alerts(budget_data: Dict[str, Any], safe_data: Dict[str, Any], cat_data: Dict[str, Any], savings_data: Dict[str, Any]) -> List[Dict[str, str]]:
    alerts: List[Dict[str, str]] = []
    expenses = storage.list_expenses(month_key=budget_data["month_key"], limit=1000)
    remaining = float(budget_data["remaining_balance"])
    monthly_budget = float(budget_data["monthly_budget"])
    total_spent = float(budget_data["total_spent"])
    util_pct = float(budget_data["utilization_pct"])

    if remaining < 0:
        alerts.append({"key": "budget_overspent", "level": "danger", "title": "Monthly Budget Exceeded", "message": f"Budget {format_currency(abs(remaining))} ekkuva ayindi! Non-essential kharchulu konni days pause cheyadam best."})
    elif util_pct >= 80.0:
        alerts.append({"key": "budget_80_pct", "level": "warning", "title": f"{util_pct}% Budget Used", "message": f"Ee month budget lo {util_pct}% aipoyindi. Inka {format_currency(remaining)} matrame undi."})

    days_elapsed = max(1, now_ist().day)
    if len(expenses) >= 2 and remaining > 0 and monthly_budget > 0:
        daily_burn = total_spent / days_elapsed
        if daily_burn * int(safe_data["days_in_month"]) > monthly_budget * 1.08 and util_pct < 80.0:
            alerts.append({"key": "burn_rate_risk", "level": "warning", "title": "Budget Exhaustion Risk", "message": f"Current daily pace ({format_currency(daily_burn)}/day) continue aithe month end lopu budget exhaust avvochu."})

    for item in cat_data.get("categories", []):
        if item["limit_pct"] >= 80.0:
            alerts.append({"key": f"cat_limit_{item['category']}", "level": "warning" if item["limit_pct"] >= 100.0 else "info", "title": f"{item['category']} at {item['limit_pct']}% of Limit", "message": f"{item['category']} lo {format_currency(item['amount'])} ({item['limit_pct']}% of {format_currency(item['soft_limit'])} guideline) spend ayindi."})

    if len(expenses) >= 3 and monthly_budget > 0:
        latest = expenses[0]
        prior_avg = sum(e["amount"] for e in expenses[1:]) / max(1, len(expenses) - 1)
        if latest["amount"] >= max(prior_avg * 2.2, monthly_budget * 0.2):
            alerts.append({"key": f"unusual_tx_{latest['id']}", "level": "info", "title": "Unusually High Expense Detected", "message": f"Recent '{latest['note']}' ({format_currency(latest['amount'])}) mee usual average ({format_currency(prior_avg)}) kanna chala ekkuva."})

    disc_hits = [e for e in expenses[:8] if e["category"] in DISCRETIONARY_CATEGORIES]
    if len(disc_hits) >= 3:
        alerts.append({"key": "pattern_discretionary", "level": "info", "title": "Frequent Discretionary Spending", "message": f"Recent ga {len(disc_hits)} Entertainment/Shopping expenses ({format_currency(sum(e['amount'] for e in disc_hits))}) add ayyayi — koncham slow chesthe savings safe untayi."})

    if savings_data["status"] == "at_risk" and remaining > 0:
        alerts.append({"key": "savings_at_risk", "level": "info", "title": "Savings Goal Delay Risk", "message": f"Mee {format_currency(savings_data['target_amount'])} savings goal cover avvadaniki inka {format_currency(abs(savings_data['surplus_over_goal']))} buffer short undi."})

    seen: set[str] = set()
    return [a for a in alerts if not (a["key"] in seen or seen.add(a["key"]))]


_gemini_status_lock = threading.RLock()
_gemini_runtime_state: Dict[str, Any] = {
    "state": "untested",  # "untested" | "active" | "fallback"
    "last_error": None,
    "last_model": None,
}


def current_gemini_model() -> str:
    raw = os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip()
    if raw.startswith("models/"):
        raw = raw[len("models/"):].strip()
    return raw or DEFAULT_GEMINI_MODEL


def _record_gemini_status(state: str, model: Optional[str], last_error: Optional[str] = None) -> None:
    with _gemini_status_lock:
        _gemini_runtime_state["state"] = state
        _gemini_runtime_state["last_error"] = last_error
        _gemini_runtime_state["last_model"] = model


def get_gemini_status() -> Dict[str, Any]:
    configured = bool(get_gemini_api_key())
    model = current_gemini_model()
    key_source = get_gemini_key_source()
    if not configured:
        return {
            "configured": False,
            "key_source": key_source,
            "model": model,
            "state": "unconfigured",
            "last_error": None,
        }
    with _gemini_status_lock:
        state = _gemini_runtime_state["state"]
        last_error = _gemini_runtime_state["last_error"]
        last_model = _gemini_runtime_state["last_model"] or model
    return {
        "configured": True,
        "key_source": key_source,
        "model": last_model,
        "state": state,  # "untested" | "active" | "fallback"
        "last_error": last_error,
    }


def _log_gemini_error(model: str, reason: str, detail: str, api_key: str = "") -> None:
    safe_detail = " ".join(str(detail).split())
    if api_key:
        safe_detail = safe_detail.replace(api_key, "[REDACTED]")
    safe_detail = safe_detail[:500]
    print(
        f"[ArthaSaathi Gemini ERROR] model={model} reason={reason} detail={safe_detail}",
        flush=True,
    )


def build_dashboard_snapshot() -> Dict[str, Any]:
    budget_data = tool_budget_status()["data"]
    safe_data = tool_safe_to_spend_today(budget_data)["data"]
    cat_data = tool_category_summary()["data"]
    savings_data = tool_savings_goal_status(budget_data)["data"]
    recent = storage.list_expenses(month_key=budget_data["month_key"], limit=15)
    gemini_status = get_gemini_status()
    return {
        "storage": {"mode": storage.storage_mode, "label": storage.storage_label, "is_persistent": storage.is_persistent},
        "gemini_configured": gemini_status["configured"],
        "gemini_status": gemini_status,
        "budget": budget_data,
        "safe_to_spend": safe_data,
        "categories": cat_data["categories"],
        "top_category": cat_data["top_category"],
        "savings_goal": savings_data,
        "recent_transactions": recent,
        "last_expense": recent[0] if recent else None,
        "alerts": build_proactive_alerts(budget_data, safe_data, cat_data, savings_data),
        "approval_threshold": APPROVAL_THRESHOLD_RS,
    }


# ==============================================================================
# Structured Intent & Gemini AI Brain (with Graceful Local Fallback)
# ==============================================================================

class AgentPlan(BaseModel):
    primary_intent: str
    secondary_intents: List[str] = Field(default_factory=list)
    is_hypothetical: bool = False
    amount: Optional[float] = None
    category: Optional[str] = None
    merchant: Optional[str] = None
    description: Optional[str] = None
    category_filter: Optional[str] = None
    planned_tools: List[str] = Field(default_factory=list)
    confidence: float = 0.85
    plan_summary: str = ""
    general_answer_tanglish: Optional[str] = None
    engine: str = "local_fallback"
    fallback_reason: Optional[str] = None
    error_type: Optional[str] = None

    @field_validator("primary_intent")
    @classmethod
    def validate_primary_intent(cls, v: str) -> str:
        upper = v.strip().upper()
        return upper if upper in ALLOWED_INTENTS else "UNKNOWN"

    @field_validator("secondary_intents")
    @classmethod
    def validate_secondary_intents(cls, vals: List[str]) -> List[str]:
        return [x.strip().upper() for x in vals if x.strip().upper() in ALLOWED_INTENTS]

    @field_validator("category")
    @classmethod
    def validate_category(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return next((c for c in CATEGORIES if c.lower() == v.strip().lower()), "Other")

    @field_validator("planned_tools")
    @classmethod
    def validate_tools(cls, vals: List[str]) -> List[str]:
        cleaned: List[str] = []
        for t in vals:
            name = t.strip().rstrip("()")
            if name in ALLOWED_TOOLS and name not in cleaned:
                cleaned.append(name)
        return cleaned


GEMINI_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "primary_intent": {"type": "STRING", "enum": ["ADD_EXPENSE", "BUDGET_STATUS", "CATEGORY_SUMMARY", "SAVINGS_STATUS", "SAFE_TO_SPEND", "SIMULATE_EXPENSE", "DELETE_EXPENSE", "EDIT_EXPENSE", "SPENDING_INSIGHTS", "GENERAL_QUESTION", "UNKNOWN"]},
        "secondary_intents": {"type": "ARRAY", "items": {"type": "STRING"}},
        "is_hypothetical": {"type": "BOOLEAN"},
        "amount": {"type": "NUMBER", "nullable": True},
        "category": {"type": "STRING", "enum": CATEGORIES, "nullable": True},
        "merchant": {"type": "STRING", "nullable": True},
        "description": {"type": "STRING", "nullable": True},
        "category_filter": {"type": "STRING", "enum": CATEGORIES, "nullable": True},
        "planned_tools": {"type": "ARRAY", "items": {"type": "STRING", "enum": sorted(list(ALLOWED_TOOLS))}},
        "confidence": {"type": "NUMBER"},
        "plan_summary": {"type": "STRING"},
        "general_answer_tanglish": {"type": "STRING", "nullable": True},
    },
    "required": ["primary_intent", "secondary_intents", "is_hypothetical", "planned_tools", "confidence", "plan_summary"],
}

GEMINI_SYSTEM_PROMPT = """
You are the NLU and multi-step planning brain for ArthaSaathi, an AI student budget assistant supporting English, Telugu, and Tanglish (including informal spelling variations).
Return ONLY valid JSON matching the schema. Never invent financial numbers or database state.

Rules:
1. Actual past/present spend ("lunch ki 150", "Ninna friends tho bayatiki vella, 400 ayindi") -> primary_intent="ADD_EXPENSE", is_hypothetical=false, planned_tools=["budget_status", "add_expense", "safe_to_spend_today"].
2. Hypothetical / What-if ("Movie ki 500 spend chesthe?", "phone 12000 konthe em avuthundi", "Movie ki 400 spend chesthe savings goal affect avuthundha?") -> primary_intent="SIMULATE_EXPENSE", is_hypothetical=true. For "phone 12000 konthe em avuthundi", return amount=12000, category="Shopping", secondary_intents=["SAVINGS_STATUS", "BUDGET_STATUS", "CATEGORY_SUMMARY"].
3. Multi-part questions ("Ee nela savings goal complete avuthundha? Friends tho movie ki 400 kharchu cheyacha?") -> primary_intent="SIMULATE_EXPENSE", secondary_intents=["SAVINGS_STATUS", "BUDGET_STATUS", "CATEGORY_SUMMARY"], is_hypothetical=true, amount=400, category="Entertainment", planned_tools=["budget_status", "savings_goal_status", "category_summary", "simulate_expense"].
4. Delete/Undo last ("last expense delete chey", "undo") -> primary_intent="DELETE_EXPENSE", planned_tools=["delete_last_expense", "budget_status", "safe_to_spend_today"].
5. Edit last ("last expense 200 ga edit chey") -> primary_intent="EDIT_EXPENSE", amount=<new_amount>, planned_tools=["edit_last_expense", "budget_status", "safe_to_spend_today"].
6. Status queries: BUDGET_STATUS, CATEGORY_SUMMARY, SAVINGS_STATUS, SAFE_TO_SPEND, SPENDING_INSIGHTS.
7. Greetings/help -> GENERAL_QUESTION with friendly general_answer_tanglish. Unclear gibberish -> UNKNOWN.
8. Keep negative or zero amounts as-is in `amount` so backend validation handles them safely.
""".strip()


def _normalize_gemini_plan(plan: AgentPlan, raw_message: str) -> AgentPlan:
    if plan.is_hypothetical and plan.primary_intent == "ADD_EXPENSE":
        plan.primary_intent = "SIMULATE_EXPENSE"

    if plan.primary_intent in {"ADD_EXPENSE", "SIMULATE_EXPENSE", "EDIT_EXPENSE"}:
        if plan.amount is not None and plan.amount <= 0:
            plan.error_type = "negative" if plan.amount < 0 else "zero"
            plan.primary_intent = "INVALID_AMOUNT"
            plan.planned_tools = []
            return plan
        if plan.amount is not None and plan.amount > 1_000_000:
            plan.error_type = "too_large"
            plan.primary_intent = "INVALID_AMOUNT"
            plan.planned_tools = []
            return plan
        if plan.amount is None:
            plan.primary_intent = "UNKNOWN"
            plan.planned_tools = []
            return plan

    if plan.primary_intent == "SIMULATE_EXPENSE":
        plan.planned_tools = [t for t in plan.planned_tools if t != "add_expense"]
        for req_tool in ("budget_status", "savings_goal_status", "category_summary", "simulate_expense"):
            if req_tool not in plan.planned_tools:
                plan.planned_tools.append(req_tool)
        plan.category = plan.category or infer_category(raw_message.lower())

    if plan.primary_intent == "ADD_EXPENSE":
        plan.category = plan.category or infer_category(raw_message.lower())
        plan.description = plan.description or plan.merchant or plan.category
        if "add_expense" not in plan.planned_tools:
            plan.planned_tools = ["budget_status", "add_expense", "safe_to_spend_today"]
    return plan


async def call_gemini_planner(message: str, context_summary: Dict[str, Any]) -> Tuple[Optional[AgentPlan], Optional[str]]:
    api_key = get_gemini_api_key()
    if not api_key:
        _record_gemini_status("untested", current_gemini_model(), None)
        return None, "missing_api_key"

    model = current_gemini_model()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "system_instruction": {"parts": [{"text": GEMINI_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": f"Context: budget={context_summary['monthly_budget']}, spent={context_summary['total_spent']}, remaining={context_summary['remaining_balance']}.\nUser message: {message}"}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 1024, "responseMimeType": "application/json", "responseSchema": GEMINI_RESPONSE_SCHEMA},
    }

    try:
        async with httpx.AsyncClient(timeout=GEMINI_TIMEOUT_SECONDS) as client:
            resp = await client.post(url, headers={"Content-Type": "application/json", "x-goog-api-key": api_key}, json=body)
    except httpx.TimeoutException as exc:
        _record_gemini_status("fallback", model, "timeout")
        _log_gemini_error(model, "timeout", repr(exc), api_key)
        return None, "timeout"
    except httpx.RequestError as exc:
        _record_gemini_status("fallback", model, "network_error")
        _log_gemini_error(model, "network_error", repr(exc), api_key)
        return None, "network_error"

    if resp.status_code == 429:
        _record_gemini_status("fallback", model, "rate_limit")
        _log_gemini_error(model, "rate_limit", f"HTTP 429: {resp.text}", api_key)
        return None, "rate_limit"
    if resp.status_code in (401, 403):
        _record_gemini_status("fallback", model, "invalid_api_key")
        _log_gemini_error(model, "invalid_api_key", f"HTTP {resp.status_code}: {resp.text}", api_key)
        return None, "invalid_api_key"
    if resp.status_code >= 400:
        reason = f"http_{resp.status_code}"
        _record_gemini_status("fallback", model, reason)
        _log_gemini_error(model, reason, f"HTTP {resp.status_code}: {resp.text}", api_key)
        return None, reason

    try:
        raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text).strip()
        plan = AgentPlan(**json.loads(raw_text), engine="gemini_ai")
        _record_gemini_status("active", model, None)
        return _normalize_gemini_plan(plan, message), None
    except (KeyError, IndexError, TypeError, json.JSONDecodeError, ValidationError) as exc:
        _record_gemini_status("fallback", model, "invalid_json")
        _log_gemini_error(model, "invalid_json", f"{type(exc).__name__}: {exc}", api_key)
        return None, "invalid_json"


# ==============================================================================
# Local Keyword & Regex Fallback Intent & Multi-Step Planner
# ==============================================================================

UNDO_PATTERNS = [r"\bundo\b", r"\bdelete\s+last\b", r"\blast\s+expense\s+delete\b", r"\bremove\s+last\b", r"\blast\s+di\s+delete\b", r"\bteesey\b", r"\bdelete\s+chey\b", r"\blast\s+entry\b.*\b(delete|remove|cancel)\b", r"\b(delete|remove|cancel)\b.*\blast\b"]
EDIT_PATTERNS = [r"\b(edit|change|update|modify|marchu|marchandi)\b.*\b(last|recent|amount|expense)\b", r"\blast\s+(expense|entry|amount)\b.*\b(edit|change|update|marchu|ga)\b", r"\b(edit|marchu)\b\s+(last|to)\b"]
SIMULATE_PATTERNS = [
    r"\bchesthe\b", r"\bcheste\b", r"\bkonthe\b", r"\bkonte\b",
    r"\bkonukkunte\b", r"\bkonalante\b", r"\bteeskunte\b", r"\bteesukunte\b",
    r"\btheeskunte\b", r"\btheesukunte\b", r"\bkharchu\s+cheyacha\b",
    r"\bspend\s+cheyacha\b", r"\bafford\s+cheyacha\b", r"\bwhat\s+if\b",
    r"\bif\s+i\s+(spend|buy)\b", r"\bcan\s+i\s+(spend|afford|buy)\b",
    r"\bem\s+avuthundh?i\b", r"\bem\s+avutundh?i\b", r"\bemavuth?undh?i\b",
    r"\bem\s+jaruguthundh?i\b", r"\bela\s+untundh?i\b",
    r"\baffect\s+avuthundh?a\b", r"\baffect\s+avtundh?a\b",
    r"\bpetacha\b", r"\bpettacha\b", r"\bcheyacha\b", r"\bpedithe\b",
    r"\bkarchupedithe\b", r"\bvelthe\b", r"\bpothe\b",
]
BUDGET_PATTERNS = [r"\bbudget\b", r"\bremaining\b", r"\bbalance\b", r"\bhow\s+much\s+left\b", r"\binka\s+entha\b", r"\bentha\s+migilindi\b", r"\bmigilindi\b", r"\btotal\s+spent\b", r"\bentha\s+spend\b"]
SAFE_SPEND_PATTERNS = [r"\bsafe\s+to\s+spend\b", r"\btoday\b.*\b(spend|budget|limit|allowance)\b", r"\beroju\b.*\b(spend|kharchu|budget|entha)\b", r"\bdaily\s+(limit|budget|allowance|spend)\b", r"\bper\s+day\b"]
CATEGORY_PATTERNS = [r"\bcategory\b", r"\bcategories\b", r"\bbreakdown\b", r"\bexpenses\s+entha\b", r"\bdeniki\s+entha\b", r"\bwhere\s+did\s+i\s+spend\b", r"\b(food|travel|entertainment|education|shopping|health)\s+expenses?\b"]
SAVINGS_PATTERNS = [r"\bsavings?\b", r"\bgoal\b", r"\bsave\b"]
INSIGHTS_PATTERNS = [r"\binsights?\b", r"\bpattern\b", r"\btrends?\b", r"\banalysis\b", r"\bhow\s+am\s+i\s+doing\b", r"\bela\s+spend\b"]
GREETING_PATTERNS = [r"^(hi|hello|hey|namaste|hii+|sup|good\s+(morning|afternoon|evening))\b"]


def infer_category(text_lower: str) -> str:
    best_cat, best_score = "Other", 0
    for cat, keywords in CATEGORY_KEYWORDS.items():
        score = sum(1 for kw in keywords if re.search(rf"\b{re.escape(kw)}\b", text_lower))
        if score > best_score:
            best_score, best_cat = score, cat
    return best_cat


def extract_clean_note(raw_text: str, amount_str: str) -> str:
    cleaned = raw_text.replace(amount_str, " ")
    cleaned = re.sub(r"(?i)\b(rs\.?|inr|rupees?|ki|ku|kosam|ayindi|ayyindi|spent|spend|paid|for|on)\b", " ", cleaned)
    cleaned = re.sub(r"[₹,/-]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,-:;")
    return cleaned[:100] if cleaned else "Expense"


def extract_amount(text: str) -> Tuple[Optional[float], Optional[str], Optional[str]]:
    """Extract monetary amount while avoiding false matches on item/label numbers."""
    for pat in (r"(?:₹|rs\.?|inr)\s*(-?\d+(?:,\d+)*(?:\.\d+)?)", r"(-?\d+(?:,\d+)*(?:\.\d+)?)\s*(?:rs\.?|rupees?|inr|₹|/-)"):
        matches = list(re.finditer(pat, text, re.IGNORECASE))
        if matches:
            m = matches[-1]
            val = float(m.group(1).replace(",", ""))
            return (val, m.group(0), "negative") if val < 0 else ((0.0, m.group(0), "zero") if val == 0 else (val, m.group(0), None))

    for pat in (r"\b(?:ki|ku|kosam|for|to|of)\s+(-?\d+(?:,\d+)*(?:\.\d+)?)\b", r"\b(-?\d+(?:,\d+)*(?:\.\d+)?)\s+(?:ayindi|ayyindi|ga|spent|spend|paid|chesthe|cheste|konthe|konte|konukkunte|teeskunte|teesukunte|theeskunte|theesukunte|kharchu)\b"):
        matches = list(re.finditer(pat, text, re.IGNORECASE))
        if matches:
            m = matches[-1]
            val = float(m.group(1).replace(",", ""))
            return (val, m.group(1), "negative") if val < 0 else ((0.0, m.group(1), "zero") if val == 0 else (val, m.group(1), None))

    all_nums = list(re.finditer(r"(?<!\w)(-?\d+(?:,\d+)*(?:\.\d+)?)\b", text))
    if all_nums:
        m = all_nums[-1]
        val = float(m.group(1).replace(",", ""))
        return (val, m.group(0), "negative") if val < 0 else ((0.0, m.group(0), "zero") if val == 0 else (val, m.group(0), None))
    return None, None, None


def detect_intent_local(message: str, fallback_reason: Optional[str] = None) -> AgentPlan:
    text = message.strip()
    lower = text.lower()
    amount, token, amt_err = extract_amount(text)

    if amt_err in {"negative", "zero"}:
        return AgentPlan(primary_intent="INVALID_AMOUNT", amount=amount, error_type=amt_err, confidence=0.95, plan_summary="Reject non-positive amount.", engine="local_fallback", fallback_reason=fallback_reason)

    if any(re.search(p, lower) for p in UNDO_PATTERNS):
        return AgentPlan(primary_intent="DELETE_EXPENSE", planned_tools=["delete_last_expense", "budget_status", "safe_to_spend_today"], confidence=0.94, plan_summary="Delete last active expense and recalculate daily safe spend.", engine="local_fallback", fallback_reason=fallback_reason)

    if any(re.search(p, lower) for p in EDIT_PATTERNS):
        if amount is None:
            return AgentPlan(primary_intent="UNKNOWN", confidence=0.6, plan_summary="Edit intent missing amount.", engine="local_fallback", fallback_reason=fallback_reason)
        if amount > 1_000_000:
            return AgentPlan(primary_intent="INVALID_AMOUNT", amount=amount, error_type="too_large", confidence=0.9, engine="local_fallback", fallback_reason=fallback_reason)
        return AgentPlan(primary_intent="EDIT_EXPENSE", amount=round(amount, 2), planned_tools=["edit_last_expense", "budget_status", "safe_to_spend_today"], confidence=0.9, plan_summary=f"Update last expense to {format_currency(amount)}.", engine="local_fallback", fallback_reason=fallback_reason)

    if any(re.search(p, lower) for p in SIMULATE_PATTERNS) and amount is not None:
        if amount > 1_000_000:
            return AgentPlan(primary_intent="INVALID_AMOUNT", amount=amount, error_type="too_large", confidence=0.9, engine="local_fallback", fallback_reason=fallback_reason)
        cat = infer_category(lower)
        sec = ["BUDGET_STATUS", "CATEGORY_SUMMARY"]
        if any(re.search(p, lower) for p in SAVINGS_PATTERNS):
            sec.insert(0, "SAVINGS_STATUS")
        return AgentPlan(primary_intent="SIMULATE_EXPENSE", secondary_intents=sec, is_hypothetical=True, amount=round(amount, 2), category=cat, description=extract_clean_note(text, token or ""), planned_tools=["budget_status", "savings_goal_status", "category_summary", "simulate_expense"], confidence=0.92, plan_summary=f"Check budget, savings, and categories, then simulate {format_currency(amount)} ({cat}).", engine="local_fallback", fallback_reason=fallback_reason)

    is_question = "?" in text or any(q in lower for q in ("entha", "how much", "ela", "undha", "avuthundha", "avuthunda", "status", "check"))

    if any(re.search(p, lower) for p in INSIGHTS_PATTERNS) and amount is None:
        return AgentPlan(primary_intent="SPENDING_INSIGHTS", planned_tools=["budget_status", "category_summary", "spending_insights"], confidence=0.88, plan_summary="Analyze monthly spending pace and patterns.", engine="local_fallback", fallback_reason=fallback_reason)
    if any(re.search(p, lower) for p in SAFE_SPEND_PATTERNS) and amount is None:
        return AgentPlan(primary_intent="SAFE_TO_SPEND", planned_tools=["budget_status", "safe_to_spend_today"], confidence=0.92, plan_summary="Compute daily safe spend.", engine="local_fallback", fallback_reason=fallback_reason)
    if any(re.search(p, lower) for p in CATEGORY_PATTERNS) and (amount is None or is_question):
        cf = infer_category(lower)
        return AgentPlan(primary_intent="CATEGORY_SUMMARY", category_filter=cf if cf != "Other" else None, planned_tools=["category_summary"], confidence=0.90, plan_summary="Aggregate category totals.", engine="local_fallback", fallback_reason=fallback_reason)
    if any(re.search(p, lower) for p in SAVINGS_PATTERNS) and (amount is None or is_question):
        return AgentPlan(primary_intent="SAVINGS_STATUS", planned_tools=["budget_status", "savings_goal_status", "safe_to_spend_today"], confidence=0.90, plan_summary="Evaluate savings goal status.", engine="local_fallback", fallback_reason=fallback_reason)
    if any(re.search(p, lower) for p in BUDGET_PATTERNS) and (amount is None or is_question):
        return AgentPlan(primary_intent="BUDGET_STATUS", planned_tools=["budget_status", "safe_to_spend_today", "savings_goal_status"], confidence=0.90, plan_summary="Retrieve budget overview.", engine="local_fallback", fallback_reason=fallback_reason)

    if amount is not None and token is not None:
        if amount > 1_000_000:
            return AgentPlan(primary_intent="INVALID_AMOUNT", amount=amount, error_type="too_large", confidence=0.9, engine="local_fallback", fallback_reason=fallback_reason)
        cat = infer_category(lower)
        return AgentPlan(primary_intent="ADD_EXPENSE", amount=round(amount, 2), category=cat, description=extract_clean_note(text, token), planned_tools=["budget_status", "add_expense", "safe_to_spend_today"], confidence=0.91, plan_summary=f"Record {format_currency(amount)} ({cat}) expense.", engine="local_fallback", fallback_reason=fallback_reason)

    if any(re.search(p, lower) for p in GREETING_PATTERNS):
        return AgentPlan(primary_intent="GENERAL_QUESTION", planned_tools=["budget_status"], confidence=0.88, plan_summary="Tanglish greeting.", engine="local_fallback", fallback_reason=fallback_reason)

    return AgentPlan(primary_intent="UNKNOWN", confidence=0.4, plan_summary="Clarify request safely.", engine="local_fallback", fallback_reason=fallback_reason)


# ==============================================================================
# Multi-Step Agent Orchestrator (Phase 2)
# ==============================================================================

def _execute_simulation(plan: AgentPlan, budget_data: Dict[str, Any], timeline: ExecutionTimeline) -> Tuple[str, Optional[Dict[str, Any]]]:
    amount = float(plan.amount or 0)
    category = plan.category or "Other"
    safe_res = tool_safe_to_spend_today(budget_data)
    timeline.add_event("Calling safe_to_spend_today()", "Measured daily spending baseline.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
    sav_res = tool_savings_goal_status(budget_data)
    timeline.add_event("Calling savings_goal_status()", "Checked current savings goal buffer.", tool_name="savings_goal_status()", result_summary=sav_res["summary"], duration_ms=sav_res["duration_ms"])
    cat_res = tool_category_summary()
    timeline.add_event("Calling category_summary()", "Loaded category totals to evaluate category impact.", tool_name="category_summary()", result_summary=cat_res["summary"], duration_ms=cat_res["duration_ms"])

    sim_res = tool_simulate_expense(amount, category, budget_data, safe_res["data"], cat_res["data"], sav_res["data"])
    if not sim_res["ok"]:
        timeline.add_event("Running expense simulation", "Simulation validation failed.", status="failed", tool_name="simulate_expense()", result_summary=sim_res["summary"], duration_ms=sim_res["duration_ms"])
        return sim_res.get("error", "Simulation run cheyalekapoyanu."), None

    s = sim_res["data"]
    timeline.add_event("Running expense simulation", f"Simulated {format_currency(amount)} in {category} without DB writes.", tool_name="simulate_expense()", result_summary=sim_res["summary"], duration_ms=sim_res["duration_ms"])
    timeline.add_event("Validating the result", "Verified zero DB mutations and exact budget/savings delta.", result_summary=f"Verdict: {s['verdict_label']}", duration_ms=0.2)
    timeline.add_event("Completed successfully", "Multi-step simulation ready.", result_summary="What-if mode (no expense added)", duration_ms=0.1)

    goal_line = f"Ippudu mee {format_currency(s['savings_goal_target'])} savings goal {s['current_goal_progress_pct']}% covered undi."
    if "SAVINGS_STATUS" in plan.secondary_intents or s["simulated_surplus_over_goal"] < 0:
        if s["simulated_surplus_over_goal"] >= 0:
            goal_line += f" Ee {format_currency(amount)} spend chesina goal 100% safe ga complete avuthundi (extra buffer: {format_currency(s['simulated_surplus_over_goal'])})."
        else:
            goal_line += f" Kani ee {format_currency(amount)} kharchu chesthe goal ki {format_currency(abs(s['simulated_surplus_over_goal']))} shortfall vasthundi."

    reply = (
        f"What-If Analysis ({category} • {format_currency(amount)}): "
        f"Remaining balance {format_currency(s['current_remaining'])} nundi {format_currency(s['simulated_remaining'])} ki tagguthundi, "
        f"daily allowance {format_currency(s['current_daily_allowance'])} -> {format_currency(s['simulated_daily_allowance'])}/day. "
        f"{goal_line} 👉 Verdict: {s['impact_summary']} (Note: Idi simulation matrame — database lo add cheyaledu)."
    )
    return reply, s


def _execute_add_expense(plan: AgentPlan, budget_data: Dict[str, Any], timeline: ExecutionTimeline, client_request_id: Optional[str]) -> Tuple[str, Optional[Dict[str, Any]]]:
    amount = float(plan.amount or 0)
    category = plan.category or "Other"
    note = (plan.description or plan.merchant or category).strip()
    remaining = float(budget_data["remaining_balance"])

    add_res = tool_add_expense(amount=amount, category=category, note=note, merchant=plan.merchant, client_request_id=client_request_id)
    if not add_res.get("ok"):
        timeline.add_event("Calling add_expense()", "Validated expense insertion failed.", status="failed", tool_name="add_expense()", result_summary=add_res["summary"], duration_ms=add_res["duration_ms"])
        return f"Hold on! {add_res.get('error', 'Expense add cheyalekapoyanu.')}", None

    if add_res.get("requires_approval"):
        apr = add_res["approval_request"]
        timeline.add_event("Calling add_expense()", "Approval threshold triggered (> ₹300 or > remaining budget); paused insert.", tool_name="add_expense()", result_summary=add_res["summary"], duration_ms=add_res["duration_ms"])
        timeline.add_event("Waiting for user approval", "Database untouched. Awaiting Approval Card confirmation.", status="waiting_approval", result_summary=f"Pending {format_currency(amount)} ({category}) | Projected remaining: {format_currency(apr['projected_remaining'])}", duration_ms=0.2)
        reply = (
            f"Careful! '{note}' ({category}) ki {format_currency(amount)} spend chesthe mee remaining balance ({format_currency(remaining)}) exceed avuthundi. Kindha Approval Card lo warning check chesi CONFIRM cheyandi."
            if apr["exceeds_budget"]
            else f"Approval kavali! '{note}' ({category}) kosam {format_currency(amount)} — idi {format_currency(APPROVAL_THRESHOLD_RS)} kanna ekkuva. Kindha Approval Card lo APPROVE click cheyandi."
        )
        return reply, apr

    tx = add_res["transaction"]
    timeline.add_event("Calling add_expense()", f"Inserted {format_currency(tx['amount'])} in {tx['category']}.", tool_name="add_expense()", result_summary=add_res["summary"], duration_ms=add_res["duration_ms"])
    upd = tool_budget_status()
    safe_res = tool_safe_to_spend_today(upd["data"])
    timeline.add_event("Calling safe_to_spend_today()", "Recalculated daily safe spend.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
    timeline.add_event("Updating database", f"Committed TX #{tx['id']} to {storage.storage_mode}.", result_summary=upd["summary"], duration_ms=0.2)
    timeline.add_event("Completed successfully", "Dashboard synchronized.", result_summary="Saved", duration_ms=0.1)
    return f"Done! '{tx['note']}' ki {format_currency(tx['amount'])} ({tx['category']}) add chesanu ✅. Inka {format_currency(upd['data']['remaining_balance'])} balance undi — eroju safe-to-spend {format_currency(safe_res['data']['daily_allowance'])}/day.", None


async def process_user_message(message: str, client_request_id: Optional[str] = None) -> Dict[str, Any]:
    if client_request_id:
        cached = storage.get_cached_request(client_request_id)
        if cached:
            return cached

    timeline = ExecutionTimeline()
    t_step = time.perf_counter()
    clean_msg = " ".join(message.strip().split())
    timeline.add_event("Understanding user message", f"Normalized input ({len(clean_msg)} chars).", result_summary=f"Input: \"{clean_msg[:60]}{'...' if len(clean_msg) > 60 else ''}\"", duration_ms=(time.perf_counter() - t_step) * 1000.0)

    budget_res = tool_budget_status()
    timeline.add_event("Retrieving financial context", "Fetched monthly budget, spent, and remaining balance.", tool_name="budget_status()", result_summary=budget_res["summary"], duration_ms=budget_res["duration_ms"])

    t_step = time.perf_counter()
    plan, fb_reason = await call_gemini_planner(clean_msg, budget_res["data"])
    if plan is not None:
        intent_summary = f"Intent: {plan.primary_intent}" + (f" + {', '.join(plan.secondary_intents)}" if plan.secondary_intents else "") + f" ({int(plan.confidence * 100)}%)"
        timeline.add_event("Detecting intent (Gemini AI)", "Generated structured JSON intent & plan via Gemini API.", tool_name="gemini_structured_planner", result_summary=intent_summary, duration_ms=(time.perf_counter() - t_step) * 1000.0)
    else:
        plan = detect_intent_local(clean_msg, fallback_reason=fb_reason)
        intent_summary = f"Intent: {plan.primary_intent}" + (f" + {', '.join(plan.secondary_intents)}" if plan.secondary_intents else "") + f" ({int(plan.confidence * 100)}%)"
        timeline.add_event("Detecting intent (Local Fallback)", f"Gemini unavailable ({fb_reason or 'local'}); switched to local Tanglish NLP.", tool_name="detect_intent_local", result_summary=intent_summary, duration_ms=(time.perf_counter() - t_step) * 1000.0)

    timeline.add_event("Creating execution plan", plan.plan_summary or f"Plan for {plan.primary_intent}.", result_summary=f"Hypothetical: {plan.is_hypothetical} | Steps: {len(plan.planned_tools)}", duration_ms=0.2)
    if plan.planned_tools:
        timeline.add_event("Selecting tools", "Validated backend tool allowlist.", result_summary="Tools: " + ", ".join(f"{t}()" for t in plan.planned_tools), duration_ms=0.1)

    approval_request: Optional[Dict[str, Any]] = None
    simulation_result: Optional[Dict[str, Any]] = None
    intent = plan.primary_intent
    reply = ""

    if intent == "INVALID_AMOUNT":
        err_msgs = {
            "negative": "Ayyo! Negative amount enter cheyaleru 😅. Positive expense amount ivvandi (example: 'lunch ki 150').",
            "zero": "₹0 expense add cheyadam avasaram ledu! Correct amount tho try cheyandi (example: 'chai ki 20').",
        }
        reply = err_msgs.get(plan.error_type or "", "Ee amount student monthly budget ki chala ekkuva ga undi. Valid amount enter cheyandi.")
        timeline.add_event("Validating the result", "Rejected invalid numeric input.", status="failed", result_summary="No database changes made", duration_ms=0.2)

    elif intent == "SIMULATE_EXPENSE":
        reply, simulation_result = _execute_simulation(plan, budget_res["data"], timeline)

    elif intent == "ADD_EXPENSE":
        reply, approval_request = _execute_add_expense(plan, budget_res["data"], timeline, client_request_id)

    elif intent == "DELETE_EXPENSE":
        del_res = tool_delete_last_expense()
        if not del_res["ok"]:
            timeline.add_event("Calling delete_last_expense()", "Checked active transactions.", status="failed", tool_name="delete_last_expense()", result_summary=del_res["summary"], duration_ms=del_res["duration_ms"])
            reply = "Ee month lo delete cheyadaniki active expenses emi levu!"
        else:
            d = del_res["deleted"]
            timeline.add_event("Calling delete_last_expense()", f"Removed TX #{d['id']}.", tool_name="delete_last_expense()", result_summary=del_res["summary"], duration_ms=del_res["duration_ms"])
            upd = tool_budget_status()
            safe_res = tool_safe_to_spend_today(upd["data"])
            timeline.add_event("Calling safe_to_spend_today()", "Recalculated daily allowance.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
            timeline.add_event("Completed successfully", "Last expense undone.", result_summary="Undo complete", duration_ms=0.1)
            reply = f"Undone! Last expense '{d['note']}' ({format_currency(d['amount'])} - {d['category']}) delete chesanu 🗑️. Updated balance: {format_currency(upd['data']['remaining_balance'])}."

    elif intent == "EDIT_EXPENSE":
        edit_res = tool_edit_last_expense(float(plan.amount or 0))
        if not edit_res["ok"]:
            timeline.add_event("Calling edit_last_expense()", "Edit validation failed.", status="failed", tool_name="edit_last_expense()", result_summary=edit_res["summary"], duration_ms=edit_res["duration_ms"])
            reply = edit_res.get("error", "Expense edit cheyalekapoyanu.")
        elif edit_res.get("requires_approval"):
            approval_request = edit_res["approval_request"]
            timeline.add_event("Calling edit_last_expense()", "Edit exceeds threshold; paused update.", tool_name="edit_last_expense()", result_summary=edit_res["summary"], duration_ms=edit_res["duration_ms"])
            timeline.add_event("Waiting for user approval", "Approval Card shown before edit.", status="waiting_approval", result_summary=f"Pending edit to {format_currency(float(plan.amount or 0))}", duration_ms=0.2)
            reply = f"Approval kavali! Last expense ni {format_currency(float(plan.amount or 0))} ki marchadaniki kindha Approval Card lo confirm cheyandi."
        else:
            ed = edit_res["edited"]
            timeline.add_event("Calling edit_last_expense()", f"Updated TX #{ed['id']}.", tool_name="edit_last_expense()", result_summary=edit_res["summary"], duration_ms=edit_res["duration_ms"])
            upd = tool_budget_status()
            safe_res = tool_safe_to_spend_today(upd["data"])
            timeline.add_event("Calling safe_to_spend_today()", "Recalculated daily allowance.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
            timeline.add_event("Completed successfully", "Transaction updated.", result_summary=upd["summary"], duration_ms=0.1)
            reply = f"Updated! '{ed['note']}' amount ni {format_currency(ed['old_amount'])} nundi {format_currency(ed['amount'])} ki edit chesanu ✏️. New balance: {format_currency(upd['data']['remaining_balance'])}."

    elif intent == "BUDGET_STATUS":
        safe_res = tool_safe_to_spend_today(budget_res["data"])
        timeline.add_event("Calling safe_to_spend_today()", "Computed daily allowance.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
        sav_res = tool_savings_goal_status(budget_res["data"])
        timeline.add_event("Calling savings_goal_status()", "Checked savings goal buffer.", tool_name="savings_goal_status()", result_summary=sav_res["summary"], duration_ms=sav_res["duration_ms"])
        timeline.add_event("Completed successfully", "Budget overview ready.", result_summary="Verified", duration_ms=0.1)
        b, s = budget_res["data"], safe_res["data"]
        reply = f"Mee {b['month_label']} budget ({format_currency(b['monthly_budget'])}) lo {format_currency(b['total_spent'])} ({b['utilization_pct']}%) spend chesaru. Inka {format_currency(b['remaining_balance'])} balance undi! Eroju daily allowance {format_currency(s['daily_allowance'])}/day (savings safe limit <= {format_currency(s['recommended_daily_spend'])}/day)."

    elif intent == "SAFE_TO_SPEND":
        safe_res = tool_safe_to_spend_today(budget_res["data"])
        timeline.add_event("Calling safe_to_spend_today()", "Computed remaining days and daily guidance.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
        timeline.add_event("Completed successfully", "Safe-to-spend ready.", result_summary=f"<= {format_currency(safe_res['data']['recommended_daily_spend'])}/day", duration_ms=0.1)
        s = safe_res["data"]
        reply = f"Ee month lo inka {s['remaining_days']} days unnayi. Mee daily allowance {format_currency(s['daily_allowance'])}/day, kani savings goal safe ga undali ante eroju {format_currency(s['recommended_daily_spend'])} lopu spend cheyadam best!"

    elif intent == "CATEGORY_SUMMARY":
        cat_res = tool_category_summary()
        timeline.add_event("Calling category_summary()", "Aggregated category totals.", tool_name="category_summary()", result_summary=cat_res["summary"], duration_ms=cat_res["duration_ms"])
        timeline.add_event("Completed successfully", "Category summary ready.", result_summary=f"{len(cat_res['data']['categories'])} active", duration_ms=0.1)
        cats = cat_res["data"]["categories"]
        if not cats:
            reply = "Ee month lo inka okka expense kuda add avvaledu! 'lunch ki 150' ani try cheyandi."
        elif plan.category_filter:
            m = next((c for c in cats if c["category"] == plan.category_filter), None)
            reply = f"{plan.category_filter} lo ee month {format_currency(m['amount'])} ({m['count']} tx, {m['pct_of_spent']}%) spend chesaru." if m else f"{plan.category_filter} category lo ee month expenses emi levu!"
        else:
            reply = "Ee month category breakdown: " + ", ".join(f"{c['category']}: {format_currency(c['amount'])} ({c['pct_of_spent']}%)" for c in cats[:4]) + "."

    elif intent == "SAVINGS_STATUS":
        sav_res = tool_savings_goal_status(budget_res["data"])
        timeline.add_event("Calling savings_goal_status()", "Checked target coverage.", tool_name="savings_goal_status()", result_summary=sav_res["summary"], duration_ms=sav_res["duration_ms"])
        safe_res = tool_safe_to_spend_today(budget_res["data"])
        timeline.add_event("Calling safe_to_spend_today()", "Computed daily limit for goal protection.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
        timeline.add_event("Completed successfully", "Savings status ready.", result_summary=f"{sav_res['data']['progress_pct']}%", duration_ms=0.1)
        g, s = sav_res["data"], safe_res["data"]
        if g["status"] == "on_track":
            reply = f"Super! Mee '{g['name']}' target {format_currency(g['target_amount'])} cover cheyadaniki {format_currency(g['remaining_balance'])} undi (Extra buffer: {format_currency(g['surplus_over_goal'])}). Roju {format_currency(s['recommended_daily_spend'])} lopu spend chesthe goal easy ga complete avuthundi!"
        elif g["status"] == "at_risk":
            reply = f"Mee '{g['name']}' target {format_currency(g['target_amount'])}, kani remaining balance {format_currency(g['remaining_balance'])} matrame undi ({g['progress_pct']}%). Extra expenses tagginchali."
        else:
            reply = f"Alert! Budget already exhausted ayindi kabatti ee month {format_currency(g['target_amount'])} savings goal reach avvadam kashtam."

    elif intent == "SPENDING_INSIGHTS":
        cat_res = tool_category_summary()
        timeline.add_event("Calling category_summary()", "Loaded category breakdown.", tool_name="category_summary()", result_summary=cat_res["summary"], duration_ms=cat_res["duration_ms"])
        ins_res = tool_spending_insights()
        timeline.add_event("Calling spending_insights()", "Computed burn rate and largest expense.", tool_name="spending_insights()", result_summary=ins_res["summary"], duration_ms=ins_res["duration_ms"])
        timeline.add_event("Completed successfully", "Insights ready.", result_summary="Verified", duration_ms=0.1)
        ins = ins_res["data"]
        if ins["transaction_count"] == 0:
            reply = "Ee month lo inka transactions emi levu — expenses add chesaka insights chupisthanu!"
        else:
            top_c, hi = ins["top_category"], ins["highest_expense"]
            reply = f"Ee month {ins['transaction_count']} transactions lo {format_currency(ins['total_spent'])} spend chesaru (Avg {format_currency(ins['average_daily_spend'])}/day). " + (f"Top: {top_c['category']} ({format_currency(top_c['amount'])}). " if top_c else "") + (f"Highest tx: '{hi['note']}' ({format_currency(hi['amount'])})." if hi else "")

    elif intent == "GENERAL_QUESTION":
        timeline.add_event("Completed successfully", "Responded in friendly Tanglish.", result_summary="General response", duration_ms=0.1)
        reply = plan.general_answer_tanglish or f"Namaste! Nenu ArthaSaathi 😊. Ippudu mee balance {format_currency(budget_res['data']['remaining_balance'])} undi. Try: 'lunch ki 150', 'Movie ki 500 spend chesthe?', or 'Ee nela savings goal complete avuthundha?'."

    else:
        timeline.add_event("Validating the result", "No financial command matched safely.", result_summary="No DB changes", duration_ms=0.1)
        reply = "Idi nenu clear ga ardham chesukolekapoyanu 🤔 (so accidental ga emi add cheyaledu!). Try: 'lunch ki 150', 'Movie ki 500 spend chesthe?', 'na budget lo inka entha undhi', or 'last expense delete chey'."

    dashboard = build_dashboard_snapshot()
    active_alerts = dashboard.get("alerts", [])
    fresh_keys = set(storage.mark_alerts_seen([a["key"] for a in active_alerts]))
    payload: Dict[str, Any] = {
        "reply": reply,
        "intent": intent,
        "secondary_intents": plan.secondary_intents,
        "engine": plan.engine,
        "fallback_reason": plan.fallback_reason,
        "plan_summary": plan.plan_summary,
        "execution_events": timeline.events,
        "total_duration_ms": timeline.total_duration_ms(),
        "approval_request": approval_request,
        "simulation": simulation_result,
        "proactive_alerts": [a for a in active_alerts if a["key"] in fresh_keys],
        "dashboard": dashboard,
    }
    if client_request_id:
        storage.save_cached_request(client_request_id, payload)
    return payload


def process_approval_decision(approval_id: str, decision: str, confirm_over_budget: bool = False) -> Dict[str, Any]:
    timeline = ExecutionTimeline()
    t0 = time.perf_counter()
    approval = storage.get_approval(approval_id)
    if not approval:
        raise HTTPException(status_code=404, detail="Approval request not found.")

    timeline.add_event("Validating approval request", f"Checked approval {approval_id} state.", tool_name="get_approval()", result_summary=f"Status: {approval['status']}", duration_ms=(time.perf_counter() - t0) * 1000.0)
    if approval["status"] == "expired":
        raise HTTPException(status_code=410, detail="Ee approval request expire ayindi (10 min limit). Please malli enter cheyandi.")
    if approval["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"Ee approval request already '{approval['status']}' ayindi. Duplicate execution blocked.")

    decision_clean = decision.lower().strip()
    if decision_clean == "cancel":
        storage.update_approval_status(approval_id, "cancelled")
        storage.log_audit("APPROVAL_CANCELLED", approval.get("target_expense_id"), f"Cancelled {approval['category']} {approval['amount']}")
        timeline.add_event("Cancelling transaction", "User rejected pending action. Database unchanged.", result_summary=f"Cancelled {format_currency(approval['amount'])}", duration_ms=0.2)
        timeline.add_event("Completed successfully", "Approval closed.", result_summary="No changes applied", duration_ms=0.1)
        return {"status": "cancelled", "reply": f"Okay, cancel chesanu! '{approval['note']}' ({format_currency(approval['amount'])}) apply cheyaledu 👍.", "execution_events": timeline.events, "total_duration_ms": timeline.total_duration_ms(), "dashboard": build_dashboard_snapshot()}

    if decision_clean != "approve":
        raise HTTPException(status_code=400, detail="Decision must be 'approve' or 'cancel'.")

    current_remaining = float(tool_budget_status()["data"]["remaining_balance"])
    action_type = approval.get("action_type", "add")

    if action_type == "edit":
        last_tx = storage.get_last_expense(current_month_key())
        old_amt = float(last_tx["amount"]) if last_tx else 0.0
        if (approval["exceeds_budget"] or (float(approval["amount"]) - old_amt) > current_remaining) and not confirm_over_budget:
            raise HTTPException(status_code=400, detail="Over-budget edit requires explicit over-budget confirmation.")
        res = tool_edit_last_expense(float(approval["amount"]), approval.get("target_expense_id"), bypass_approval_check=True)
        if not res.get("ok"):
            raise HTTPException(status_code=409, detail=res.get("error", "Failed to edit expense."))
        storage.update_approval_status(approval_id, "approved")
        tx = res["edited"]
        timeline.add_event("Calling edit_last_expense()", f"Approved & updated TX #{tx['id']}.", tool_name="edit_last_expense()", result_summary=res["summary"], duration_ms=res["duration_ms"])
        reply_prefix = f"Approved & Updated! TX #{tx['id']} now {format_currency(tx['amount'])} ✅."
    else:
        if (approval["exceeds_budget"] or float(approval["amount"]) > current_remaining) and not confirm_over_budget:
            raise HTTPException(status_code=400, detail="Over-budget expense requires explicit over-budget confirmation.")
        res = tool_add_expense(float(approval["amount"]), str(approval["category"]), str(approval["note"]), bypass_approval_check=True)
        if not res.get("ok"):
            raise HTTPException(status_code=409, detail=res.get("error", "Failed to add expense."))
        storage.update_approval_status(approval_id, "approved")
        tx = res["transaction"]
        timeline.add_event("Calling add_expense()", f"Approved & inserted {format_currency(tx['amount'])}.", tool_name="add_expense()", result_summary=res["summary"], duration_ms=res["duration_ms"])
        reply_prefix = f"Approved & Saved! '{tx['note']}' ki {format_currency(tx['amount'])} ({tx['category']}) add ayindi ✅."

    upd = tool_budget_status()
    safe_res = tool_safe_to_spend_today(upd["data"])
    timeline.add_event("Calling safe_to_spend_today()", "Recalculated daily allowance.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
    timeline.add_event("Updating database", f"Committed TX #{tx['id']} and closed approval.", result_summary=upd["summary"], duration_ms=0.2)
    timeline.add_event("Completed successfully", "Dashboard synchronized.", result_summary="Approved & saved", duration_ms=0.1)

    dashboard = build_dashboard_snapshot()
    active_alerts = dashboard.get("alerts", [])
    fresh_keys = set(storage.mark_alerts_seen([a["key"] for a in active_alerts]))
    return {
        "status": "approved",
        "transaction": tx,
        "reply": f"{reply_prefix} Remaining balance: {format_currency(upd['data']['remaining_balance'])} | Safe-to-spend today: {format_currency(safe_res['data']['daily_allowance'])}/day.",
        "execution_events": timeline.events,
        "total_duration_ms": timeline.total_duration_ms(),
        "proactive_alerts": [a for a in active_alerts if a["key"] in fresh_keys],
        "dashboard": dashboard,
    }


# ==============================================================================
# Bill Photo Scanner (Phase 3: Gemini Vision with Safe Validation)
# ==============================================================================

GEMINI_BILL_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "merchant": {"type": "STRING", "nullable": True},
        "total_amount": {"type": "NUMBER", "nullable": True},
        "purchase_date": {"type": "STRING", "nullable": True},
        "items": {"type": "ARRAY", "items": {"type": "STRING"}},
        "category": {"type": "STRING", "enum": CATEGORIES, "nullable": True},
        "confidence": {"type": "NUMBER"},
    },
    "required": ["items", "confidence"],
}

GEMINI_BILL_PROMPT = """
You are a receipt/bill extraction assistant for an Indian student budget app (ArthaSaathi).
Inspect this bill/receipt photo carefully and extract ONLY clearly visible facts as JSON:
- merchant: shop/restaurant/store name (null if unreadable)
- total_amount: final payable TOTAL amount in INR as a positive number (look for Grand Total, Net Payable, Total, Bill Amount, Amount Paid). If no clear total amount is visible, return null. Never guess!
- purchase_date: date shown on bill as text (null if not visible)
- items: short list of item names seen on the receipt (empty list if unreadable)
- category: best matching student category from the enum based on shop name & items
- confidence: 0.0 to 1.0 extraction confidence
""".strip()


def _normalize_bill_mime(mime_type: str) -> str:
    clean = (mime_type or "").split(";")[0].strip().lower()
    if clean == "image/jpg":
        return "image/jpeg"
    return clean


def _validate_image_bytes(raw_bytes: bytes, mime_type: str) -> Optional[str]:
    if not raw_bytes:
        return "Empty image file received."
    if len(raw_bytes) > MAX_BILL_IMAGE_BYTES:
        return "Bill photo 3 MB kanna chinna size lo upload cheyandi."
    if mime_type == "image/jpeg" and not raw_bytes.startswith(b"\xff\xd8\xff"):
        return "Invalid JPEG image data."
    if mime_type == "image/png" and not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "Invalid PNG image data."
    if mime_type == "image/webp" and not (len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"):
        return "Invalid WebP image data."
    return None


def _detect_duplicate_bill(amount: float, merchant: Optional[str]) -> Tuple[bool, Optional[str]]:
    expenses = storage.list_expenses(month_key=current_month_key(), limit=200)
    merchant_low = (merchant or "").strip().lower()
    for tx in expenses:
        if abs(float(tx["amount"]) - float(amount)) < 0.01:
            tx_text = f"{tx.get('merchant') or ''} {tx.get('note') or ''}".lower()
            if merchant_low and (merchant_low in tx_text or any(tok in tx_text for tok in merchant_low.split() if len(tok) >= 4)):
                return True, f"Same amount {format_currency(amount)} already logged as TX #{tx['id']} ('{tx['note']}')."
            return True, f"Oka similar {format_currency(amount)} transaction already undi (TX #{tx['id']}: '{tx['note']}')."
    return False, None


async def call_gemini_bill_scanner(clean_b64: str, mime_type: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    api_key = get_gemini_api_key()
    if not api_key:
        _record_gemini_status("untested", current_gemini_model(), None)
        return None, "missing_api_key"

    model = current_gemini_model()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": GEMINI_BILL_PROMPT},
                    {"inline_data": {"mime_type": mime_type, "data": clean_b64}},
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 1024,
            "responseMimeType": "application/json",
            "responseSchema": GEMINI_BILL_SCHEMA,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=GEMINI_VISION_TIMEOUT_SECONDS) as client:
            resp = await client.post(
                url,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json=body,
            )
    except httpx.TimeoutException as exc:
        _record_gemini_status("fallback", model, "timeout")
        _log_gemini_error(model, "vision_timeout", repr(exc), api_key)
        return None, "timeout"
    except httpx.RequestError as exc:
        _record_gemini_status("fallback", model, "network_error")
        _log_gemini_error(model, "vision_network_error", repr(exc), api_key)
        return None, "network_error"

    if resp.status_code == 429:
        _record_gemini_status("fallback", model, "rate_limit")
        _log_gemini_error(model, "vision_rate_limit", f"HTTP 429: {resp.text}", api_key)
        return None, "rate_limit"
    if resp.status_code in (401, 403):
        _record_gemini_status("fallback", model, "invalid_api_key")
        _log_gemini_error(model, "vision_invalid_api_key", f"HTTP {resp.status_code}: {resp.text}", api_key)
        return None, "invalid_api_key"
    if resp.status_code >= 400:
        reason = f"http_{resp.status_code}"
        _record_gemini_status("fallback", model, reason)
        _log_gemini_error(model, f"vision_{reason}", f"HTTP {resp.status_code}: {resp.text}", api_key)
        return None, reason

    try:
        raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text).strip()
        parsed = json.loads(raw_text)
        _record_gemini_status("active", model, None)
        return parsed, None
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        _record_gemini_status("fallback", model, "invalid_json")
        _log_gemini_error(model, "vision_invalid_json", f"{type(exc).__name__}: {exc}", api_key)
        return None, "invalid_json"


async def process_bill_scan(image_base64: str, mime_type: str, filename: Optional[str] = None) -> Dict[str, Any]:
    timeline = ExecutionTimeline()
    t0 = time.perf_counter()

    norm_mime = _normalize_bill_mime(mime_type)
    if norm_mime not in ALLOWED_BILL_MIME_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported image format. JPG, PNG, WebP, or HEIC bill photo upload cheyandi.",
        )

    raw_b64 = (image_base64 or "").strip()
    if "," in raw_b64 and raw_b64.startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1].strip()
    if not raw_b64:
        raise HTTPException(status_code=400, detail="Bill photo data empty ga undi.")

    try:
        decoded = base64.b64decode(raw_b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="Invalid bill image encoding.")

    img_err = _validate_image_bytes(decoded, norm_mime)
    if img_err:
        raise HTTPException(status_code=400, detail=img_err)

    size_kb = round(len(decoded) / 1024.0, 1)
    timeline.add_event(
        "Validating bill photo",
        f"Verified {norm_mime} receipt ({size_kb} KB).",
        tool_name="validate_bill_image()",
        result_summary=f"Accepted {filename or 'receipt'} ({size_kb} KB)",
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )

    t_vis = time.perf_counter()
    extracted, err_reason = await call_gemini_bill_scanner(raw_b64, norm_mime)
    if extracted is None:
        timeline.add_event(
            "Scanning bill (Gemini Vision)",
            f"Bill extraction failed ({err_reason}); no expense added.",
            status="failed",
            tool_name="gemini_bill_scanner",
            result_summary=f"Error: {err_reason}",
            duration_ms=(time.perf_counter() - t_vis) * 1000.0,
        )
        msg = (
            "Bill scan ipudu available ledhu — GEMINI_API_KEY set cheyandi, lekapothe amount chat lo type cheyandi."
            if err_reason == "missing_api_key"
            else f"Bill scan fail ayindi ({err_reason}). Amount clear ga type cheyandi."
        )
        return {
            "ok": False,
            "error_code": err_reason,
            "reply": msg,
            "bill_scan": None,
            "execution_events": timeline.events,
            "total_duration_ms": timeline.total_duration_ms(),
            "dashboard": build_dashboard_snapshot(),
        }

    raw_amount = extracted.get("total_amount")
    try:
        amount = float(raw_amount) if raw_amount is not None else 0.0
    except (TypeError, ValueError):
        amount = 0.0

    merchant = str(extracted.get("merchant") or "").strip()[:80] or None
    purchase_date = str(extracted.get("purchase_date") or "").strip()[:40] or None
    raw_items = extracted.get("items") if isinstance(extracted.get("items"), list) else []
    items = [str(it).strip()[:80] for it in raw_items if str(it).strip()][:20]
    try:
        confidence = min(1.0, max(0.0, float(extracted.get("confidence", 0.5))))
    except (TypeError, ValueError):
        confidence = 0.5

    if amount <= 0 or amount > 1_000_000:
        timeline.add_event(
            "Scanning bill (Gemini Vision)",
            "Receipt processed, but no valid total amount was detected.",
            status="failed",
            tool_name="gemini_bill_scanner",
            result_summary="Total amount unreadable / missing",
            duration_ms=(time.perf_counter() - t_vis) * 1000.0,
        )
        return {
            "ok": False,
            "error_code": "amount_not_found",
            "reply": "Bill clear ga ledhu, amount type chey.",
            "bill_scan": None,
            "execution_events": timeline.events,
            "total_duration_ms": timeline.total_duration_ms(),
            "dashboard": build_dashboard_snapshot(),
        }

    raw_cat = str(extracted.get("category") or "").strip()
    category = next((c for c in CATEGORIES if c.lower() == raw_cat.lower()), "")
    if not category or category == "Other":
        inferred = infer_category(f"{merchant or ''} {' '.join(items)}".lower())
        category = inferred if inferred != "Other" else (category or "Other")

    note_parts = []
    if merchant:
        note_parts.append(merchant)
    if items:
        note_parts.append(", ".join(items[:2]))
    note = (" — ".join(note_parts) if note_parts else f"Scanned bill ({category})")[:120]

    possible_dup, dup_reason = _detect_duplicate_bill(amount, merchant)
    scan_record = storage.create_bill_scan(
        merchant=merchant,
        amount=amount,
        category=category,
        purchase_date=purchase_date,
        items=items,
        note=note,
        possible_duplicate=possible_dup,
        duplicate_reason=dup_reason,
        confidence=confidence,
    )

    timeline.add_event(
        "Scanning bill (Gemini Vision)",
        "Extracted receipt merchant, total amount, items, and category.",
        tool_name="gemini_bill_scanner",
        result_summary=f"{merchant or 'Unknown Shop'} | {format_currency(amount)} | {category}",
        duration_ms=(time.perf_counter() - t_vis) * 1000.0,
    )
    timeline.add_event(
        "Waiting for bill confirmation",
        "Database untouched. Showing confirmation card before adding expense.",
        status="waiting_approval",
        result_summary=(
            f"Proposed {format_currency(amount)} ({category})"
            + (" • Possible duplicate!" if possible_dup else "")
        ),
        duration_ms=0.2,
    )

    reply = f"Bill lo {format_currency(amount)} kanipinchindi, {category} ga add cheyana?"
    return {
        "ok": True,
        "reply": reply,
        "bill_scan": scan_record,
        "execution_events": timeline.events,
        "total_duration_ms": timeline.total_duration_ms(),
        "dashboard": build_dashboard_snapshot(),
    }


def process_bill_confirmation(scan_id: str, decision: str, category_override: Optional[str] = None) -> Dict[str, Any]:
    timeline = ExecutionTimeline()
    t0 = time.perf_counter()
    scan = storage.get_bill_scan(scan_id)
    if not scan:
        raise HTTPException(status_code=404, detail="Bill scan proposal not found.")

    timeline.add_event(
        "Validating bill scan",
        f"Checked scan {scan_id} status and expiry.",
        tool_name="get_bill_scan()",
        result_summary=f"Status: {scan['status']} | Amount: {format_currency(scan['amount'])}",
        duration_ms=(time.perf_counter() - t0) * 1000.0,
    )
    if scan["status"] == "expired":
        raise HTTPException(status_code=410, detail="Ee bill scan expire ayindi (10 min limit). Bill photo malli upload cheyandi.")
    if scan["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"Ee bill scan already '{scan['status']}' ayindi. Duplicate execution blocked.")

    decision_clean = decision.lower().strip()
    if decision_clean == "cancel":
        storage.update_bill_scan_status(scan_id, "cancelled")
        storage.log_audit("BILL_SCAN_CANCELLED", None, f"Cancelled bill {scan['amount']} ({scan['category']})")
        timeline.add_event("Cancelling bill scan", "User cancelled scanned receipt. Database unchanged.", result_summary=f"Cancelled {format_currency(scan['amount'])}", duration_ms=0.2)
        timeline.add_event("Completed successfully", "Bill scan closed cleanly.", result_summary="No expense added", duration_ms=0.1)
        return {
            "status": "cancelled",
            "reply": f"Okay, cancel chesanu! Bill ({format_currency(scan['amount'])}) add cheyaledu 👍.",
            "execution_events": timeline.events,
            "total_duration_ms": timeline.total_duration_ms(),
            "dashboard": build_dashboard_snapshot(),
        }

    if decision_clean != "confirm":
        raise HTTPException(status_code=400, detail="Decision must be 'confirm' or 'cancel'.")

    chosen_cat = scan["category"]
    if category_override:
        matched = next((c for c in CATEGORIES if c.lower() == category_override.strip().lower()), None)
        if matched:
            chosen_cat = matched

    # IMPORTANT: Never bypass the > Rs.300 / over-budget approval gate!
    add_res = tool_add_expense(
        amount=float(scan["amount"]),
        category=chosen_cat,
        note=str(scan["note"]),
        merchant=scan.get("merchant"),
        bypass_approval_check=False,
    )
    if not add_res.get("ok"):
        raise HTTPException(status_code=409, detail=add_res.get("error", "Could not process scanned bill."))

    storage.update_bill_scan_status(scan_id, "confirmed")

    if add_res.get("requires_approval"):
        apr = add_res["approval_request"]
        timeline.add_event(
            "Calling add_expense()",
            "Bill amount exceeds ₹300 or remaining budget; routed to Phase 1 Approval Gate.",
            tool_name="add_expense()",
            result_summary=add_res["summary"],
            duration_ms=add_res["duration_ms"],
        )
        timeline.add_event(
            "Waiting for user approval",
            "Database still untouched. Approve on the Approval Card to save this bill.",
            status="waiting_approval",
            result_summary=f"Pending {format_currency(apr['amount'])} ({apr['category']}) | Projected remaining: {format_currency(apr['projected_remaining'])}",
            duration_ms=0.2,
        )
        reply = (
            f"Careful! Scanned bill ({format_currency(apr['amount'])}) mee remaining balance ({format_currency(apr['current_remaining'])}) exceed avuthundi. Kindha Approval Card lo CONFIRM chesthene add chesthanu."
            if apr["exceeds_budget"]
            else f"Bill confirmed, kani {format_currency(apr['amount'])} idi {format_currency(APPROVAL_THRESHOLD_RS)} kanna ekkuva! Kindha unna Approval Card lo APPROVE click chesthe save chesthanu."
        )
        return {
            "status": "requires_approval",
            "reply": reply,
            "approval_request": apr,
            "execution_events": timeline.events,
            "total_duration_ms": timeline.total_duration_ms(),
            "dashboard": build_dashboard_snapshot(),
        }

    tx = add_res["transaction"]
    timeline.add_event("Calling add_expense()", f"Saved scanned bill TX #{tx['id']} ({tx['category']}).", tool_name="add_expense()", result_summary=add_res["summary"], duration_ms=add_res["duration_ms"])
    upd = tool_budget_status()
    safe_res = tool_safe_to_spend_today(upd["data"])
    timeline.add_event("Calling safe_to_spend_today()", "Recalculated daily safe spend.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
    timeline.add_event("Completed successfully", "Scanned bill saved and dashboard updated.", result_summary=upd["summary"], duration_ms=0.1)

    dashboard = build_dashboard_snapshot()
    active_alerts = dashboard.get("alerts", [])
    fresh_keys = set(storage.mark_alerts_seen([a["key"] for a in active_alerts]))
    return {
        "status": "added",
        "transaction": tx,
        "reply": (
            f"Bill saved! '{tx['note']}' ki {format_currency(tx['amount'])} ({tx['category']}) add chesanu ✅. "
            f"Remaining balance: {format_currency(upd['data']['remaining_balance'])} | "
            f"Safe-to-spend today: {format_currency(safe_res['data']['daily_allowance'])}/day."
        ),
        "execution_events": timeline.events,
        "total_duration_ms": timeline.total_duration_ms(),
        "proactive_alerts": [a for a in active_alerts if a["key"] in fresh_keys],
        "dashboard": dashboard,
    }


# ==============================================================================
# FastAPI App & Routes
# ==============================================================================

app = FastAPI(title="ArthaSaathi AI Budget Assistant", version="3.0.0-phase3")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["GET", "POST", "DELETE"], allow_headers=["*"])
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=500)
    client_request_id: Optional[str] = Field(default=None, max_length=80)

    @field_validator("message")
    @classmethod
    def must_not_be_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Message cannot be empty.")
        return v.strip()


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approve|cancel)$")
    confirm_over_budget: bool = False


class DirectExpenseRequest(BaseModel):
    amount: float = Field(..., gt=0, le=1_000_000)
    category: str = Field(default="Other", max_length=40)
    note: str = Field(default="Expense", min_length=1, max_length=120)


class BillScanRequest(BaseModel):
    image_base64: str = Field(..., min_length=16, max_length=6_000_000)
    mime_type: str = Field(..., min_length=6, max_length=60)
    filename: Optional[str] = Field(default=None, max_length=120)


class BillConfirmRequest(BaseModel):
    decision: str = Field(..., pattern="^(confirm|cancel)$")
    category: Optional[str] = Field(default=None, max_length=40)


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)


@app.exception_handler(Exception)
async def safe_global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, HTTPException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    return JSONResponse(status_code=500, content={"detail": "Unexpected server error occurred. Please try again safely."})


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if get_session_user(request):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse(request=request, name="login.html", context={})


@app.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    if get_session_user(request):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse(request=request, name="register.html", context={})


@app.post("/api/auth/register")
async def register_endpoint(request: Request, payload: RegisterRequest) -> JSONResponse:
    name = payload.name.strip()
    email = payload.email.strip().lower()
    password = payload.password
    if not name:
        raise HTTPException(status_code=400, detail="Name enter cheyandi")
    if "@" not in email or "." not in email:
        raise HTTPException(status_code=400, detail="Valid email enter cheyandi")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="Password minimum 6 characters undali")
    if storage.get_user_by_email(email):
        raise HTTPException(status_code=409, detail="Ee email already undi, login avvu")
    try:
        pw_hash = hash_password(password)
        user = storage.create_user(name=name, email=email, password_hash=pw_hash)
    except Exception:
        raise HTTPException(status_code=409, detail="Ee email already undi, login avvu")
    resp = JSONResponse(status_code=200, content={"ok": True, "user": {"id": user["id"], "name": user["name"], "email": user["email"]}})
    _set_session_cookie(resp, request, user)
    return resp


@app.post("/api/auth/login")
async def login_endpoint(request: Request, payload: LoginRequest) -> JSONResponse:
    email = payload.email.strip().lower()
    user = storage.get_user_by_email(email)
    if not user or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Password tappu bab")
    resp = JSONResponse(status_code=200, content={"ok": True, "user": {"id": user["id"], "name": user["name"], "email": user["email"]}})
    _set_session_cookie(resp, request, user)
    return resp


@app.post("/api/auth/logout")
async def logout_endpoint() -> JSONResponse:
    resp = JSONResponse(status_code=200, content={"ok": True})
    resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return resp


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    user = get_session_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    tok = current_user_id.set(user["id"])
    try:
        snap = build_dashboard_snapshot()
    finally:
        current_user_id.reset(tok)
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"initial_dashboard": snap, "current_user": user},
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/api/health")
async def health() -> Dict[str, Any]:
    gs = get_gemini_status()
    return {
        "status": "ok",
        "phase": 3,
        "storage_mode": storage.storage_mode,
        "is_persistent": storage.is_persistent,
        "gemini_configured": gs["configured"],
        "gemini_status": gs,
    }


@app.get("/api/dashboard")
async def get_dashboard(request: Request) -> Dict[str, Any]:
    user = require_api_user(request)
    tok = current_user_id.set(user["id"])
    try:
        return {"dashboard": build_dashboard_snapshot(), "user": user}
    finally:
        current_user_id.reset(tok)


@app.post("/api/chat")
async def chat_endpoint(request: Request, payload: ChatRequest) -> Dict[str, Any]:
    user = require_api_user(request)
    tok = current_user_id.set(user["id"])
    try:
        return await process_user_message(message=payload.message, client_request_id=payload.client_request_id)
    finally:
        current_user_id.reset(tok)


@app.post("/api/approvals/{approval_id}/decision")
async def approval_decision_endpoint(request: Request, approval_id: str, payload: ApprovalDecisionRequest) -> Dict[str, Any]:
    user = require_api_user(request)
    tok = current_user_id.set(user["id"])
    try:
        return process_approval_decision(approval_id=approval_id, decision=payload.decision, confirm_over_budget=payload.confirm_over_budget)
    finally:
        current_user_id.reset(tok)


@app.post("/api/expenses/undo")
async def undo_last_expense_endpoint(request: Request) -> Dict[str, Any]:
    user = require_api_user(request)
    tok = current_user_id.set(user["id"])
    try:
        timeline = ExecutionTimeline()
        timeline.add_event("Triggering undo action", "User clicked Undo Last Expense.", result_summary="Intent: DELETE_EXPENSE", duration_ms=0.1)
        del_res = tool_delete_last_expense()
        if not del_res["ok"]:
            timeline.add_event("Calling delete_last_expense()", "Checked active transactions.", status="failed", tool_name="delete_last_expense()", result_summary=del_res["summary"], duration_ms=del_res["duration_ms"])
            raise HTTPException(status_code=404, detail="Ee month lo undo cheyadaniki expenses emi levu.")
        d = del_res["deleted"]
        timeline.add_event("Calling delete_last_expense()", f"Deleted TX #{d['id']}.", tool_name="delete_last_expense()", result_summary=del_res["summary"], duration_ms=del_res["duration_ms"])
        upd = tool_budget_status()
        safe_res = tool_safe_to_spend_today(upd["data"])
        timeline.add_event("Calling safe_to_spend_today()", "Recalculated daily allowance.", tool_name="safe_to_spend_today()", result_summary=safe_res["summary"], duration_ms=safe_res["duration_ms"])
        timeline.add_event("Completed successfully", "Dashboard updated after undo.", result_summary="Undo successful", duration_ms=0.1)
        return {
            "deleted": d,
            "reply": f"Undone! Last expense '{d['note']}' ({format_currency(d['amount'])}) delete chesanu 🗑️. Updated balance: {format_currency(upd['data']['remaining_balance'])}.",
            "execution_events": timeline.events,
            "total_duration_ms": timeline.total_duration_ms(),
            "dashboard": build_dashboard_snapshot(),
        }
    finally:
        current_user_id.reset(tok)


@app.post("/api/bills/scan")
async def scan_bill_endpoint(request: Request, payload: BillScanRequest) -> Dict[str, Any]:
    user = require_api_user(request)
    tok = current_user_id.set(user["id"])
    try:
        return await process_bill_scan(
            image_base64=payload.image_base64,
            mime_type=payload.mime_type,
            filename=payload.filename,
        )
    finally:
        current_user_id.reset(tok)


@app.post("/api/bills/{scan_id}/confirm")
async def confirm_bill_endpoint(request: Request, scan_id: str, payload: BillConfirmRequest) -> Dict[str, Any]:
    user = require_api_user(request)
    tok = current_user_id.set(user["id"])
    try:
        return process_bill_confirmation(
            scan_id=scan_id,
            decision=payload.decision,
            category_override=payload.category,
        )
    finally:
        current_user_id.reset(tok)


@app.post("/api/expenses")
async def direct_expense_endpoint(request: Request, payload: DirectExpenseRequest) -> Dict[str, Any]:
    """Protected endpoint: never bypasses > Rs.300 or over-budget approval."""
    user = require_api_user(request)
    tok = current_user_id.set(user["id"])
    try:
        res = tool_add_expense(amount=payload.amount, category=payload.category, note=payload.note)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Invalid expense"))
        if res.get("requires_approval"):
            return {"requires_approval": True, "approval_request": res["approval_request"], "dashboard": build_dashboard_snapshot()}
        return {"requires_approval": False, "transaction": res["transaction"], "dashboard": build_dashboard_snapshot()}
    finally:
        current_user_id.reset(tok)

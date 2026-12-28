from __future__ import annotations

import calendar
import csv
import io
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

app = FastAPI(title="ArthaSaathi AI Agent: Personal Budget & Expense Coach")
templates = Jinja2Templates(directory="templates")

# ---------------------------------------------------------------------------
# In-memory state (No database, no real bank connection)
# ---------------------------------------------------------------------------

CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "Food": [
        "lunch",
        "food",
        "hotel",
        "breakfast",
        "dinner",
        "tiffin",
        "snack",
        "snacks",
        "chai",
        "tea",
        "coffee",
        "canteen",
        "mess",
        "biryani",
        "meal",
        "groceries",
        "restaurant",
        "eat",
        "idli",
        "dosa",
    ],
    "Travel": [
        "bus",
        "auto",
        "petrol",
        "diesel",
        "fuel",
        "train",
        "metro",
        "cab",
        "uber",
        "ola",
        "rapido",
        "ticket",
        "travel",
        "rickshaw",
        "fare",
    ],
    "Shopping": [
        "shirt",
        "shopping",
        "clothes",
        "shoes",
        "jeans",
        "dress",
        "bag",
        "mall",
        "amazon",
        "flipkart",
        "myntra",
        "tshirt",
        "t-shirt",
        "pant",
        "watch",
    ],
}

RESTRICTED_FINANCE_KEYWORDS = [
    "stock",
    "stocks",
    "share market",
    "nifty",
    "sensex",
    "mutual fund",
    "mutual funds",
    "sip",
    "crypto",
    "bitcoin",
    "loan",
    "loans",
    "emi",
    "invest",
    "investment",
    "investments",
    "trading",
    "equity",
    "bond",
    "bonds",
]


def _create_initial_state() -> Dict[str, Any]:
    """Create fresh in-memory sample data for Student."""
    return {
        "user_name": "Student",
        "monthly_budget": 5000.0,
        "category_budgets": {
            "Food": 2000.0,
            "Travel": 1000.0,
            "Shopping": 1000.0,
            "Others": 1000.0,
        },
        "savings_goal": 500.0,
        "already_saved": 200.0,
        "next_expense_id": 8,
        # Preloaded expenses: Food = 420 + 580 + 640 = 1640 used
        "expenses": [
            {
                "id": 1,
                "amount": 420.0,
                "category": "Food",
                "note": "Mess & Tiffin",
                "timestamp": "2026-12-03 09:15",
            },
            {
                "id": 2,
                "amount": 180.0,
                "category": "Travel",
                "note": "Bus pass recharge",
                "timestamp": "2026-12-05 10:30",
            },
            {
                "id": 3,
                "amount": 580.0,
                "category": "Food",
                "note": "Groceries & snacks",
                "timestamp": "2026-12-10 18:45",
            },
            {
                "id": 4,
                "amount": 350.0,
                "category": "Shopping",
                "note": "Notebooks & stationery",
                "timestamp": "2026-12-14 14:20",
            },
            {
                "id": 5,
                "amount": 70.0,
                "category": "Travel",
                "note": "Auto to college",
                "timestamp": "2026-12-18 08:50",
            },
            {
                "id": 6,
                "amount": 150.0,
                "category": "Others",
                "note": "Mobile recharge",
                "timestamp": "2026-12-21 11:10",
            },
            {
                "id": 7,
                "amount": 640.0,
                "category": "Food",
                "note": "Canteen & dinner",
                "timestamp": "2026-12-26 20:05",
            },
        ],
    }


STATE: Dict[str, Any] = _create_initial_state()


def _format_num(value: float) -> Any:
    """Return int if whole number, else rounded to 2 decimals."""
    rounded = round(value, 2)
    if rounded == int(rounded):
        return int(rounded)
    return rounded


# ---------------------------------------------------------------------------
# Deterministic Agent Tools (All calculations in Python code only)
# ---------------------------------------------------------------------------


def budget_status(category: Optional[str] = None) -> Dict[str, Any]:
    """Calculate budget usage, percentage, remaining, and alert for a category or overall."""
    if category and category in STATE["category_budgets"]:
        limit = STATE["category_budgets"][category]
        spent = sum(
            e["amount"] for e in STATE["expenses"] if e["category"] == category
        )
    else:
        category = "Overall"
        limit = STATE["monthly_budget"]
        spent = sum(e["amount"] for e in STATE["expenses"])

    remaining = max(0.0, limit - spent)
    percentage = round((spent / limit) * 100, 1) if limit > 0 else 0.0
    pct_display = int(round(percentage)) if percentage == int(percentage) else percentage

    if percentage >= 100:
        alert = "over limit"
    elif percentage >= 80:
        alert = "near limit"
    else:
        alert = "within budget"

    return {
        "category": category,
        "budget": _format_num(limit),
        "spent": _format_num(spent),
        "remaining": _format_num(remaining),
        "overspent": _format_num(max(0.0, spent - limit)),
        "percentage": pct_display,
        "budget_status": f"{pct_display}% used",
        "alert": alert,
    }


def add_expense(amount: float, category: str, note: str) -> Dict[str, Any]:
    """Add a validated expense to in-memory state and return updated status."""
    if amount <= 0:
        raise ValueError("Expense amount must be greater than zero.")

    valid_category = (
        category if category in STATE["category_budgets"] else "Others"
    )
    clean_note = note.strip() or valid_category

    expense_record = {
        "id": STATE["next_expense_id"],
        "amount": float(amount),
        "category": valid_category,
        "note": clean_note,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    STATE["next_expense_id"] += 1
    STATE["expenses"].append(expense_record)

    status = budget_status(valid_category)
    return {
        "expense": expense_record,
        "status": status,
    }


def savings_progress() -> Dict[str, Any]:
    """Calculate savings goal progress."""
    goal = STATE["savings_goal"]
    saved = STATE["already_saved"]
    remaining = max(0.0, goal - saved)
    percentage = round((saved / goal) * 100, 1) if goal > 0 else 0.0
    pct_display = int(round(percentage)) if percentage == int(percentage) else percentage

    return {
        "savings_goal": _format_num(goal),
        "already_saved": _format_num(saved),
        "remaining_to_save": _format_num(remaining),
        "percentage": pct_display,
    }


def spending_summary(category: Optional[str] = None) -> Dict[str, Any]:
    """Return spending totals and remaining budget for a category or all categories."""
    if category and category in STATE["category_budgets"]:
        cat_expenses = [
            e for e in STATE["expenses"] if e["category"] == category
        ]
        status = budget_status(category)
        return {
            "scope": category,
            "total_spent": status["spent"],
            "budget": status["budget"],
            "remaining": status["remaining"],
            "percentage": status["percentage"],
            "alert": status["alert"],
            "count": len(cat_expenses),
        }

    overall = budget_status(None)
    by_category = {
        cat: budget_status(cat) for cat in STATE["category_budgets"]
    }
    return {
        "scope": "Overall",
        "total_spent": overall["spent"],
        "budget": overall["budget"],
        "remaining": overall["remaining"],
        "percentage": overall["percentage"],
        "alert": overall["alert"],
        "count": len(STATE["expenses"]),
        "categories": by_category,
    }


def undo_last_expense() -> Optional[Dict[str, Any]]:
    """Remove the most recently added expense if available."""
    if not STATE["expenses"]:
        return None
    removed = STATE["expenses"].pop()
    return removed


def get_dashboard_snapshot() -> Dict[str, Any]:
    """Build complete dashboard payload computed in Python."""
    overall = budget_status(None)
    now = datetime.now()
    days_in_month = calendar.monthrange(now.year, now.month)[1]
    days_remaining = max(1, days_in_month - now.day + 1)
    safe_to_spend_today = round(overall["remaining"] / days_remaining, 2)

    categories = [
        budget_status(cat) for cat in STATE["category_budgets"]
    ]
    savings = savings_progress()
    recent = [
        {
            "id": e["id"],
            "amount": _format_num(e["amount"]),
            "category": e["category"],
            "note": e["note"],
            "timestamp": e["timestamp"],
        }
        for e in reversed(STATE["expenses"])
    ]

    return {
        "user_name": STATE["user_name"],
        "monthly_budget": overall["budget"],
        "total_spent": overall["spent"],
        "remaining_budget": overall["remaining"],
        "overall_percentage": overall["percentage"],
        "safe_to_spend_today": _format_num(safe_to_spend_today),
        "days_remaining": days_remaining,
        "categories": categories,
        "savings": savings,
        "recent_expenses": recent,
    }


# ---------------------------------------------------------------------------
# Natural Language Parsing & Coach Suggestions
# ---------------------------------------------------------------------------


def _detect_category(text: str) -> str:
    lower = text.lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        for kw in keywords:
            if re.search(rf"\b{re.escape(kw)}\b", lower):
                return category
    return "Others"


def _extract_amount(text: str) -> Optional[float]:
    # Match numbers like 120, 120.50, ₹120, Rs.120
    matches = re.findall(r"(?<!\w)(\d+(?:\.\d{1,2})?)(?!\w)", text)
    if not matches:
        return None
    try:
        val = float(matches[0])
        return val if val > 0 else None
    except ValueError:
        return None


def _build_note(text: str, category: str) -> str:
    lower = text.lower()
    for kw in CATEGORY_KEYWORDS.get(category, []):
        if re.search(rf"\b{re.escape(kw)}\b", lower):
            return kw.capitalize()

    # Fallback: strip numbers and common filler words
    cleaned = re.sub(r"\d+(?:\.\d{1,2})?", "", text)
    cleaned = re.sub(
        r"\b(spent|on|for|ki|lo|kharchu|chesa|paid|rs|inr|rupees|bought)\b",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = " ".join(cleaned.split()).strip(" -.,!?")
    return cleaned.capitalize() if cleaned else category


def _build_suggestion(category: str, alert: str) -> str:
    if alert == "over limit":
        if category == "Food":
            return "Food budget daatindi! Repu intlo tinu and extra snacks avoid chey."
        return f"{category} budget limit daatindi. Ee week {category.lower()} kharchu tagginchandi."
    if alert == "near limit":
        if category == "Food":
            return "Food budget daggaraga undi, repu intlo tinu"
        if category == "Travel":
            return "Travel budget daggaraga undi, bus or walking prefer chey."
        if category == "Shopping":
            return "Shopping budget daggaraga undi, non-urgent items next month ki pettu."
        return f"{category} budget daggaraga undi, koncham jagrattaga kharchu chey."
    return f"{category} budget control lo undi. Keep tracking!"


def _is_question(text: str) -> bool:
    lower = text.lower()
    question_signals = [
        "?",
        "entha",
        "how much",
        "summary",
        "status",
        "remaining",
        "left",
        "total",
        "savings",
        "goal",
        "cheppu",
        "budget",
    ]
    return any(sig in lower for sig in question_signals)


def _is_undo(text: str) -> bool:
    lower = text.lower().strip()
    undo_phrases = [
        "undo",
        "last expense delete",
        "delete last",
        "remove last",
        "cancel last",
        "last entry delete",
        "delete chey",
    ]
    return any(phrase in lower for phrase in undo_phrases)


def _is_restricted_finance(text: str) -> bool:
    lower = text.lower()
    return any(
        re.search(rf"\b{re.escape(kw)}\b", lower)
        for kw in RESTRICTED_FINANCE_KEYWORDS
    )


def _looks_like_expense_attempt(text: str) -> bool:
    lower = text.lower()
    expense_words = [
        "spent",
        "spend",
        "kharchu",
        "paid",
        "bought",
        "cost",
        "bill",
        "add",
    ]
    if any(w in lower for w in expense_words):
        return True
    for keywords in CATEGORY_KEYWORDS.values():
        if any(re.search(rf"\b{re.escape(kw)}\b", lower) for kw in keywords):
            return True
    return False


# ---------------------------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------------------------


class ChatRequest(BaseModel):
    message: str


class ConfirmExpenseRequest(BaseModel):
    action: str  # "confirm" or "cancel"
    amount: float
    category: str
    note: str


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/api/dashboard")
async def api_dashboard() -> Dict[str, Any]:
    return get_dashboard_snapshot()


@app.post("/api/chat")
async def api_chat(payload: ChatRequest) -> Dict[str, Any]:
    text = payload.message.strip()
    if not text:
        return {
            "type": "clarification",
            "reply": "Please type an expense (e.g., 'Spent 120 on lunch') or ask a budget question.",
            "agent_result": {
                "status": "awaiting_input",
                "suggestion": "Try: 'Spent 120 on lunch' or 'Ee month food ki entha kharchu chesa?'",
            },
            "dashboard": get_dashboard_snapshot(),
        }

    # 1. Safety guardrail: No stocks, loans, or investments
    if _is_restricted_finance(text):
        return {
            "type": "message",
            "reply": (
                "I'm ArthaSaathi, your personal budget and expense coach. "
                "I cannot recommend stocks, loans, or investments, but I can help you track expenses, "
                "check category budgets, and monitor your savings goal!"
            ),
            "agent_result": {
                "status": "restricted_topic",
                "suggestion": "Ask about your Food, Travel, Shopping, Others budget or Savings goal.",
            },
            "dashboard": get_dashboard_snapshot(),
        }

    # 2. Undo last expense
    if _is_undo(text):
        removed = undo_last_expense()
        if not removed:
            return {
                "type": "message",
                "reply": "There are no expenses to undo right now.",
                "agent_result": {
                    "action": "undo",
                    "status": "no_expenses",
                    "suggestion": "Add an expense first to track your spending.",
                },
                "dashboard": get_dashboard_snapshot(),
            }

        cat = removed["category"]
        amt = _format_num(removed["amount"])
        status = budget_status(cat)
        return {
            "type": "message",
            "reply": (
                f"Removed your last expense: ₹{amt} for {cat} ({removed['note']}). "
                f"{cat} is now at ₹{status['spent']} / ₹{status['budget']} ({status['budget_status']})."
            ),
            "agent_result": {
                "action": "undo",
                "removed_expense": amt,
                "category": cat,
                "budget_status": status["budget_status"],
                "alert": status["alert"],
                "suggestion": _build_suggestion(cat, status["alert"]),
            },
            "dashboard": get_dashboard_snapshot(),
        }

    # 3. Greeting
    if text.lower() in {"hi", "hello", "hey", "namaste", "help"}:
        return {
            "type": "message",
            "reply": (
                "Namaste Student! I'm ArthaSaathi, your Personal Budget & Expense Coach. "
                "Tell me what you spent (like 'Spent 120 on lunch' or '50 bus'), "
                "ask 'Ee month food ki entha kharchu chesa?', or say 'undo' to remove the last expense."
            ),
            "agent_result": {
                "status": "ready",
                "suggestion": "Try: 'Spent 120 on lunch'",
            },
            "dashboard": get_dashboard_snapshot(),
        }

    amount = _extract_amount(text)
    lower = text.lower()

    # 4. Spending / Budget / Savings questions (when no expense amount is being logged)
    if _is_question(text) and amount is None:
        if any(w in lower for w in ["saving", "savings", "save", "goal"]):
            sav = savings_progress()
            return {
                "type": "message",
                "reply": (
                    f"Savings Goal Progress: You have saved ₹{sav['already_saved']} out of "
                    f"₹{sav['savings_goal']} ({sav['percentage']}%). "
                    f"Only ₹{sav['remaining_to_save']} more to reach your goal!"
                ),
                "agent_result": {
                    "tool": "savings_progress",
                    **sav,
                    "suggestion": "Keep small daily expenses in check to hit your ₹500 goal!",
                },
                "dashboard": get_dashboard_snapshot(),
            }

        detected_cat = _detect_category(text)
        # Check if user explicitly mentioned "others" or a known category
        if detected_cat != "Others" or "other" in lower:
            summary = spending_summary(detected_cat)
            return {
                "type": "message",
                "reply": (
                    f"This month, you spent ₹{summary['total_spent']} on {detected_cat} "
                    f"out of your ₹{summary['budget']} budget ({summary['percentage']}% used). "
                    f"Remaining {detected_cat} budget: ₹{summary['remaining']}."
                ),
                "agent_result": {
                    "tool": "spending_summary",
                    "category": detected_cat,
                    "spent": summary["total_spent"],
                    "budget_status": f"{summary['percentage']}% used",
                    "alert": summary["alert"],
                    "suggestion": _build_suggestion(detected_cat, summary["alert"]),
                },
                "dashboard": get_dashboard_snapshot(),
            }

        # Overall spending summary
        summary = spending_summary(None)
        return {
            "type": "message",
            "reply": (
                f"Total spent this month: ₹{summary['total_spent']} out of ₹{summary['budget']} "
                f"({summary['percentage']}% used). Remaining monthly budget: ₹{summary['remaining']}."
            ),
            "agent_result": {
                "tool": "spending_summary",
                "category": "Overall",
                "spent": summary["total_spent"],
                "budget_status": f"{summary['percentage']}% used",
                "alert": summary["alert"],
                "suggestion": _build_suggestion("Overall", summary["alert"]),
            },
            "dashboard": get_dashboard_snapshot(),
        }

    # 5. Expense detection -> requires user approval card before adding
    if amount is not None:
        category = _detect_category(text)
        note = _build_note(text, category)
        amt_display = _format_num(amount)
        return {
            "type": "approval_required",
            "reply": f"Please confirm adding ₹{amt_display} to {category} ({note}).",
            "pending_expense": {
                "amount": amt_display,
                "category": category,
                "note": note,
            },
            "agent_result": {
                "expense": amt_display,
                "category": category,
                "note": note,
                "status": "awaiting_confirmation",
            },
            "dashboard": get_dashboard_snapshot(),
        }

    # 6. Missing amount on expense-like input or unclear input
    if _looks_like_expense_attempt(text):
        category = _detect_category(text)
        return {
            "type": "clarification",
            "reply": (
                f"I noticed {category} in your message, but the amount is missing. "
                f"How much did you spend? (For example: 'Spent 120 on lunch')"
            ),
            "agent_result": {
                "status": "missing_amount",
                "detected_category": category,
                "suggestion": "Reply with the amount, e.g. '120 lunch'.",
            },
            "dashboard": get_dashboard_snapshot(),
        }

    return {
        "type": "clarification",
        "reply": (
            "I didn't quite catch that. You can log an expense like 'Spent 120 on lunch' or '50 bus', "
            "ask 'Ee month food ki entha kharchu chesa?', or type 'undo' to remove the last expense."
        ),
        "agent_result": {
            "status": "unclear_input",
            "suggestion": "Try: 'Spent 120 on lunch' or 'How much did I spend on food?'",
        },
        "dashboard": get_dashboard_snapshot(),
    }


@app.post("/api/confirm")
async def api_confirm(payload: ConfirmExpenseRequest) -> Dict[str, Any]:
    if payload.action.lower() != "confirm":
        return {
            "type": "message",
            "reply": "Expense cancelled. Nothing was added to your budget.",
            "agent_result": {
                "status": "cancelled",
                "suggestion": "You can type another expense anytime.",
            },
            "dashboard": get_dashboard_snapshot(),
        }

    if payload.amount <= 0:
        return {
            "type": "clarification",
            "reply": "Amount must be greater than zero. Please try again with a valid amount.",
            "agent_result": {"status": "invalid_amount"},
            "dashboard": get_dashboard_snapshot(),
        }

    result = add_expense(payload.amount, payload.category, payload.note)
    status = result["status"]
    amt_display = _format_num(payload.amount)
    suggestion = _build_suggestion(status["category"], status["alert"])

    alert_line = ""
    if status["percentage"] >= 100:
        alert_line = f" Alert: {status['category']} budget is OVER LIMIT ({status['budget_status']})!"
    elif status["percentage"] >= 80:
        alert_line = f" Alert: {status['category']} budget is NEAR LIMIT ({status['budget_status']})!"

    reply = (
        f"Added ₹{amt_display} to {status['category']} ({result['expense']['note']}). "
        f"{status['category']} total: ₹{status['spent']} / ₹{status['budget']} ({status['budget_status']}). "
        f"Remaining {status['category']} budget: ₹{status['remaining']}.{alert_line}"
    )

    agent_result = {
        "expense": amt_display,
        "category": status["category"],
        "budget_status": status["budget_status"],
        "alert": status["alert"],
        "suggestion": suggestion,
    }

    return {
        "type": "message",
        "reply": reply,
        "agent_result": agent_result,
        "dashboard": get_dashboard_snapshot(),
    }


@app.post("/api/reset")
async def api_reset() -> Dict[str, Any]:
    """Reset in-memory sample data to initial state."""
    global STATE
    STATE = _create_initial_state()
    return {
        "status": "reset",
        "dashboard": get_dashboard_snapshot(),
    }


@app.get("/api/report.csv")
async def api_report_csv() -> Response:
    """Download monthly expenses report as CSV (Date, Note, Category, Amount)."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Date", "Note", "Category", "Amount"])
    for exp in STATE["expenses"]:
        writer.writerow([
            exp["timestamp"],
            exp["note"],
            exp["category"],
            _format_num(exp["amount"]),
        ])

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="arthasaathi_monthly_report.csv"'
        },
    )

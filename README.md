# ArthaSaathi AI Agent: Personal Budget & Expense Coach

A lightweight, deterministic personal budget & expense coach prototype built with **FastAPI** and a responsive single-page **HTML/CSS/JS** frontend.

## Features
- **In-Memory Sample Data**: Preloaded for `Student` with a ₹5,000 monthly budget (`Food: ₹2,000`, `Travel: ₹1,000`, `Shopping: ₹1,000`, `Others: ₹1,000`) and a ₹500 savings goal (₹200 already saved).
- **Deterministic Python Agent Tools**: All calculations run in Python (`add_expense`, `budget_status`, `savings_progress`, `spending_summary`).
- **Natural Language Chat (English & Telugu-English)**:
  - Log expenses: `"Spent 120 on lunch"`, `"Lunch ki 120 kharchu chesa"`, `"50 bus"`
  - Approval card (`Confirm` / `Cancel`) before saving any expense
  - Spending queries: `"Ee month food ki entha kharchu chesa?"`
  - Undo support: `"undo"` or `"last expense delete chey"`
  - Safe follow-ups for unclear or missing-amount inputs
  - Guardrails against stock, loan, or investment recommendations
- **Live Dashboard & Agent Result Panel**: Updates automatically without page refresh, highlighting categories at 80%+ usage.

## Run Locally

```bash
pip install -r requirements.txt
uvicorn main:app --reload
```

Then open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.

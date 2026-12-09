"""SpendSmart AI v2 - income + expenses, auto-categories, weekly/monthly reports, AI budgeting tips.
Run: python -m streamlit run app.py
Works with ANTHROPIC_API_KEY (Claude tool use) or offline with rule-based fallback.
"""
import os, re, json, random, sqlite3, calendar
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st

DB = "spendsmart.db"
MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")
CATS = ["Food", "Transport", "Shopping", "Bills", "Entertainment", "Health", "Other"]
BUDGETS = {}
SYSTEM = (
    "You are SpendSmart, a friendly personal finance assistant. Use tools: add_transaction to record "
    "income or expenses (pick the best category from " + str(CATS) + "), get_report for weekly/monthly "
    "totals, get_insights for budgeting advice. For advice questions, call get_insights and explain the "
    "findings in simple words with 2-3 concrete suggestions. Ask if the amount is missing. Be brief."
)


# ---------- database ----------
def db():
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE IF NOT EXISTS txns(id INTEGER PRIMARY KEY, ts TEXT, kind TEXT, "
              "amount REAL, category TEXT, note TEXT)")
    return c


def add_txn(kind, amount, category="Other", note="", ts=None):
    kind = "income" if kind == "income" else "expense"
    if kind == "income":
        category = "Income"
    ts = ts or datetime.now().isoformat(timespec="seconds")
    with db() as c:
        c.execute("INSERT INTO txns(ts,kind,amount,category,note) VALUES(?,?,?,?,?)",
                  (ts, kind, float(amount), category, note))
    return {"status": "saved", "kind": kind, "amount": amount, "category": category, "note": note}


def bounds(period, prev=False):
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    end = today + timedelta(days=1)
    start = {"today": today, "week": today - timedelta(days=6),
             "month": today.replace(day=1)}.get(period, datetime(2000, 1, 1))
    if prev:
        if period == "month":
            end, start = start, (start - timedelta(days=1)).replace(day=1)
        else:
            end, start = start, start - (end - start)
    return start.isoformat(), end.isoformat()


def report(period="month", category=None, prev=False):
    s, e = bounds(period, prev)
    q, p = "SELECT kind,category,SUM(amount) FROM txns WHERE ts>=? AND ts<? ", [s, e]
    if category:
        q += "AND category=? "
        p.append(category)
    with db() as c:
        rows = c.execute(q + "GROUP BY kind,category", p).fetchall()
    income = sum(r[2] for r in rows if r[0] == "income")
    by = {r[1]: round(r[2]) for r in rows if r[0] == "expense"}
    spent = sum(by.values())
    return {"period": period, "income": round(income), "expense": spent,
            "savings": round(income - spent), "by_category": by}


def advice():
    m, w, pw = report("month"), report("week"), report("week", prev=True)
    if m["expense"] == 0:
        return ["No expenses logged this month yet. Add a few to get suggestions."]
    now = datetime.now()
    days = calendar.monthrange(now.year, now.month)[1]
    proj = m["expense"] / now.day * days
    tips = [f"At this pace you will spend about {proj:.0f} this month."]
    if m["income"]:
        rate = m["savings"] / m["income"]
        tips.append(f"You have saved {rate:.0%} of your income so far."
                    + ("" if rate >= 0.2 else " Aim for at least 20%."))
        if proj > m["income"]:
            tips.append("Projected spending is higher than your income. Cut non-essential spending.")
    top, amt = max(m["by_category"].items(), key=lambda x: x[1])
    tips.append(f"Your biggest category is {top} ({amt / m['expense']:.0%} of spending). Look here first.")
    for c, s in m["by_category"].items():
        b = BUDGETS.get(c)
        if b and s > b:
            tips.append(f"Over budget on {c} by {s - b:.0f}. Pause spending there.")
        elif b and s > 0.8 * b:
            tips.append(f"{c} is at {s / b:.0%} of its budget. Slow down.")
    if pw["expense"] and w["expense"] > 1.2 * pw["expense"]:
        tips.append(f"This week's spending is up {w['expense'] / pw['expense'] - 1:.0%} vs last week.")
    return tips


def load_df():
    with db() as c:
        return pd.read_sql("SELECT * FROM txns ORDER BY ts DESC", c)


def seed():
    items = [("Food", "lunch", 120, 300), ("Food", "snacks", 40, 150), ("Transport", "auto", 50, 200),
             ("Shopping", "clothes", 400, 1500), ("Entertainment", "movie", 200, 500),
             ("Bills", "mobile recharge", 199, 399)]
    for d in range(25):
        ts = (datetime.now() - timedelta(days=d)).isoformat(timespec="seconds")
        for cat, note, lo, hi in random.sample(items, 2):
            add_txn("expense", random.randint(lo, hi), cat, note, ts)
    add_txn("income", 15000, note="allowance", ts=(datetime.now() - timedelta(days=20)).isoformat(timespec="seconds"))


# ---------- LLM with tool use ----------
TOOLS = [
    {"name": "add_transaction", "description": "Record one income or expense.",
     "input_schema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["income", "expense"]}, "amount": {"type": "number"},
         "category": {"type": "string", "enum": CATS}, "note": {"type": "string"}},
         "required": ["kind", "amount"]}},
    {"name": "get_report", "description": "Income, spending and savings for a period, optionally one category.",
     "input_schema": {"type": "object", "properties": {
         "period": {"type": "string", "enum": ["today", "week", "month", "all"]},
         "category": {"type": "string", "enum": CATS}}, "required": ["period"]}},
    {"name": "get_insights", "description": "Budgeting findings for the user's current month.",
     "input_schema": {"type": "object", "properties": {}}},
]


def run_tool(name, args):
    if name == "add_transaction":
        return add_txn(**args)
    if name == "get_report":
        return report(**args)
    return {"insights": advice()}


def llm_reply(history):
    from anthropic import Anthropic
    client = Anthropic()
    msgs = [{"role": m["role"], "content": m["content"]} for m in history]
    while True:
        r = client.messages.create(model=MODEL, max_tokens=1000, system=SYSTEM,
                                   tools=TOOLS, messages=msgs)
        if r.stop_reason != "tool_use":
            return "".join(b.text for b in r.content if b.type == "text")
        msgs.append({"role": "assistant", "content": r.content})
        out = [{"type": "tool_result", "tool_use_id": b.id,
                "content": json.dumps(run_tool(b.name, b.input))}
               for b in r.content if b.type == "tool_use"]
        msgs.append({"role": "user", "content": out})


# ---------- offline fallback ----------
KEYWORDS = {"Food": "lunch dinner breakfast snack food coffee tea pizza hotel restaurant biryani",
            "Transport": "bus auto cab uber fuel petrol metro", "Shopping": "shirt shoes clothes shopping amazon",
            "Bills": "bill recharge rent wifi", "Entertainment": "movie game netflix concert",
            "Health": "medicine doctor pharmacy"}


def guess_cat(text):
    t = text.lower()
    for c in CATS[:-1]:
        if c.lower() in t:
            return c
    return next((c for c, w in KEYWORDS.items() if any(k in t for k in w.split())), "Other")


def rule_reply(text):
    t = text.lower()
    num = re.search(r"(\d+(?:\.\d+)?)", t)
    period = "today" if "today" in t else "week" if "week" in t else "all" if re.search(r"\ball\b", t) else "month"
    if re.search(r"advice|suggest|tip|improve|habit|save money", t):
        return "\n".join("- " + x for x in advice())
    if re.search(r"report|summary|how much|total|balance", t):
        cat = guess_cat(t)
        r = report(period, cat if cat != "Other" else None)
        return (f"{period.title()}: income {r['income']}, spent {r['expense']}, saved {r['savings']}. "
                f"By category: {r['by_category']}")
    if num and re.search(r"received|got|earned|salary|income|allowance|credited", t):
        add_txn("income", float(num.group(1)), "Income", text)
        return f"Income of {num.group(1)} recorded."
    if num and re.search(r"spent|paid|bought|\bgave\b", t):
        cat = guess_cat(t)
        add_txn("expense", float(num.group(1)), cat, text)
        return f"Logged {num.group(1)} under {cat}."
    return "Try: 'spent 250 on lunch', 'got 5000 salary', 'weekly report', or 'give me budgeting advice'."


# ---------- UI ----------
st.set_page_config(page_title="SpendSmart AI", page_icon="💸", layout="wide")
st.title("💸 SpendSmart AI")
use_llm = bool(os.getenv("ANTHROPIC_API_KEY"))
st.caption("Mode: Claude tool use" if use_llm else "Mode: offline rules (set ANTHROPIC_API_KEY for full AI)")


def logged_today():
    today = datetime.now().strftime("%Y-%m-%d")
    with db() as c:
        return c.execute("SELECT COUNT(*) FROM txns WHERE ts LIKE ?", (today + "%",)).fetchone()[0]


n_today = logged_today()
if n_today:
    st.success(f"Today's entries logged: {n_today}. Nice work!")
else:
    st.warning("You haven't logged today's expenses yet!")
    if st.button("I spent nothing today"):
        add_txn("expense", 0, "Other", "no spending today")
        st.rerun()

with st.sidebar:
    st.header("Monthly budgets")
    for c in CATS[:5]:
        BUDGETS[c] = st.number_input(c, 0, 100000, 3000 if c == "Food" else 2000, 100)
    if st.button("Load sample data"):
        seed()
        st.rerun()

chat_col, dash_col = st.columns(2)

with chat_col:
    st.subheader("Chat")
    st.session_state.setdefault("history", [])
    for m in st.session_state.history:
        st.chat_message(m["role"]).write(m["content"])
    if prompt := st.chat_input("e.g. got 5000 salary / paid 500 for hotel / weekly report"):
        st.session_state.history.append({"role": "user", "content": prompt})
        try:
            reply = llm_reply(st.session_state.history) if use_llm else rule_reply(prompt)
        except Exception as e:
            reply = f"LLM error ({e}). Fallback: {rule_reply(prompt)}"
        st.session_state.history.append({"role": "assistant", "content": reply})
        st.rerun()

with dash_col:
    st.subheader("Dashboard")
    df = load_df()
    if df.empty:
        st.info("No data yet. Chat one in or load sample data from the sidebar.")
    else:
        m = report("month")
        a, b, c = st.columns(3)
        a.metric("Income (month)", m["income"])
        b.metric("Spent (month)", m["expense"])
        c.metric("Saved", m["savings"])
        tabs = st.tabs(["Weekly report", "Monthly report"])
        for tab, period in zip(tabs, ["week", "month"]):
            with tab:
                r = report(period)
                st.write(f"Income {r['income']} | Spent {r['expense']} | Saved {r['savings']}")
                if r["by_category"]:
                    st.bar_chart(pd.Series(r["by_category"], name="spent"))
                    st.table(pd.Series(r["by_category"], name="Total spent"))
        st.subheader("AI budgeting suggestions")
        for tip in advice():
            st.info(tip)
        for cat, spent in m["by_category"].items():
            if BUDGETS.get(cat) and spent > BUDGETS[cat]:
                st.error(f"Over budget on {cat}: {spent} / {BUDGETS[cat]}")
        daily = df[df.kind == "expense"].assign(day=lambda d: d.ts.str[:10]).groupby("day").amount.sum()
        st.caption("Daily spending")
        st.line_chart(daily)
        st.dataframe(df[["ts", "kind", "amount", "category", "note"]].head(10), use_container_width=True)

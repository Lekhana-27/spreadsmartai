"""SpendSmart daily reminder: shows a popup every day, saying whether today's expenses are logged."""
import os, sqlite3, ctypes
from datetime import datetime

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spendsmart.db")
today = datetime.now().strftime("%Y-%m-%d")

try:
    n = sqlite3.connect(DB).execute(
        "SELECT COUNT(*) FROM txns WHERE ts LIKE ?", (today + "%",)).fetchone()[0]
except Exception:
    n = 0

if n:
    msg = f"Great job! You have logged {n} entries today. Keep it up."
else:
    msg = "You haven't logged today's expenses yet. Open SpendSmart and add them now."

# 0x40 = info icon, 0x1000 = keep the popup on top
ctypes.windll.user32.MessageBoxW(0, msg, "SpendSmart Reminder", 0x40 | 0x1000)

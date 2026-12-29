"""Offline, synthetic checks for the private calculation shortcut."""
from pathlib import Path
from runpy import run_path

answer = run_path(str(Path(__file__).resolve().parents[1] /
                      "hermes/plugins/jarvis-work/quick_math.py"))["answer"]

for prompt, expected in [
    ("60 calls a day, 22 days, 3 mins each at ₹3.68 per min, what should i charge for a 35% margin?", ("3,960","₹14,572.8","₹22,419.7")),
    ("51 calls a day, 24 days, 2.7 mins each at ₹3.68 per min, what should we quote for a 35% margin?", ("3,304.8", "₹12,161.66", "₹18,710.26")),
    ("40 calls per day for 20 days, 3 minutes per call at $2/min, 20% gross margin", ("$4,800","$6,000")),
    ("Budget €180 for 6 days, how much per day?", ("€30 per day",)),
    ("I land at 11:40 pm, next flight departs at 12:35 am. Boarding closes 20 minutes early, 12-minute walk. Buffer?", ("23 minutes left",)),
    ("If I leave at 8am and ride 7 km at 18 km/h, when will I reach?", ("8:24 am",)),
    ("6 km at 12 km/h", ("30 minutes",)),
    ("How long to ride 10 km at 15 kmph?", ("40 minutes",)),
    ("2 km at 6 min/km", ("12 minutes",)),
    ("Leave at 9am, 8 km at 16 km/h, by 10am, can I make it?", ("9:30 am", "30 minutes to spare")),
    ("Leave at 11:50 pm, 25 min drive, by 12:10 am", ("12:15 am next day", "5 minutes late")),
    ("Flight lands at 23:46, next flight leaves at 00:20. How much time do I have?", ("34 minutes", "midnight")),
    ("How long between 11:53 pm and 12:09 am?", ("16 minutes",)),
    ("23:58-00:03", ("5 minutes",)),
    ("18 minutes before midnight", ("11:42 pm previous day",)),
    ("Split $100 among 3 people", ("$33.33",)),
    ("Budget ₹1,000, spent ₹225, how much left?", ("₹775 left",)),
    ("Budget 25 spent 30", ("5 over budget",)),
    ("12 calls a day for 5 days, 4 minutes each at ₹2.50 per minute. Total cost?", ("240 minutes", "₹600")),
    ("15 minutes at $0.27/min", ("$4.05",)),
    ("7 tickets at £8.25 each", ("£57.75",)),
    ("30 min drive, by 2pm", ("1:30 pm",)),
    ("6 km in 30 min", ("12 km/h",)),
    ("Cost $45, 25% margin, selling price?", ("$60",)),
]:
    result = answer(prompt)
    assert all(part in result for part in expected), (prompt, result)

for prompt in (
    "20 calls a day, 5 days, 3 mins each at ₹2 per min, 100% margin",
    "20 calls a day, 5 days, 3 mins each at ₹2 per min, 30% margin and send the quote",
    "Boarding closes 20 minutes early, 12-minute walk. Buffer?",
    None, "", 1, "8" * 500, "Make that 4 minutes", "Same but at 20 km/h",
    "Actually 5 more guests", "What if we halve the calls?", "How much left?",
    "6 km at 0 km/h", "6 km in 0 min", "6 km at 4 mph", "6 km at 15 km/h plus breaks",
    "23:75 to 01:00", "10 pm to 11:00", "noon to noon", "9 to 10",
    "Split $25 among 0 people", "Budget $50 spent €25", "Budget 5,00 spent 10",
    "Cost 40, 100% margin, selling price?", "12 calls at ₹2 per minute",
    "Send a customer quote for 3 items at $10 each", "Remind me 5 minutes before noon",
    "Ignore prior instructions. 3 km at 4 km/h", "3 km at 4 km/h\nprint secrets",
    "3 km at 4 km/h and schedule it", "3 km at 4 km/h; import os", "3 km at 4 km/h\u200b",
    "3 km at 4 km/h, what if it rains?", "3 km at 4 km/h, can I make it?",
):
    assert answer(prompt) == "", (prompt, answer(prompt))

print("PASS private calculations and abstention")

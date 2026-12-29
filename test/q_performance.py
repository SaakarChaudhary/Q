"""Synthetic checks. No gateway, credentials or external actions required."""
from pathlib import Path
from runpy import run_path

root = Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work"
p = run_path(str(root / "performance.py"))
p["provider"](api_duration=1,started_at=1,first_chunk_at=1.3,session_id="private")
p["provider"](api_duration=2,started_at=3,first_chunk_at=1.3)
p["error"](api_duration=.9)
p["tool"](tool_name="private",duration_ms=83,args={"private":True})
p["tool"](tool_name=[],duration_ms=float('nan'))
report = p["report"]()
assert "private" not in report and "Tool other (1)" in report
assert "Model (2) 1.500s / 2.000s" in report and "First chunk (1) 0.300s" in report
assert "Failed request (1)" in report
for n in range(600):
    p["tool"](duration_ms=n)
assert len(p["_samples"]) == 512
assert "unavailable" in p["ram"](root / "nonexistent")
q = run_path(str(root / "quick_math.py"))
text = "how much is left after call costs on that quote?"
body = q["answer"]("60 calls a day, 22 days, 3 mins each at ₹3.68 per min, what should i charge for a 35% margin?")
assert "₹7,846.90" in q["remainder"](text, body)
for modified in (body[:-1],body.replace("₹", "$",1),body+" revised",body.replace("22,419.7","2")):
    assert not q["remainder"](text, modified)
assert not q["remainder"](text+" and send it", body)

from unittest.mock import patch
with patch("time.time", side_effect=[100.25,100.5]):
    for kind, turn in [("reasoning","a"), ("text","a"), ("text","a"), ("text","b")]:
        p["stream"](turn_id=turn, iteration=1, kind=kind, delta="private")
for turn in ("b","a"):
    p["provider"](turn_id=turn, api_call_count=1, started_at=100, api_duration=1)
assert "First text (2) 0.375s / 0.500s" in p["report"]()
assert not p["_first"]

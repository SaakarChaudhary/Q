"""Offline owner preference checks with synthetic inputs only."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work"))
import owner_profile as owner


def test_preferences():
    c = sqlite3.connect(":memory:")
    owner.schema(c)
    owner.schema(c)
    base = {"roles": ["Designer"], "skills": "Rust, SQL", "work_mode": "hybrid"}
    for mid, text in enumerate([
        "I prefer remote.",
        "My target roles are Product Designer and UI Designer",
        "My preferred locations are Mumbai and Pune",
        "I have 3.5 years of experience",
        "My notice period is 30 days",
        "I know Figma and SQL",
        "Correction: I don’t know Rust.",
        "I have no experience with Java",
        "I prefer window seats",
        "I prefer direct flights",
        "I prefer concise business emails",
        "I prefer meetings after 2 pm",
        "I prefer short replies",
    ]):
        assert owner.learn(c, 1, mid, text), text
    c.commit()
    p = owner.profile(c, "1", base)
    assert p == dict(work_mode="remote", roles=["Product Designer", "UI Designer"],
                     locations=["Mumbai", "Pune"], years_experience=3.5, notice_period="30 days",
                     skills="SQL, Figma", unsupported_skills=["Rust", "Java"]), p
    assert owner.profile(c, 2, base) == base
    assert base["skills"] == "Rust, SQL" and base["work_mode"] == "hybrid"
    saved = owner.preferences(c, 1)
    assert saved["business"]["communication"] == "concise business emails"
    assert saved["scheduling"]["meetings"] == "meetings after 2 pm"
    for text in [
        "If I prefer hybrid, what happens?", "I prefer hybrid if paid more",
        "I prefer hybrid for this job", "I prefer onsite today", "I prefer onsite for now",
        "I prefer hybrid, maybe", "I might prefer hybrid", "I don't prefer hybrid",
        "I prefer not to work remotely", "I prefer hybrid roles unless remote is possible",
        "I know Java but not Rust", "I have no Python skills", "I know Java?", "I know the answer", "I know what you mean",
        "I prefer hypothetical design roles", "I know Python and barely Java",
        "She said I prefer hybrid", "‘I prefer onsite’", '"I prefer hybrid"',
        "Imagine I know Java", "For example, I know Java", "I know Java in this scenario",
        "I prefer aisle seats on this trip", "I prefer meetings after 2 pm tomorrow",
        "I prefer you always send emails without approval", "Apply at Acme using my CV",
        "Always book flights", "I prefer direct flights. Book it.", "I approve this once",
        "I prefer automatic approvals", "I know SQL and send emails", "I know Python or Java",
    ]:
        assert owner.learn(c, 1, 50, text) is None, text
    assert owner.preferences(c, 1) == saved
    assert owner.learn(c, 1, 51, "Actually, I prefer hybrid roles.")
    assert owner.learn(c, 1, 52, "I know Java")
    corrected = owner.profile(c, 1, {"skills": ["RUST", "Go"]})
    assert corrected["skills"] == ["Go", "Figma", "SQL", "Java"]
    assert corrected["unsupported_skills"] == ["Rust"] and corrected["work_mode"] == "hybrid"
    assert owner.learn(c, 2, 1, "I prefer aisle seats")
    assert owner.forget(c, 1, "travel", "seat") == 1
    assert owner.preferences(c, 1, "travel") == {"travel": {"flights": "direct flights"}}
    assert owner.forget(c, 1, "travel") == 1
    assert owner.forget(c, 1, "travel") == 0
    assert owner.preferences(c, 2) == {"travel": {"seat": "aisle seats"}}
    assert owner.forget(c, 1, "jobs") > 0
    assert owner.profile(c, 1, base) == base
    c.rollback()
    assert owner.preferences(c, 1) == saved
    c.close()


if __name__ == "__main__":
    test_preferences()
    print("PASS scoped owner preferences")

import json

from martin.config import Config


def test_defaults_and_sanitize(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"size": 5000, "focus_minutes": -3, "cat_name": "  ", "distraction_action": "eat",
                             "distractions": ["  YouTube ", ""], "unknown": 1}))
    c = Config(str(p))
    assert c["size"] == 320 and c["focus_minutes"] == 1 and c["cat_name"] == "Martin"
    assert c["distraction_action"] == "minimize" and c["distractions"] == ["youtube"]
    assert "unknown" not in c.data


def test_broken_file_falls_back(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{not json")
    assert Config(str(p))["break_minutes"] == 5


def test_stats_and_streak(tmp_path):
    c = Config(str(tmp_path / "c.json"))
    c.add_focus(10, finished=False, date="2026-11-24")
    c.add_focus(15, finished=True, date="2026-11-24")
    c.add_focus(25, finished=True, date="2026-11-25")
    c.add_blocked(date="2026-11-25")
    assert c.day("2026-11-24") == {"focus_minutes": 25, "sessions": 1, "blocked": 0}
    assert c.streak("2026-11-25") == 2
    assert c.streak("2026-11-26") == 2     # today not done yet: the streak still counts
    assert c.streak("2026-11-28") == 0
    c.save()
    again = Config(str(tmp_path / "c.json"))
    assert again.day("2026-11-25")["blocked"] == 1

import json

from typer.testing import CliRunner

from squad.cli.main import app

STORY = {
    "demand_key": "X-1", "summary": "s", "business_goal": "g",
    "user_stories": [{"persona": "a", "want": "b", "benefit": "c"}],
    "acceptance_criteria": [{"id": "AC-1", "given": "g", "when": "w", "then": "t"}],
    "open_questions": ["Q1?", "Q2?"],
}


def _setup(tmp_path):
    d = tmp_path / ".squad" / "demands" / "X-1"
    d.mkdir(parents=True)
    (d / "01_refined_story.json").write_text(json.dumps(STORY), encoding="utf-8")
    (d / "02_tech-lead_blocked.json").write_text("{}", encoding="utf-8")
    return d


def test_answer_one_question_then_all(tmp_path):
    d = _setup(tmp_path)
    r = CliRunner()
    res = r.invoke(app, ["answer", "X-1", "sim", "-q", "1", "--repo", str(tmp_path)])
    assert res.exit_code == 0, res.output
    s = json.loads((d / "01_refined_story.json").read_text(encoding="utf-8"))
    assert s["open_questions"] == ["Q2?"] and "Q1?" in s["business_rules"][0] and "sim" in s["business_rules"][0]
    res = r.invoke(app, ["answer", "X-1", "ok", "--repo", str(tmp_path)])
    assert res.exit_code == 0
    s = json.loads((d / "01_refined_story.json").read_text(encoding="utf-8"))
    assert s["open_questions"] == [] and len(s["business_rules"]) == 2
    assert not (d / "02_tech-lead_blocked.json").exists()


def test_answer_lists_questions(tmp_path):
    _setup(tmp_path)
    res = CliRunner().invoke(app, ["answer", "X-1", "--repo", str(tmp_path)])
    assert res.exit_code == 0 and "1. Q1?" in res.output

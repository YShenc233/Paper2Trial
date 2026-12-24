import json

from paper2trial.cli import main


def test_full_cli_workflow(tmp_path):
    rows = [
        dict(
            external=f"work{i}",
            venue="V",
            year=2026,
            status="journal",
            title=f"Energy disaggregation through method {i}",
            link="https://example.org/",
            code="https://github.com/example/demo",
        )
        for i in range(4)
    ]
    curated = tmp_path / "sample.jsonl"
    curated.write_text("".join(json.dumps(r) + "\n" for r in rows))
    profile = tmp_path / "task.toml"
    profile.write_text('title="Test task"\nanchors=["energy disaggregation"]\n')
    scout = tmp_path / "scout.toml"
    scout.write_text('task="task.toml"\nyears=[2026]\n')
    opts = ["--home", str(tmp_path / "local"), "--lang", "zh"]
    assert main([*opts, "index", "--add", str(curated), "--years", "2026"]) == 0
    first = tmp_path / "review-1"
    cmd = [*opts, "scout", str(scout), "--out", str(first)]
    assert main(cmd) == 0
    assert main(cmd) == 2
    assert main([*opts, "check", str(first / "review")]) == 0
    assert (first / "coverage.json").exists()
    assert (first / "review" / "evidence.json").exists()
    assert (first / "candidates" / "papers.html").exists()
    second = tmp_path / "review-2"
    assert main([*opts, "scout", str(scout), "--out", str(second), "--previous", str(first)]) == 0
    changes = json.loads((second / "changes.json").read_text())
    assert changes["retained"] == 4 and not changes["left_shortlist"]

"""Exercise the paired CLI with the documented offline example."""

from pathlib import Path

import pytest

from paper2trial.cli import main
from paper2trial.populations import read
from paper2trial.quota_contrast import compare
from paper2trial.quota_replay import freeze
from paper2trial.quota_report import export


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_cli_contrast(tmp_path):
    plans = []
    for name in ("quota-design", "quota-wait"):
        assert main(["quota-plan", str(EXAMPLES / f"{name}.json"), "--out", str(tmp_path / name)]) == 0
        plans.append(str(tmp_path / name / "plan.json"))
    out = tmp_path / "result"
    panel = EXAMPLES / "quota-contrast.json"
    assert (
        main(["--lang", "zh", "quota-contrast", *plans, str(panel), "--bound", "2", "--out", str(out)]) == 0
    )
    result = read(out / "contrast.json")
    summary = result["summary"]
    assert summary["tie_bound"]["exact"] == "5/4"
    assert summary["exact"]["full_mean_low"] == "-13/30"
    assert summary["exact"]["full_mean_high"] == "1/10"
    page = (out / "contrast.html").read_text(encoding="utf8")
    assert "打平" in page and "1.25" in page and result["pin"] in page
    with pytest.raises(ValueError, match="empty"):
        export(result, out)
    result["rows"][0]["id"] = "changed"
    with pytest.raises(ValueError, match="changed"):
        export(result, tmp_path / "changed")


def test_unknown_bound_and_escaped_names(tmp_path):
    spec = read(EXAMPLES / "quota-design.json")
    spec["question"] = "<script>alert(2)</script>"
    a, b = freeze(spec), freeze(read(EXAMPLES / "quota-wait.json"))
    panel = dict(read(EXAMPLES / "quota-contrast.json"), first_pin=a["pin"])
    export(compare(a, b, panel), tmp_path)
    html = (tmp_path / "contrast.html").read_text(encoding="utf8")
    assert "Unbounded" in html and "&lt;script&gt;" in html
    assert spec["question"] not in html

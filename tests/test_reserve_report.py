"""Public CLI contract and cross-checks for the reserve report."""

from __future__ import annotations
from datetime import datetime, timedelta, UTC
import json
from pathlib import Path

import pytest

from paper2trial.cli import main
from paper2trial.reserve_report import export, summarize

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "reserve.json"


def sample():
    return json.loads(EXAMPLE.read_bytes())


@pytest.mark.parametrize("lang,title", [("zh", "训练储备核验"), ("en", "Training reserve")])
def test_cli_keeps_fits_and_dependencies_separate(tmp_path, capsys, lang, title):
    folder = tmp_path / "report"
    code = main(["--lang", lang, "reserve", str(EXAMPLE), "--out", str(folder), "--replay"])
    assert code == 0
    short = json.loads(capsys.readouterr().out)
    full = json.loads((folder / "reserve.json").read_bytes())
    assert short == {k: v for k, v in full.items() if k != "stages"}
    assert short["replay"] and short["age_seconds"] == 0
    assert (short["accepted_fits"], short["accepted_groups"]) == (6, 3)
    assert (short["conditional_fits"], short["conditional_groups"]) == (4, 2)
    assert short["reserve_seconds"] == [400000, 440000, 480000]
    assert short["shortfall_seconds"] == 100000
    page = (folder / "reserve.html").read_text("utf8")
    assert title in page
    assert "batch_waiting" in page and "batch_done" in page
    assert [s["credit"] for s in full["stages"]] == ["complete", "running", "waiting"]


def test_repeated_keys_rejected_before_writing(tmp_path, capsys):
    source = tmp_path / "duplicate.json"
    source.write_text('{"stages":[],"stages":[]}', encoding="utf8")
    output = tmp_path / "reports"
    assert main(["reserve", str(source), "--out", str(output)]) == 2
    assert "Repeated" in capsys.readouterr().err
    assert not output.exists()


def test_loss_of_last_lease_preserves_accepted_work_only(tmp_path):
    spec = sample()
    spec["stages"][-1]["lease"] = False
    observed = datetime.fromisoformat(spec["observed"]).astimezone(UTC)
    result = summarize(spec, now=observed + timedelta(seconds=3))
    assert result["accepted_seconds"] == result["reserve_seconds"] == [299997, 319997, 339997]
    assert result["conditional_fits"] == 0 and result["blocked_fits"] == 4
    assert result["stages"][-1]["reason"]
    spec["stages"][-1]["seconds"][0] = 1
    assert result["stages"][-1]["seconds"][0] == 100000
    export(result, tmp_path, "zh")
    assert "排除" in (tmp_path / "reserve.html").read_text("utf8")
    result["stages"][1]["fits"] += 1
    with pytest.raises(ValueError, match="changed"):
        export(result, tmp_path / "changed")
    assert not (tmp_path / "changed").exists()

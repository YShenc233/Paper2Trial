"""CLI, policy fingerprint and the two-unit example."""

from pathlib import Path
import json
import pytest
from paper2trial.cli import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PLAN = EXAMPLES / "energy-policy.json"
INPUT = EXAMPLES / "energy-valid.json"
PIN = "7e59d02e09d698dbe418c3e9219c302320d0893bb7a25a216170e1f998d85520"


@pytest.mark.parametrize(("lang", "label"), [("zh", "整段电量"), ("en", "energy error")])
def test_both_languages_and_references(tmp_path, capsys, lang, label):
    assert main(["energy-lock", str(PLAN)]) == 0
    assert json.loads(capsys.readouterr().out)["policy_pin"] == PIN
    out = tmp_path / "out"
    args = ["--lang", lang, "energy-scale", str(PLAN), str(INPUT), "--pin", PIN, "--out", str(out)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["final_gain_w"] == -1
    doc = json.loads((out / "energy.json").read_bytes())
    assert [r["gain_w"] for r in doc["overall"]] == [3, 1, -1]
    assert [r["reversed_units"] for r in doc["overall"]] == [0, 1, 2]
    assert label in (out / "energy.html").read_text("utf8")
    assert main(args) == 2


def test_reject_stale_pin_before_loading_values_and_duplicate_keys(tmp_path, capsys):
    out = tmp_path / "out"
    assert (
        main(["energy-scale", str(PLAN), str(tmp_path / "missing"), "--pin", "bad", "--out", str(out)]) == 2
    )
    assert "policy pin" in capsys.readouterr().err and not out.exists()
    f = tmp_path / "twice.json"
    f.write_text('{"period_s":6,"period_s":8}', encoding="utf8")
    assert main(["energy-lock", str(f)]) == 2
    assert "Repeated object key" in capsys.readouterr().err

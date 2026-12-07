import csv
import json
import sys

import pytest
import yaml

from internal import talent_reports
from talents import publish_reports


def chart_data():
    candidates = [
        {"id": "AR_a", "hero_group": "AR"},
        {"id": "current_archon_8t", "hero_group": "AR", "display_name": "Current"},
    ]
    return candidates, {"Single": {"AR_a": 100, "current_archon_8t": 90}}, {
        "AR_a": "NEW", "current_archon_8t": "OLD"
    }


def test_charts_have_legacy_shape_and_unambiguous_names(tmp_path):
    candidates, scores, builds = chart_data()
    files = talent_reports.write_charts(tmp_path, candidates, scores, builds)
    assert len(files) == 4
    data = json.loads((tmp_path / "Results_Single.json").read_text(encoding="utf8"))
    assert data["sorted_data_keys"] == ["AR_a", "Current__current_archon_8t"]
    assert data["data"]["AR_a"] == {"DPS": 100}
    assert data["ids"] == {"AR_a": None, "Current__current_archon_8t": None}
    assert data["simulated_steps"] == ["DPS"]
    with (tmp_path / "Results_Single.csv").open(newline="", encoding="utf8") as file:
        rows = list(csv.DictReader(file))
    assert rows[1]["increase"] == "-10.00%"
    assert "relative to the overall leader" in (tmp_path / "Results_Single.md").read_text(encoding="utf8")
    assert json.loads((tmp_path / "talent-strings.json").read_text(encoding="utf8"))["AR_a"] == "NEW"
    scores["Single"].pop("AR_a")
    with pytest.raises(ValueError, match="Invalid chart scores"):
        talent_reports.write_charts(tmp_path, candidates, scores, builds)


def test_publish_is_explicit_and_uses_verified_data(tmp_path, monkeypatch):
    (tmp_path / "config.yml").write_text("config: true\n", encoding="utf8")
    target = tmp_path / "talents" / "results"
    target.mkdir(parents=True)
    original = target / "Results_Single.json"
    original.write_text("original", encoding="utf8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(publish_reports, "ROOT", tmp_path)
    calls = []
    def verified(*args):
        calls.append(args)
        assert yaml.safe_load(args[2]) == {"config": True}
        return chart_data()
    monkeypatch.setattr(publish_reports.confirm_builds, "confirmed_data", verified)
    args = ["publish_reports.py", "--source-run", str(tmp_path / "source"),
            "--confirmation", str(tmp_path / "confirmation"), "--reference-simc", str(tmp_path / "simc")]
    monkeypatch.setattr(sys, "argv", args)
    publish_reports.main()
    assert original.read_text(encoding="utf8") == "original"
    assert (tmp_path / "confirmation" / "charts" / "Results_Single.json").exists()
    monkeypatch.setattr(sys, "argv", [*args, "--publish"])
    publish_reports.main()
    assert len(calls) == 2
    assert json.loads(original.read_text(encoding="utf8"))["data"]["AR_a"]["DPS"] == 100
    assert (target / "talent-strings.json").exists()

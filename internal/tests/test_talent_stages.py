import csv
import json

import pytest

from internal import talent_stages


def build(identifier, option):
    return {
        "id": identifier,
        "hero_group": "AR",
        "spec": [[option, 1]],
        "hero": [[3, 1]],
        "spec_talents": f"spec_talents={option}:1",
        "hero_talents": "hero_talents=3:1",
    }


def test_stages_run_promote_and_resume(tmp_path):
    candidates = [build("a", 1), build("b", 2), build("c", 4)]
    catalog = {"candidates": candidates, "paired_spec_choice_ids": [[1, 2]]}
    config = {
        "batch_size": 2,
        "stages": [
            {"name": "screen", "iterations": 10, "promote": 2},
            {"name": "final", "iterations": 20},
        ],
    }
    calls = []

    def backend(profile, output, iterations):
        calls.append((profile.name, iterations))
        names = {
            line.split('"')[1]
            for line in profile.read_text(encoding="utf8").splitlines()
            if line.startswith("profileset.")
        }
        data = {"sim": {"profilesets": {"results": [
            {"name": name, "mean": {"a": 100, "b": 99, "c": 50}[name]}
            for name in sorted(names)
        ]}}}
        output.write_text(json.dumps(data), encoding="utf8")

    args = (
        tmp_path, catalog, config, {"Single": {"pw_na_1": 1}},
        'priest="Base"\n', {"pw_na_1": "desired_targets=1"}, "", backend,
    )
    finalists = talent_stages.run_stages(*args)
    assert {item["id"] for item in finalists} == {"a", "b"}
    assert [iterations for _, iterations in calls] == [10, 10, 20]
    with (tmp_path / "final" / "results" / "Results_Single.csv").open(
        encoding="utf8", newline=""
    ) as file:
        rows = list(csv.DictReader(file))
    assert [(row["actor"], row["DPS"]) for row in rows] == [("a", "100"), ("b", "99")]
    calls.clear()
    assert talent_stages.run_stages(*args) == finalists
    assert calls == []


def test_panel_stage_runs_subset_and_reuses_identical_jobs(tmp_path):
    candidates = [build("a", 1), build("b", 4), build("c", 8)]
    catalog = {"candidates": candidates}
    config = {
        "batch_size": 3,
        "stages": [
            {"name": "screen", "iterations": 10, "scenarios": ["one"], "promote": 2},
            {"name": "final", "iterations": 20},
        ],
    }
    weights = {"All": {"one": 0.5, "two": 0.5}}
    dps = {"one": {"a": 100, "b": 90, "c": 10}, "two": {"a": 100, "b": 90, "c": 10}}
    calls = []

    def backend(profile, output, iterations):
        scenario = "one" if profile.stem.endswith("_one") else "two"
        calls.append((scenario, iterations))
        names = {
            line.split('"')[1]
            for line in profile.read_text(encoding="utf8").splitlines()
            if line.startswith("profileset.")
        }
        data = {"sim": {"profilesets": {"results": [
            {"name": name, "mean": dps[scenario][name], "iterations": iterations}
            for name in sorted(names)
        ]}}}
        output.write_text(json.dumps(data), encoding="utf8")

    settings = {"one": "desired_targets=1", "two": "desired_targets=2"}
    args = (tmp_path / "old", catalog, config, weights, 'priest="Base"\n', settings, "", backend)
    finalists = talent_stages.run_stages(*args)
    assert {item["id"] for item in finalists} == {"a", "b"}
    assert calls == [("one", 10), ("one", 20), ("two", 20)]
    scores = json.loads((tmp_path / "old" / "screen" / "scores.json").read_text(encoding="utf8"))
    assert list(scores) == ["one"]

    calls.clear()
    args = (tmp_path / "new", *args[1:])
    assert talent_stages.run_stages(*args, reuse_dir=tmp_path / "old") == finalists
    assert [call for call in calls if call[1] == 10] == []
    assert (tmp_path / "new" / "screen" / "jobs" / "batch_0000_one.json").exists()

    config["stages"][0]["iterations"] = 12
    config["stages"][1]["iterations"] = 24
    calls.clear()
    talent_stages.run_stages(tmp_path / "other", *args[1:], reuse_dir=tmp_path / "old")
    assert calls[0] == ("one", 12)


def test_panel_stage_configuration_is_validated():
    base = {"batch_size": 2, "stages": [
        {"name": "a", "iterations": 5, "promote": 2, "scenarios": ["x", "x"]},
        {"name": "b", "iterations": 6},
    ]}
    with pytest.raises(ValueError, match="unique"):
        talent_stages.validate_stages(base)
    base["stages"][0]["scenarios"] = ["x"]
    talent_stages.validate_stages(base)
    base["stages"][1]["scenarios"] = ["x"]
    with pytest.raises(ValueError, match="final stage must simulate every"):
        talent_stages.validate_stages(base)


def test_hero_choice_comparison_and_observations(tmp_path):
    candidates = [build("a", 1), build("b", 1)]
    candidates[1]["hero"] = [[4, 1]]
    scores = {"Single": {"a": 100.0, "b": 80.0}}
    talent_stages.write_choice_comparisons(tmp_path, candidates, scores, [], [(3, 4)])
    with (tmp_path / "choice_comparisons.csv").open(encoding="utf8", newline="") as file:
        row = next(csv.DictReader(file))
    assert row["tree"] == "hero"
    assert row["pairs"] == "1"
    assert float(row["mean_pct_first_vs_second"]) == 25
    talent_stages.write_talent_observations(tmp_path, candidates, scores, {"3": {"name": "A"}}, 1)
    with (tmp_path / "talent_observations.csv").open(encoding="utf8", newline="") as file:
        rows = list(csv.DictReader(file))
    row = next(row for row in rows if row["entry"] == "3")
    assert (row["name"], row["top_selected"], row["top_count"], row["pool_selected"]) == (
        "A", "1", "1", "1"
    )


def test_context_rankings_preserve_hero_and_fight_specialists(tmp_path):
    a = build("a", 1)
    b = build("b", 2)
    c = build("c", 3)
    c["hero_group"] = "VW"
    scores = {"Single": {"a": 100, "b": 80, "c": 70},
              "Dungeons-Slice": {"a": 70, "b": 110, "c": 80}}
    talent_stages.write_context_rankings(tmp_path, [a, b, c], scores)
    with (tmp_path / "context_rankings.csv").open(encoding="utf8", newline="") as file:
        rows = list(csv.DictReader(file))
    winners = {(row["fight"], row["hero"]): row["candidate"] for row in rows if row["rank"] == "1"}
    assert winners == {
        ("Single", "AR"): "a", ("Single", "VW"): "c",
        ("Dungeons-Slice", "AR"): "b", ("Dungeons-Slice", "VW"): "c",
    }
    assert float(next(row["pct_behind_hero_best"] for row in rows
                      if row["fight"] == "Single" and row["candidate"] == "b")) == pytest.approx(20)


def test_invalid_or_incomplete_job_is_not_reused(tmp_path):
    path = tmp_path / "out.json"
    path.write_text('{"sim":{"profilesets":{"results":[]}}}', encoding="utf8")
    with pytest.raises(ValueError, match="Missing or unexpected"):
        talent_stages.parse_result(path, ["a"])


def test_finalist_import_export_and_resume(tmp_path):
    candidates = [build("a", 1), build("b", 2)]
    calls = []

    def backend(profile, output, iterations):
        calls.append(iterations)
        assert 'copy="a","Base"' in profile.read_text(encoding="utf8")
        output.write_text(json.dumps({"sim": {"players": [
            {"name": "Base"}, {"name": "a", "talents": "first"},
            {"name": "b", "talents": "second"},
        ]}}), encoding="utf8")

    strings = talent_stages.export_talent_strings(tmp_path, candidates, "base", "", backend)
    assert strings == {"a": "first", "b": "second"}
    assert calls == [1]
    assert talent_stages.export_talent_strings(tmp_path, candidates, "base", "", backend) == strings
    assert calls == [1]


def test_remote_revision_must_not_change(tmp_path):
    path = tmp_path / "out.json"
    path.write_text('{"simbot":{"simcGitHash":"abc"}}', encoding="utf8")
    talent_stages.verify_remote_revision(tmp_path, path)
    path.write_text('{"simbot":{"simcGitHash":"def"}}', encoding="utf8")
    with pytest.raises(ValueError, match="revision changed"):
        talent_stages.verify_remote_revision(tmp_path, path)
    talent_stages.verify_remote_revision(tmp_path, path, allow_drift=True)
    assert json.loads((tmp_path / "simc_revisions.json").read_text()) == {"out.json": "def"}
    assert json.loads((tmp_path / "simc_revision.json").read_text())["revision"] == "abc"


def test_raidbots_job_submission_and_resume(tmp_path, monkeypatch):
    profile = tmp_path / "input.simc"
    output = tmp_path / "output.json"
    profile.write_text("test input\ntarget_error=0\n", encoding="utf8")
    calls = []

    class Response:
        ok = True
        status_code = 200

        def __init__(self, value):
            self.value = value

        def json(self):
            return self.value

    class Session:
        def __init__(self):
            self.headers = {}

        def post(self, url, json, timeout):
            calls.append(("post", url, json["iterations"]))
            assert "target_error=0" not in json["advancedInput"]
            return Response({"simId": "123"})

        def get(self, url, timeout):
            calls.append(("get", url))
            if "/api/job/" in url:
                return Response({"job": {"state": "complete"}})
            return Response({"simbot": {"simcGitHash": "abc"}, "sim": {}})

    monkeypatch.setattr(talent_stages.requests, "Session", Session)
    talent_stages.remote_sim("https://example.test", "secret", "latest", profile, output, 10, 0)
    assert len([call for call in calls if call[0] == "post"]) == 1
    assert json.loads(output.read_text(encoding="utf8"))["simbot"]["simcGitHash"] == "abc"
    calls.clear()
    talent_stages.remote_sim("https://example.test", "secret", "latest", profile, output, 10, 0)
    assert all(call[0] != "post" for call in calls)


def test_raidbots_submission_error_reports_sanitized_message(tmp_path, monkeypatch):
    profile = tmp_path / "input.simc"
    profile.write_text("test", encoding="utf8")

    class Response:
        ok = False
        status_code = 400

        def json(self):
            return {"error": "invalid_iterations; secret"}

    class Session:
        def __init__(self):
            self.headers = {}

        def post(self, url, json, timeout):
            return Response()

    monkeypatch.setattr(talent_stages.requests, "Session", Session)
    with pytest.raises(RuntimeError, match=r"invalid_iterations; \[REDACTED\]"):
        talent_stages.remote_sim("https://example.test", "secret", "latest",
                                 profile, tmp_path / "out.json", 1000, 0)


def test_raidbots_polling_retries_dropped_connections(tmp_path, monkeypatch):
    profile = tmp_path / "input.simc"
    profile.write_text("input\n", encoding="utf8")
    output = tmp_path / "output.json"
    attempts = {"get": 0}

    class Response:
        ok = True

        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    class Session:
        def __init__(self):
            self.headers = {}

        def post(self, url, json, timeout):
            return Response({"simId": "id"})

        def get(self, url, timeout):
            attempts["get"] += 1
            if attempts["get"] == 1:
                raise talent_stages.requests.ConnectionError("dropped")
            if "/api/job/" in url:
                return Response({"job": {"state": "complete"}})
            return Response({"simbot": {"simcGitHash": "abc"}})

    monkeypatch.setattr(talent_stages.requests, "Session", Session)
    monkeypatch.setattr(talent_stages.time, "sleep", lambda seconds: None)
    talent_stages.remote_sim("https://example.test", "secret", "latest", profile, output, 10, 0)
    assert attempts["get"] == 3
    assert output.exists()


def test_stage_configuration_is_validated():
    with pytest.raises(ValueError, match="final stage"):
        talent_stages.validate_stages(
            {"batch_size": 2, "stages": [{"name": "final", "iterations": 1, "promote": 1}]}
        )
    with pytest.raises(ValueError, match="iterations"):
        talent_stages.validate_stages(
            {"batch_size": 2, "stages": [{"name": "final", "iterations": 0}]}
        )


def test_additional_dungeon_contexts_use_independent_scores():
    config = {
        "councilTargets": 3,
        "compositeWeights": "weightsRaidSeasonTwo",
        "singleTargetWeights": "weightsSingle",
        "twoTargetWeights": "weightsTwoTargets",
        "threeTargetWeights": "weightsThreeTargets",
        "eightTargetWeights": "weightsEightTargets",
        "dungeonType": "slice",
    }
    weights = talent_stages.scenarios(
        config, {"low": 'fight_style="DungeonSlice"\n', "push": "desired_targets=8\n"}
    )
    assert weights["Dungeons-low"] == {"dungeon_extra_low": 1}
    assert weights["Dungeons-push"] == {"dungeon_extra_push": 1}
    assert weights["Dungeons-Slice"] == {"slice": 1}
    assert sum(weights["2T"].values()) == pytest.approx(1)
    assert weights["2T"]["pw_sa_2"] == pytest.approx(0.3 / 1.2)
    with pytest.raises(ValueError, match="Invalid additional"):
        talent_stages.scenarios(config, {"Slice": "max_time=60"})
    with pytest.raises(ValueError, match="needs SimC settings"):
        talent_stages.scenarios(config, {"low": ""})
def test_render_base_explicitly_selects_realm():
    config = {"gear": {"default": {}}, "gems": {}, "enchants": {}}
    assert talent_stages.render_base(config, "priest=Base", "actions=smite", False).startswith("ptr=0\n")
    assert talent_stages.render_base(config, "priest=Base", "actions=smite", True).startswith("ptr=1\n")

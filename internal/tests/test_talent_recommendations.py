import json
import sys

import pytest
import yaml

import profiles
from internal import talent_recommendations, talent_stages
from talents import apply_builds


def test_recommendations_choose_each_fight_and_hero_independently():
    candidates = [
        {"id": "a", "hero_group": "AR"},
        {"id": "b", "hero_group": "AR"},
        {"id": "c", "hero_group": "VW"},
        {"id": "d", "hero_group": "VW"},
    ]
    scores = {
        fight: {"a": 100, "b": 90, "c": 80, "d": 70}
        for fight in ("Composite", "Single", "2T", "3T", "8T", "Dungeons-Slice")
    }
    scores["Dungeons-Slice"] = {"a": 60, "b": 100, "c": 50, "d": 110}
    config = {
        "councilTargets": 3,
        "builds": {
            "archon": {"name": "Archon", "gearSetup": "default"},
            "voidweaver": {"name": "Voidweaver", "gearSetup": "default"},
        },
    }
    result = talent_recommendations.recommend(
        candidates, scores, {item["id"]: f'string-{item["id"]}' for item in candidates}, config
    )
    assert result["builds"]["archon"]["talents"]["single"]["name"] == "a"
    assert result["builds"]["archon"]["talents"]["dungeons"]["name"] == "b"
    assert result["builds"]["voidweaver"]["talents"]["single"]["name"] == "c"
    assert result["builds"]["voidweaver"]["talents"]["dungeons"]["name"] == "d"
    with pytest.raises(ValueError, match="Missing final score contexts"):
        talent_recommendations.recommend(candidates, {"Single": {}}, {}, config)


def test_build_name_contains_choices_idols_apex_and_stable_id(monkeypatch):
    candidate = {
        "id": "AR_abcdef", "hero_group": "AR",
        "spec": [[103674, 1], [103781, 1], [103817, 1], [115671, 1], [136811, 1],
                 [136992, 1], [136991, 2], [136990, 1], [103789, 2]],
        "hero": [[125085, 1], [136688, 1], [141193, 1]],
    }
    assert talent_recommendations.build_name(candidate) == (
        "AR_SP_SW_VF_AR_abcdef_Nzoth_Yogg_DR_IN_CF_Apex4"
    )
    changed = {**candidate, "spec": candidate["spec"][:-1] + [[115448, 1]]}
    assert talent_recommendations.build_name(changed) == talent_recommendations.build_name(candidate)
    monkeypatch.setattr(profiles, "config", {"hero": {"AR": {"AR_SP_SW": "hero-template"}}})
    assert profiles.lookup_hero_talents(talent_recommendations.build_name(candidate)) == "hero-template"
    assert talent_recommendations.build_name({"id": "legacy"}) == "legacy"


def test_replace_only_recommended_scalars_preserves_other_config():
    source = (
        "builds:\n  archon:\n    name: Archon # preserve\n    talents:\n"
        "      single:\n        name: Old # keep comment\n        string: OLD\n"
        "hero:\n  other: untouched\n"
    )
    rec = {"builds": {"archon": {"talents": {
        "single": {"name": "new", "string": "NEW"},
    }}}}
    after = talent_recommendations.replace_build_scalars(source, rec)
    assert '# keep comment' in after
    assert "hero:\n  other: untouched\n" in after
    assert yaml.safe_load(after)["builds"]["archon"]["talents"]["single"] == {
        "name": "new", "string": "NEW"
    }
    rec["builds"]["archon"]["talents"]["missing"] = {"name": "n", "string": "s"}
    with pytest.raises(ValueError, match="missing"):
        talent_recommendations.replace_build_scalars(source, rec)


def test_replace_rejects_yaml_aliases_with_shared_values():
    source = (
        "builds:\n  archon:\n    talents:\n"
        "      single:\n        name: &shared old\n        string: OLD\n"
        "      dungeons:\n        name: *shared\n        string: OTHER\n"
    )
    rec = {"builds": {"archon": {"talents": {
        "single": {"name": "a", "string": "b"},
        "dungeons": {"name": "c", "string": "d"},
    }}}}
    with pytest.raises(ValueError, match="aliased"):
        talent_recommendations.replace_build_scalars(source, rec)


def test_replace_rejects_alias_outside_recommended_fields():
    source = (
        "builds:\n  archon:\n    talents:\n"
        "      single:\n        name: &shared old\n        string: OLD\n"
        "other: *shared\n"
    )
    rec = {"builds": {"archon": {"talents": {
        "single": {"name": "a", "string": "b"},
    }}}}
    with pytest.raises(ValueError, match="aliased"):
        talent_recommendations.replace_build_scalars(source, rec)


def test_apply_preview_update_and_config_guard(tmp_path, monkeypatch, capsys):
    source = (
        "councilTargets: 3\r\nbuilds:\r\n"
        "  archon: &ar\r\n    name: Archon\r\n    gearSetup: default\r\n"
        "    talents:\r\n"
    )
    for key in ("composite", "single", "2t", "3t", "8t", "dungeons"):
        source += f"      {key}:\r\n        name: old # keep\r\n        string: OLD\r\n"
    source += (
        "  voidweaver:\r\n    name: Voidweaver\r\n    gearSetup: default\r\n"
        "    talents:\r\n"
    )
    for key in ("composite", "single", "2t", "3t", "8t", "dungeons"):
        source += f"      {key}:\r\n        name: old # keep\r\n        string: OLD\r\n"
    config = tmp_path / "config.yml"
    original = source.encode()
    config.write_bytes(original)
    run = tmp_path / "run"
    (run / "final").mkdir(parents=True)
    candidates = [{"id": "a", "hero_group": "AR"}, {"id": "v", "hero_group": "VW"}]
    scores = {
        fight: {"a": 100, "v": 90}
        for fight in ("Composite", "Single", "2T", "3T", "8T", "Dungeons-Slice")
    }
    for path, data in (
        (run / "manifest.json", {"config": talent_stages.digest(original)}),
        (run / "finalists.json", candidates),
        (run / "talent_strings.json", {"a": "STRING_A", "v": "STRING_V"}),
        (run / "final" / "scores.json", scores),
    ):
        path.write_text(json.dumps(data), encoding="utf8")
    monkeypatch.setattr(apply_builds, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["apply_builds.py", "--run-dir", str(run)])
    apply_builds.main()
    assert config.read_bytes() == original
    assert "Preview only" in capsys.readouterr().out

    recommendation = talent_recommendations.recommend(candidates, scores, {"a": "CONFIRMED", "v": "STRING_V"},
                                                       yaml.safe_load(original))
    called = []
    def confirmed(*args):
        called.append(args)
        return recommendation
    monkeypatch.setattr(apply_builds.confirm_builds, "confirmed_recommendations", confirmed)
    monkeypatch.setattr(sys, "argv", ["apply_builds.py", "--run-dir", str(run),
                                     "--confirmation", str(tmp_path / "confirm")])
    with pytest.raises(ValueError, match="requires --reference-simc"):
        apply_builds.main()
    monkeypatch.setattr(sys, "argv", ["apply_builds.py", "--run-dir", str(run), "--confirmation",
                                     str(tmp_path / "confirm"), "--reference-simc", str(tmp_path / "simc")])
    apply_builds.main()
    assert called and config.read_bytes() == original
    assert "CONFIRMED" in capsys.readouterr().out

    monkeypatch.setattr(sys, "argv", ["apply_builds.py", "--run-dir", str(run), "--apply"])
    with pytest.raises(ValueError, match="unconfirmed"):
        apply_builds.main()
    monkeypatch.setattr(sys, "argv", ["apply_builds.py", "--run-dir", str(run), "--apply", "--allow-unconfirmed"])
    apply_builds.main()
    after = config.read_bytes()
    assert after.count(b"\r\n") == original.count(b"\r\n")
    assert b"# keep" in after
    assert yaml.safe_load(after)["builds"]["archon"]["talents"]["single"]["string"] == "STRING_A"
    assert not (tmp_path / "config.yml.talent-update.tmp").exists()
    with pytest.raises(ValueError, match="changed since the run"):
        apply_builds.main()

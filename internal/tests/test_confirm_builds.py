import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from internal import talent_stages
from talents import confirm_builds


def test_select_builds_deduplicates_winners_and_includes_current():
    candidates = [
        {"id": "AR_a", "hero_group": "AR"}, {"id": "AR_b", "hero_group": "AR"},
        {"id": "VW_a", "hero_group": "VW"}, {"id": "VW_b", "hero_group": "VW"},
    ]
    scores = {
        "Single": {"AR_a": 10, "AR_b": 9, "VW_a": 8, "VW_b": 7},
        "Slice": {"AR_a": 9, "AR_b": 10, "VW_a": 8, "VW_b": 7},
    }
    strings = {item["id"]: item["id"] + "_string" for item in candidates}
    config = {"builds": {
        "archon": {"talents": {"single": {"string": "old_ar"}}},
        "voidweaver": {"talents": {"single": {"string": "old_vw"}}},
    }}
    selected = confirm_builds.select_builds(candidates, scores, strings, config, 1)
    assert selected == {
        "AR_a": "AR_a_string", "AR_b": "AR_b_string", "VW_a": "VW_a_string",
        "current_archon_single": "old_ar", "current_voidweaver_single": "old_vw",
    }
    with pytest.raises(ValueError, match="Missing import string"):
        confirm_builds.select_builds(candidates, scores, {}, config, 1)
    with pytest.raises(ValueError, match="Incomplete"):
        confirm_builds.select_builds(candidates, {"Single": {}}, strings, config, 1)


def test_render_confirmation_applies_import_strings():
    base = "base\nclass_talents=old\nspec_talents=old\nhero_talents=old\ntalents=old\n"
    result = confirm_builds.render_confirmation(base, {"AR_id": "ABC"}, "settings", "overrides")
    assert 'profileset."AR_id"+="talents=ABC"' in result
    assert "class_talents=old" not in result and "spec_talents=old" not in result
    assert "hero_talents=old" not in result and "\ntalents=old" not in result
    assert "settings" in result and "overrides" in result and "target_error=0" in result


@pytest.mark.parametrize("ptr", [False, True])
def test_verify_class_talents_rejects_mismatch(monkeypatch, ptr):
    def fake_run(command, **kwargs):
        option = Path(command[1]).read_text(encoding="utf8")
        assert option.startswith(f"ptr={int(ptr)}\n")
        rank = 2 if "talents=DIFFERENT" in option else 1
        Path(command[2].removeprefix("html=")).write_text(
            f'Priest Talents [<a href="x?spell=123">Talent</a> [{rank}]</table>',
            encoding="utf8",
        )
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(confirm_builds.subprocess, "run", fake_run)
    confirm_builds.verify_class_talents("simc", "class_talents=fixed\n", {"a": "SAME"}, ptr)
    with pytest.raises(ValueError, match="different class talents"):
        confirm_builds.verify_class_talents("simc", "class_talents=fixed\n", {"bad": "DIFFERENT"}, ptr)


@pytest.fixture
def confirmation_case(tmp_path, monkeypatch):
    root = tmp_path
    for folder in ("talents", "internal", "source", "source/final", "confirmation/jobs"):
        (root / folder).mkdir(parents=True)
    for name in ("talents/base.simc", "internal/apl.simc", "internal/overrides.simc"):
        (root / name).write_text(name, encoding="utf8")
    reference = root / "simc.exe"
    reference.write_bytes(b"simc")
    config = {
        "simcBuild": "latest", "councilTargets": 3,
        "builds": {
            "archon": {"name": "Archon", "gearSetup": "default",
                       "talents": {"single": {"name": "Old Archon", "string": "OLD_AR"}}},
            "voidweaver": {"name": "Voidweaver", "gearSetup": "default",
                           "talents": {"single": {"name": "Old Void", "string": "OLD_VW"}}},
        },
    }
    config_bytes = yaml.safe_dump(config).encode()
    candidates = [{"id": "AR_a", "hero_group": "AR"}, {"id": "VW_a", "hero_group": "VW"}]
    contexts = ("Composite", "Single", "2T", "3T", "8T", "Dungeons-Slice")
    scores = {context: {"AR_a": 10, "VW_a": 10} for context in contexts}
    strings = {"AR_a": "NEW_AR", "VW_a": "NEW_VW"}
    source, run = root / "source", root / "confirmation"
    def write_json(path, value):
        path.write_text(json.dumps(value), encoding="utf8")
    for path, data in ((source / "finalists.json", candidates), (source / "final" / "scores.json", scores),
                       (source / "talent_strings.json", strings), (source / "catalog.json", {})):
        write_json(path, data)
    digest_file = lambda path: talent_stages.digest(path.read_bytes())
    base, settings, overrides = "class_talents=fixed\n", {"one": "settings"}, "internal/overrides.simc"
    monkeypatch.setattr(confirm_builds, "ROOT", root)
    monkeypatch.setattr(confirm_builds.talent_stages, "render_base", lambda *args: base)
    monkeypatch.setattr(confirm_builds.talent_stages, "scenarios", lambda config: {key: {"one": 1} for key in contexts})
    monkeypatch.setattr(confirm_builds.profiles, "build_settings", lambda *args: "settings")
    monkeypatch.setattr(confirm_builds, "verify_class_talents", lambda *args: None)
    shared = {
        "config": talent_stages.digest(config_bytes), "catalog": digest_file(source / "catalog.json"),
        "base": talent_stages.digest(base.encode()), "overrides": talent_stages.digest(overrides.encode()),
        "settings": talent_stages.digest(json.dumps(settings, sort_keys=True).encode()),
    }
    write_json(source / "manifest.json", {**shared, "ptr": True, "backend": "raidbots", "simc": "latest"})
    builds = confirm_builds.select_builds(candidates, scores, strings, config, 1)
    write_json(run / "manifest.json", {
        **shared, "source": str(source), "finalists": digest_file(source / "finalists.json"),
        "scores": digest_file(source / "final" / "scores.json"),
        "strings": digest_file(source / "talent_strings.json"),
        "reference_simc": digest_file(reference), "top": 1, "iterations": {"one": 50000},
        "backend": "latest",
    })
    write_json(run / "builds.json", builds)
    write_json(run / "simc_revision.json", {"revision": "abc"})
    profile = run / "jobs" / "one.simc"
    profile.write_text(confirm_builds.render_confirmation(base, builds, settings["one"], overrides), encoding="utf8")
    output = profile.with_suffix(".json")
    write_json(output, {"simbot": {"simcGitHash": "abc", "meta": {"iterations": 50000, "ptr": True}},
                        "sim": {"options": {"dbc": {"version_used": "PTR"}}, "profilesets": {"results": [
        {"name": name, "mean": 20 if name == "current_archon_single" else 10, "iterations": 5000}
        for name in builds
    ]}}})
    return SimpleNamespace(source=source, run=run, config_bytes=config_bytes, config=config,
                           reference=reference, profile=profile, output=output, write_json=write_json)


def test_confirmed_recommendations_preserve_baseline(confirmation_case):
    case = confirmation_case
    result = confirm_builds.confirmed_recommendations(
        case.source, case.run, case.config_bytes, case.config, case.reference
    )
    assert result["builds"]["archon"]["talents"]["8t"] == {"name": "Old Archon", "string": "OLD_AR"}
    assert result["builds"]["voidweaver"]["talents"]["single"]["name"] == "VW_a"


def test_confirmed_recommendations_validate_live_realm(confirmation_case):
    case = confirmation_case
    source_path = case.source / "manifest.json"
    source = json.loads(source_path.read_text(encoding="utf8"))
    source["ptr"] = False
    case.write_json(source_path, source)
    data = json.loads(case.output.read_text(encoding="utf8"))
    data["sim"]["options"]["dbc"]["version_used"] = "Live"
    case.write_json(case.output, data)
    result = confirm_builds.confirmed_recommendations(
        case.source, case.run, case.config_bytes, case.config, case.reference
    )
    assert result["builds"]["archon"]["talents"]["single"]["name"] == "Old Archon"
    data["sim"]["options"]["dbc"]["version_used"] = "PTR"
    case.write_json(case.output, data)
    with pytest.raises(ValueError, match="realm mismatch"):
        confirm_builds.confirmed_recommendations(
            case.source, case.run, case.config_bytes, case.config, case.reference
        )


@pytest.mark.parametrize("damage, error", [
    ("config", "config.yml changed"), ("source", "source scores changed"),
    ("profile", "profile changed"), ("revision", "revision mismatch"),
    ("missing", "profilesets"), ("iterations", "requested iterations changed"),
    ("remote_iterations", "requested iterations or realm mismatch"),
])
def test_confirmation_rejects_modified_inputs_and_results(confirmation_case, damage, error):
    case = confirmation_case
    if damage == "config":
        case.config_bytes += b"\n"
    elif damage == "source":
        (case.source / "final" / "scores.json").write_text("{}", encoding="utf8")
    elif damage == "profile":
        case.profile.write_text("changed", encoding="utf8")
    elif damage == "iterations":
        manifest_path = case.run / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf8"))
        manifest["iterations"]["one"] = 1
        case.write_json(manifest_path, manifest)
    else:
        data = json.loads(case.output.read_text(encoding="utf8"))
        if damage == "revision":
            data["simbot"]["simcGitHash"] = "different"
        elif damage == "remote_iterations":
            data["simbot"]["meta"]["iterations"] = 100
        else:
            data["sim"]["profilesets"]["results"].pop()
        case.write_json(case.output, data)
    with pytest.raises(ValueError, match=error):
        confirm_builds.confirmed_recommendations(
            case.source, case.run, case.config_bytes, case.config, case.reference
        )

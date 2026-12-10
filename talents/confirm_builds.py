"""Confirm staged winners, nearby contenders and current builds on Raidbots."""

import argparse
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import profiles
from internal import (
    talent_data_check,
    talent_recommendations,
    talent_reports,
    talent_stages,
)


def select_builds(candidates, scores, strings, config, top_count):
    if not isinstance(top_count, int) or isinstance(top_count, bool) or top_count < 1:
        raise ValueError("top_count must be a positive integer")
    selected = {}
    for hero in ("AR", "VW"):
        ids = [item["id"] for item in candidates if item["hero_group"] == hero]
        if not ids:
            raise ValueError(f"No {hero} finalists")
        for context, values in scores.items():
            if any(identifier not in values or not math.isfinite(values[identifier]) for identifier in ids):
                raise ValueError(f"Incomplete {hero}/{context} scores")
            for identifier in sorted(ids, key=lambda item: (-values[item], item))[:top_count]:
                if not strings.get(identifier):
                    raise ValueError(f"Missing import string for {identifier}")
                selected[identifier] = strings[identifier]
    for hero in ("archon", "voidweaver"):
        for context, build in config["builds"][hero]["talents"].items():
            identifier = f"current_{hero}_{context}"
            if not isinstance(build["string"], str) or not build["string"]:
                raise ValueError(f"Missing import string for {identifier}")
            selected[identifier] = build["string"]
    return selected


def render_confirmation(base, builds, settings, overrides):
    options = ("talents=", "class_talents=", "spec_talents=", "hero_talents=")
    inherited = "".join(line for line in base.splitlines(keepends=True)
                        if not line.lstrip().startswith(options))
    lines = [inherited, "\n"]
    for identifier, string in sorted(builds.items()):
        lines.append(f'profileset."{identifier}"+="talents={string}"\n')
    return "".join(lines) + "\n" + settings + "\n" + overrides + "\ntarget_error=0\n"


def verify_class_talents(reference, base, builds, ptr=True):
    class_lines = [line.strip() for line in base.splitlines() if line.strip().startswith("class_talents=")]
    if len(class_lines) != 1:
        raise ValueError("Expected exactly one fixed class_talents line in base profile")
    pattern = re.compile(r'<a href="[^"]*spell=(\d+)">[^<]+</a>\s*\[(\d+)\]')
    with tempfile.TemporaryDirectory(prefix="talent-class-check-") as directory:
        root = Path(directory)
        profile, html = root / "probe.simc", root / "probe.html"
        def decode(option):
            html.unlink(missing_ok=True)
            profile.write_text(
                f'ptr={int(ptr)}\npriest="check"\nlevel=90\nspec=shadow\n' + option
                + '\niterations=1\nmax_time=1\nthreads=1\n', encoding="utf8"
            )
            result = subprocess.run(
                [str(reference), str(profile), f"html={html}"],
                capture_output=True, text=True, check=False,
            )
            if result.returncode:
                raise RuntimeError(f"Class talent check failed: {result.stderr[-1000:]}")
            content = html.read_text(encoding="utf8")
            if "Priest Talents [" not in content:
                raise ValueError("SimC report is missing the Priest talent table")
            table = content.split("Priest Talents [", 1)[1].split("</table>", 1)[0]
            entries = sorted(pattern.findall(table))
            if not entries:
                raise ValueError("SimC report has an empty Priest talent table")
            return entries
        expected = decode(class_lines[0])
        checked = {}
        for name, talent_string in builds.items():
            if talent_string not in checked:
                checked[talent_string] = decode("talents=" + talent_string)
            if checked[talent_string] != expected:
                raise ValueError(f"{name} has different class talents from the fixed base")


def confirmed_data(source, run, config_bytes, config, reference):
    """Rebuild scores from saved jobs after checking source, profiles and revisions."""
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf8"))
    source_manifest = json.loads((source / "manifest.json").read_text(encoding="utf8"))
    if Path(manifest["source"]).resolve() != source.resolve():
        raise ValueError("Confirmation source does not match the requested run")
    if not isinstance(source_manifest["ptr"], bool) or source_manifest["backend"] != "raidbots":
        raise ValueError("Confirmation requires a Raidbots source run with a valid realm")
    if manifest["backend"] != source_manifest["simc"] or manifest["backend"] != config["simcBuild"]:
        raise ValueError("Confirmation backend does not match the source run")
    if talent_stages.digest(config_bytes) != manifest["config"] or manifest["config"] != source_manifest["config"]:
        raise ValueError("config.yml changed since the source run")
    inputs = {
        "finalists": source / "finalists.json",
        "scores": source / "final" / "scores.json",
        "strings": source / "talent_strings.json",
        "catalog": source / "catalog.json",
    }
    for key, path in inputs.items():
        if talent_stages.digest(path.read_bytes()) != manifest[key]:
            raise ValueError(f"Confirmation source {key} changed")
    if manifest["catalog"] != source_manifest["catalog"]:
        raise ValueError("Confirmation catalog does not match source manifest")
    if talent_stages.digest(reference.read_bytes()) != manifest["reference_simc"]:
        raise ValueError("Reference SimC changed since confirmation")
    candidates = json.loads(inputs["finalists"].read_text(encoding="utf8"))
    source_scores = json.loads(inputs["scores"].read_text(encoding="utf8"))
    strings = json.loads(inputs["strings"].read_text(encoding="utf8"))
    builds = select_builds(candidates, source_scores, strings, config, manifest["top"])
    if builds != json.loads((run / "builds.json").read_text(encoding="utf8")):
        raise ValueError("Confirmation build inputs changed")
    base = talent_stages.render_base(
        config, (ROOT / "talents" / "base.simc").read_text(encoding="utf8"),
        (ROOT / "internal" / "apl.simc").read_text(encoding="utf8"), source_manifest["ptr"],
    )
    overrides = (ROOT / "internal" / "overrides.simc").read_text(encoding="utf8")
    weights = talent_stages.scenarios(config)
    jobs = sorted({scenario for fight in weights.values() for scenario in fight})
    settings = {scenario: profiles.build_settings(scenario, False, scenario == "slice") for scenario in jobs}
    for key, value in (
        ("base", talent_stages.digest(base.encode())),
        ("overrides", talent_stages.digest(overrides.encode())),
        ("settings", talent_stages.digest(json.dumps(settings, sort_keys=True).encode())),
    ):
        if value != manifest[key] or value != source_manifest[key]:
            raise ValueError(f"Confirmation {key} changed")
    expected_iterations = {
        scenario: 100000 if scenario in ("pw_na_8", "lm_na_8", "slice") else 50000
        for scenario in jobs
    }
    if manifest["iterations"] != expected_iterations:
        raise ValueError("Confirmation scenarios or requested iterations changed")
    verify_class_talents(reference, base, builds, source_manifest["ptr"])
    revision = json.loads((run / "simc_revision.json").read_text(encoding="utf8"))["revision"]
    if not isinstance(revision, str) or not revision:
        raise ValueError("Confirmation revision is missing")
    values = {}
    for scenario in jobs:
        profile = run / "jobs" / f"{scenario}.simc"
        output = profile.with_suffix(".json")
        if profile.read_text(encoding="utf8") != render_confirmation(base, builds, settings[scenario], overrides):
            raise ValueError(f"Confirmation profile changed: {profile}")
        data = json.loads(output.read_text(encoding="utf8"))
        if data.get("simbot", {}).get("simcGitHash") != revision:
            raise ValueError(f"Confirmation revision mismatch: {output}")
        metadata = data.get("simbot", {}).get("meta", {})
        realm = data.get("sim", {}).get("options", {}).get("dbc", {}).get("version_used")
        if metadata.get("iterations") != expected_iterations[scenario] or realm != ("PTR" if source_manifest["ptr"] else "Live"):
            raise ValueError(f"Confirmation requested iterations or realm mismatch: {output}")
        results = data["sim"]["profilesets"]["results"]
        if any(not isinstance(item.get("iterations"), int) or isinstance(item["iterations"], bool)
               or not 1 <= item["iterations"] <= expected_iterations[scenario] for item in results):
            raise ValueError(f"Invalid confirmation result iterations: {output}")
        values[scenario] = talent_stages.parse_result(output, builds)
    weighted = {
        context: {identifier: sum(values[scenario][identifier] * weight
                                  for scenario, weight in parts.items())
                  for identifier in builds}
        for context, parts in weights.items()
    }
    confirmed = [item for item in candidates if item["id"] in builds]
    for hero, group in talent_recommendations.HEROES.items():
        for context, item in config["builds"][group]["talents"].items():
            identifier = f"current_{group}_{context}"
            confirmed.append({"id": identifier, "hero_group": hero, "display_name": item["name"]})
    return confirmed, weighted, builds


def confirmed_recommendations(source, run, config_bytes, config, reference):
    candidates, scores, builds = confirmed_data(source, run, config_bytes, config, reference)
    return talent_recommendations.recommend(candidates, scores, builds, config)


def write_confirmed_outputs(source, run, config_bytes, config, reference):
    candidates, scores, builds = confirmed_data(source, run, config_bytes, config, reference)
    recommendations = talent_recommendations.recommend(candidates, scores, builds, config)
    (run / "recommended-builds.yml").write_text(
        yaml.safe_dump(recommendations, sort_keys=False), encoding="utf8"
    )
    talent_reports.write_charts(run / "charts", candidates, scores, builds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--reference-simc", type=Path, required=True)
    parser.add_argument("--top", type=int, default=3, help="Finalists per hero and context")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--recommend-only", action="store_true", help="Rebuild recommendations from a completed confirmation")
    args = parser.parse_args()
    if args.execute and args.recommend_only:
        raise ValueError("--execute and --recommend-only cannot be combined")
    if Path.cwd().resolve() != ROOT:
        raise ValueError(f"Run from {ROOT}")
    source, run = args.source_run.resolve(), args.run_dir.resolve()
    if source == run:
        raise ValueError("Confirmation needs a separate run directory")
    config_bytes = (ROOT / "config.yml").read_bytes()
    source_manifest = json.loads((source / "manifest.json").read_text(encoding="utf8"))
    if talent_stages.digest(config_bytes) != source_manifest["config"]:
        raise ValueError("config.yml changed since the source run")
    if not isinstance(source_manifest["ptr"], bool):
        raise TypeError("Confirmation source has an invalid realm")
    if source_manifest["backend"] != "raidbots" or source_manifest["simc"] != profiles.config["simcBuild"]:
        raise ValueError("Confirmation requires the same Raidbots backend as the source run")
    candidates_bytes = (source / "finalists.json").read_bytes()
    scores_bytes = (source / "final" / "scores.json").read_bytes()
    strings_bytes = (source / "talent_strings.json").read_bytes()
    catalog_bytes = (source / "catalog.json").read_bytes()
    if talent_stages.digest(catalog_bytes) != source_manifest["catalog"]:
        raise ValueError("Source catalog does not match the source manifest")
    catalog = json.loads(catalog_bytes)
    if args.execute:
        talent_data_check.verify_simc(catalog["talent_metadata"], args.reference_simc.resolve(), source_manifest["ptr"])
    candidates = json.loads(candidates_bytes)
    scores = json.loads(scores_bytes)
    strings = json.loads(strings_bytes)
    config = yaml.safe_load(config_bytes)
    if args.recommend_only:
        write_confirmed_outputs(source, run, config_bytes, config, args.reference_simc.resolve())
        print(f"Confirmed recommendations: {run / 'recommended-builds.yml'}")
        return
    builds = select_builds(candidates, scores, strings, config, args.top)
    weights = talent_stages.scenarios(config)
    jobs = sorted({scenario for fight in weights.values() for scenario in fight})
    base = talent_stages.render_base(
        config, (ROOT / "talents" / "base.simc").read_text(encoding="utf8"),
        (ROOT / "internal" / "apl.simc").read_text(encoding="utf8"), source_manifest["ptr"],
    )
    overrides = (ROOT / "internal" / "overrides.simc").read_text(encoding="utf8")
    settings = {scenario: profiles.build_settings(scenario, False, scenario == "slice") for scenario in jobs}
    iterations = {scenario: 100000 if scenario in ("pw_na_8", "lm_na_8", "slice") else 50000
                  for scenario in jobs}
    identity = {
        "source": str(source), "config": talent_stages.digest(config_bytes),
        "finalists": talent_stages.digest(candidates_bytes), "scores": talent_stages.digest(scores_bytes),
        "strings": talent_stages.digest(strings_bytes), "catalog": source_manifest["catalog"],
        "base": talent_stages.digest(base.encode()), "overrides": talent_stages.digest(overrides.encode()),
        "settings": talent_stages.digest(json.dumps(settings, sort_keys=True).encode()),
        "reference_simc": talent_stages.digest(args.reference_simc.resolve().read_bytes()),
        "top": args.top, "iterations": iterations, "backend": config["simcBuild"],
        "implementation": {
            str(path.relative_to(ROOT)): talent_stages.digest(path.read_bytes())
            for path in (Path(__file__), ROOT / "internal" / "talent_stages.py", ROOT / "internal" / "talent_reports.py",
                         ROOT / "internal" / "weights.py", ROOT / "profiles.py")
        },
    }
    for field in ("base", "settings", "overrides"):
        if identity[field] != source_manifest[field]:
            raise ValueError(f"{field} changed since the source run")
    print(f"Confirmation: {len(builds)} profilesets, {len(jobs)} jobs; "
          "50,000 iterations (100,000 for 8T and DungeonSlice)", flush=True)
    if not args.execute:
        print("Planning only. Add --execute to submit.")
        return
    verify_class_talents(args.reference_simc.resolve(), base, builds, source_manifest["ptr"])
    manifest = run / "manifest.json"
    if manifest.exists():
        if json.loads(manifest.read_text(encoding="utf8")) != identity:
            raise ValueError("Confirmation inputs changed; use a new run directory")
    elif run.exists() and any(run.iterdir()):
        raise ValueError("Refusing to use a nonempty directory without a matching manifest")
    else:
        talent_stages.write_json(manifest, identity)
    talent_stages.write_json(run / "builds.json", builds)
    key = talent_stages.api_key()
    report_revision = talent_data_check.revision_warnings(
        talent_data_check.reference_revision(args.reference_simc.resolve(), source_manifest["ptr"])
    )
    values = {}
    for scenario in jobs:
        profile = run / "jobs" / f"{scenario}.simc"
        result = profile.with_suffix(".json")
        content = render_confirmation(base, builds, settings[scenario], overrides)
        profile.parent.mkdir(parents=True, exist_ok=True)
        if profile.exists() and profile.read_text(encoding="utf8") != content:
            raise ValueError(f"Confirmation job changed: {profile}")
        if not profile.exists():
            profile.write_text(content, encoding="utf8")
        if not result.exists():
            print(f"Submitting {scenario}: {iterations[scenario]} iterations", flush=True)
            talent_stages.remote_sim(config["raidbots"]["apiUrlBase"], key, config["simcBuild"],
                                     profile, result, iterations[scenario],
                                     int(config["raidbots"]["retryInterval"]))
        revision = talent_stages.verify_remote_revision(run, result, allow_drift=False)
        report_revision(revision)
        values[scenario] = talent_stages.parse_result(result, builds)
    weighted = {
        context: {identifier: sum(values[scenario][identifier] * weight
                                  for scenario, weight in parts.items())
                  for identifier in builds}
        for context, parts in weights.items()
    }
    talent_stages.write_json(run / "scores.json", weighted)
    talent_stages.write_reports(run / "results", weighted)
    write_confirmed_outputs(source, run, config_bytes, config, args.reference_simc.resolve())
    print(f"Confirmation complete: {run}", flush=True)


if __name__ == "__main__":
    main()

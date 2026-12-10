"""Run a generated talent catalog through configurable simulation stages."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import profiles
from internal import talent_data_check, talent_recommendations, talent_stages
from talents import confirm_builds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, help="Reuse an existing generated catalog")
    parser.add_argument("--data", type=Path, help="Local talent JSON used when generating a catalog")
    parser.add_argument("--overlay", type=Path, help="Reviewed talent snapshot corrections")
    parser.add_argument("--search", type=Path, default=ROOT / "talents" / "search.yml")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--stages", type=Path, default=ROOT / "talents" / "stages.yml")
    parser.add_argument("--ptr", action="store_true")
    parser.add_argument("--apl", action="store_true")
    backend = parser.add_mutually_exclusive_group(required=True)
    backend.add_argument("--simc", type=Path, help="Local SimC executable")
    backend.add_argument("--raidbots", action="store_true")
    parser.add_argument("--execute", action="store_true", help="Run jobs; without this, only plan")
    parser.add_argument("--confirm", action="store_true", help="Run confirmation with protected current builds after staging")
    parser.add_argument("--reference-simc", type=Path, help="Local SimC to check talent metadata for Raidbots")
    parser.add_argument("--allow-unverified-talent-data", action="store_true")
    parser.add_argument(
        "--reuse-jobs-from",
        type=Path,
        help="Copy identical completed jobs (same inputs and iterations) from an earlier run directory",
    )
    parser.add_argument(
        "--strict-revision",
        action="store_true",
        help="Stop if Raidbots' latest SimC revision changes mid-run (default: record and continue)",
    )
    parser.add_argument(
        "--accept-code-changes",
        action="store_true",
        help="Resume after pipeline code changed; updates only the manifest's code hashes (backup kept)",
    )
    args = parser.parse_args()
    if args.confirm and (not args.raidbots or not args.apl or not args.reference_simc):
        raise ValueError("--confirm requires --raidbots, --apl and --reference-simc")
    if Path.cwd().resolve() != ROOT:
        raise ValueError(f"Run this command from the repository root: {ROOT}")

    if args.catalog and args.data:
        raise ValueError("--data cannot be used with an existing --catalog")
    if args.catalog and args.overlay:
        raise ValueError("--overlay cannot be used with an existing --catalog")
    reference = args.simc or args.reference_simc
    if args.execute and not reference:
        raise ValueError("Raidbots execution requires --reference-simc to check talent metadata")
    run_dir = args.run_dir.resolve()
    catalog_path = args.catalog.resolve() if args.catalog else run_dir / "catalog.json"
    if args.confirm and catalog_path != run_dir / "catalog.json":
        raise ValueError("--confirm requires the catalog in the run directory")
    if args.confirm and args.allow_unverified_talent_data:
        raise ValueError("--confirm requires verified talent data")
    if not catalog_path.exists() and not args.catalog:
        if run_dir.exists() and any(run_dir.iterdir()):
            raise ValueError("Refusing to generate a catalog in a nonempty run directory")
        command = [sys.executable, str(ROOT / "talents" / "generate.py"), "--config", str(args.search)]
        if args.data:
            command.extend(["--data", str(args.data)])
        if args.overlay:
            command.extend(["--overlay", str(args.overlay)])
        if args.ptr:
            command.append("--ptr")
        if args.execute and reference:
            command.extend(["--verify-simc", str(reference.resolve())])
            if args.allow_unverified_talent_data:
                command.append("--allow-unverified-talent-data")
        if args.execute:
            command.extend(["--output", str(catalog_path)])
        subprocess.run(command, cwd=ROOT, check=True)
    if catalog_path.exists():
        catalog_bytes = catalog_path.read_bytes()
        catalog = json.loads(catalog_bytes)
        if catalog.get("schema_version") != 1 or "paired_spec_choice_ids" not in catalog:
            raise ValueError("Regenerate the catalog with the current talent generator")
        if args.execute:
            if catalog.get("talent_metadata_version") != 2:
                raise ValueError("Catalog lacks current talent metadata; regenerate it before executing")
            try:
                talent_data_check.verify_simc(catalog["talent_metadata"], reference.resolve(), args.ptr)
            except talent_data_check.TalentDataMismatch as error:
                if not args.allow_unverified_talent_data:
                    raise
                print(f"WARNING: {error}", file=sys.stderr)
        source = catalog.get("talent_data_source", "")
        if source.startswith("https://mimiron.raidbots.com/static/data/"):
            expected = "/ptr/" if args.ptr else "/live/"
            if expected not in source:
                raise ValueError("Catalog talent data realm does not match --ptr")
        if not args.catalog:
            if catalog["config_sha256"] != talent_stages.digest(args.search.read_bytes()):
                raise ValueError("Search configuration changed; choose a new run directory")
            if args.data and catalog["talent_data_sha256"] != talent_stages.digest(args.data.read_bytes()):
                raise ValueError("Talent data changed; choose a new run directory")
            overlay_hash = talent_stages.digest(args.overlay.read_bytes()) if args.overlay else None
            if catalog.get("talent_overlay_sha256") != overlay_hash:
                raise ValueError("Talent overlay changed; choose a new run directory")
        size = len(catalog["candidates"])
    elif args.catalog:
        raise FileNotFoundError(f"Catalog not found: {catalog_path}")
    else:
        catalog = None
        catalog_bytes = b""
        size = yaml.safe_load(args.search.read_bytes())["budget"]
    stage_bytes = args.stages.read_bytes()
    stage_config = yaml.safe_load(stage_bytes)
    talent_stages.validate_stages(stage_config)
    if args.confirm and (stage_config["stages"][-1]["name"] != "final" or stage_config.get("dungeon_scenarios")):
        raise ValueError("--confirm requires a final stage named 'final' and no extra dungeon scenarios")
    if args.raidbots and any(stage["iterations"] < 5000 for stage in stage_config["stages"]):
        raise ValueError(
            "Raidbots rejected 1,000 iterations; use at least 5,000 per stage or use local SimC"
        )
    config = profiles.config
    dungeon_scenarios = stage_config.get("dungeon_scenarios", {})
    if not isinstance(dungeon_scenarios, dict):
        raise TypeError("dungeon_scenarios must map names to SimC settings")
    weights = talent_stages.scenarios(config, dungeon_scenarios)
    jobs = sorted({scenario for fight in weights.values() for scenario in fight})
    settings = {
        scenario: (
            dungeon_scenarios[scenario[len("dungeon_extra_"):]]
            if scenario.startswith("dungeon_extra_")
            else profiles.build_settings(scenario, False, scenario == "slice")
        )
        for scenario in jobs
    }
    base_source = (ROOT / "talents" / "base.simc").read_text(encoding="utf8")
    apl = (ROOT / "internal" / "apl.simc").read_text(encoding="utf8") if args.apl else "default_actions=1"
    base = talent_stages.render_base(config, base_source, apl, args.ptr)
    overrides = (ROOT / "internal" / "overrides.simc").read_text(encoding="utf8")
    if args.confirm and args.execute:
        current = {
            f"current_{hero}_{context}": build["string"]
            for hero in ("archon", "voidweaver")
            for context, build in config["builds"][hero]["talents"].items()
        }
        confirm_builds.verify_class_talents(reference.resolve(), base, current, args.ptr)
    executable = args.simc.resolve() if args.simc else None
    if executable and not executable.is_file():
        raise FileNotFoundError(f"SimC executable not found: {executable}")
    identity = {
        "catalog": talent_stages.digest(catalog_bytes),
        "stage_config": talent_stages.digest(stage_bytes),
        "config": talent_stages.digest((ROOT / "config.yml").read_bytes()),
        "base": talent_stages.digest(base.encode()),
        "settings": talent_stages.digest(json.dumps(settings, sort_keys=True).encode()),
        "overrides": talent_stages.digest(overrides.encode()),
        "ptr": args.ptr,
        "backend": "local" if executable else "raidbots",
        "simc": talent_stages.digest(executable.read_bytes()) if executable else config["simcBuild"],
        "reference_simc": talent_stages.digest(reference.resolve().read_bytes()) if reference else None,
        "allow_unverified_talent_data": args.allow_unverified_talent_data,
        "implementation": {
            str(path.relative_to(ROOT)): talent_stages.digest(path.read_bytes())
            for path in (
                ROOT / "talents" / "staged.py",
                ROOT / "internal" / "talent_stages.py",
                ROOT / "internal" / "talent_promotion.py",
                ROOT / "internal" / "talent_data_check.py",
                ROOT / "internal" / "talent_recommendations.py",
                ROOT / "internal" / "weights.py",
                ROOT / "profiles.py",
            )
        },
    }
    qualifier = "up to " if catalog is None else ""
    print(f"Candidates: {qualifier}{size:,}; scenarios: {len(jobs)}; batch size: {stage_config['batch_size']:,}")
    for stage in stage_config["stages"]:
        batches = (size + stage_config["batch_size"] - 1) // stage_config["batch_size"]
        stage_jobs = len(stage["scenarios"]) if "scenarios" in stage else len(jobs)
        print(f"{stage['name']}: up to {size:,} builds, {batches * stage_jobs:,} jobs, {stage['iterations']:,} iterations")
        size = min(size, stage.get("promote", size))
    import_iterations = 1 if executable else 5000
    print(f"Import strings: up to {(size + 198) // 199:,} additional {import_iterations:,}-iteration jobs")
    if args.confirm:
        print(f"Confirmation: {len(jobs)} additional scenario jobs; current builds are included without elimination")
    if not executable:
        print("Raidbots uses its default target error; target_error=0 is removed from submitted profiles.")
    if not args.execute:
        print("Planning only. Add --execute to submit simulations.")
        return

    reuse_dir = None
    if args.reuse_jobs_from:
        reuse_dir = args.reuse_jobs_from.resolve()
        previous = json.loads((reuse_dir / "manifest.json").read_text(encoding="utf8"))
        compared = ("catalog", "config", "base", "settings", "overrides", "ptr", "backend", "simc")
        differences = [key for key in compared if previous.get(key) != identity[key]]
        if differences:
            raise ValueError(f"Cannot reuse jobs from {reuse_dir}: {', '.join(differences)} differ")

    manifest = run_dir / "manifest.json"
    if manifest.exists():
        stored = json.loads(manifest.read_text(encoding="utf8"))
        if stored != identity:
            others = [key for key in identity if key != "implementation" and stored.get(key) != identity[key]]
            if others or set(stored.get("implementation", {})) != set(identity["implementation"]):
                raise ValueError(f"Run inputs changed ({', '.join(others) or 'code files'}); choose a new run directory")
            changed = [
                name for name, digest in identity["implementation"].items()
                if stored["implementation"][name] != digest
            ]
            if not args.accept_code_changes:
                raise ValueError(
                    f"Pipeline code changed since this run started: {', '.join(changed)}. "
                    "Review the changes, then rerun with --accept-code-changes to continue."
                )
            (run_dir / "manifest.json.bak").write_bytes(manifest.read_bytes())
            talent_stages.write_json(manifest, identity)
            print(f"Accepted code changes: {', '.join(changed)}")
    elif run_dir.exists() and any(path.resolve() != catalog_path for path in run_dir.iterdir()):
        raise ValueError("Refusing to use a nonempty directory without a matching manifest")
    else:
        talent_stages.write_json(manifest, identity)
    if args.confirm and not args.ptr:
        sample = [next(item for item in catalog["candidates"] if item["hero_group"] == hero)
                  for hero in ("AR", "VW")]
        profile = run_dir / "live-preflight.simc"
        output = run_dir / "live-preflight.json"
        content = talent_stages.render_job(base, sample, settings[jobs[0]], overrides)
        if profile.exists() and profile.read_text(encoding="utf8") != content:
            raise ValueError(f"Live preflight profile changed: {profile}")
        profile.write_text(content, encoding="utf8")
        print("Checking live gear, APL and representative builds with local SimC before Raidbots jobs.", flush=True)
        talent_stages.local_sim(reference.resolve(), profile, output, 5)
        talent_stages.parse_result(output, [item["id"] for item in sample])
    if executable:
        def run(profile, output, iterations):
            talent_stages.local_sim(executable, profile, output, iterations)
        validate_output = None
    else:
        key = talent_stages.api_key()
        report_revision = talent_data_check.revision_warnings(
            talent_data_check.reference_revision(reference.resolve(), args.ptr)
        )

        def run(profile, output, iterations):
            talent_stages.remote_sim(
                config["raidbots"]["apiUrlBase"],
                key,
                config["simcBuild"],
                profile,
                output,
                iterations,
                int(config["raidbots"]["retryInterval"]),
            )
        def validate_output(output):
            revision = talent_stages.verify_remote_revision(run_dir, output, not args.strict_revision)
            report_revision(revision)
    finalists = talent_stages.run_stages(
        run_dir, catalog, stage_config, weights, base, settings, overrides, run,
        validate_output, reuse_dir,
    )
    talent_stages.write_json(run_dir / "finalists.json", finalists)
    strings = talent_stages.export_talent_strings(
        run_dir, finalists, base, overrides, run, validate_output, iterations=import_iterations
    )
    final_scores = json.loads(
        (run_dir / stage_config["stages"][-1]["name"] / "scores.json").read_text(encoding="utf8")
    )
    recommendations = talent_recommendations.recommend(finalists, final_scores, strings, config)
    (run_dir / "recommended-builds.yml").write_text(
        yaml.safe_dump(recommendations, sort_keys=False), encoding="utf8"
    )
    revisions_path = run_dir / "simc_revisions.json"
    if revisions_path.exists():
        revisions = json.loads(revisions_path.read_text(encoding="utf8"))
        counts = {}
        for revision in revisions.values():
            counts[revision[:8]] = counts.get(revision[:8], 0) + 1
        if len(counts) > 1:
            print(f"WARNING: results span SimC revisions {counts}; see {revisions_path}")
    print(f"Completed {len(finalists):,} finalists with import strings. Results: {run_dir}")
    if args.confirm:
        confirmation_dir = run_dir.with_name(run_dir.name + "-confirm")
        command = [
            sys.executable, str(ROOT / "talents" / "confirm_builds.py"),
            "--source-run", str(run_dir), "--run-dir", str(confirmation_dir),
            "--reference-simc", str(reference.resolve()), "--execute",
        ]
        subprocess.run(command, cwd=ROOT, check=True)


if __name__ == "__main__":
    main()

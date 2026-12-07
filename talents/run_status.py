"""Read-only progress report for a staged talent run (safe to run while it is running)."""

import argparse
import json
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml

API = "https://mimiron.raidbots.com/api/job/"


def plan(run_dir, stages_path, scenario_count):
    catalog = json.loads((run_dir / "catalog.json").read_text(encoding="utf8"))
    config = yaml.safe_load(stages_path.read_text(encoding="utf8"))
    size, totals = len(catalog["candidates"]), {}
    for stage in config["stages"]:
        batches = -(-size // config["batch_size"])
        totals[stage["name"]] = batches * len(stage.get("scenarios", range(scenario_count)))
        size = min(size, stage.get("promote", size))
    return totals


def report(run_dir, stages_path, scenario_count):
    totals = plan(run_dir, stages_path, scenario_count)
    durations, done_total = [], 0
    lines = [f"--- {datetime.now(timezone.utc).astimezone():%Y-%m-%d %H:%M:%S} ---"]
    for stage, total in totals.items():
        jobs = run_dir / stage / "jobs"
        results = [p for p in jobs.glob("batch_*.json") if not p.name.endswith(".job.json")] if jobs.exists() else []
        done_total += len(results)
        for result in results:
            submitted = result.with_suffix(".job.json")
            if submitted.exists():
                durations.append(result.stat().st_mtime - submitted.stat().st_mtime)
        lines.append(f"{stage}: {len(results)}/{total} jobs done")
    pending = [
        p for p in run_dir.glob("*/jobs/*.job.json") if not p.with_name(p.name[: -len(".job.json")] + ".json").exists()
    ]
    for job in pending:
        sim_id = json.loads(job.read_text(encoding="utf8"))["sim_id"]
        try:
            state = requests.get(API + sim_id, timeout=30).json().get("job", {})
            lines.append(f"in flight: {job.name[:-9]} {state.get('state')} {state.get('progress')}%")
        except (requests.RequestException, ValueError):
            lines.append(f"in flight: {job.name[:-9]} (status unavailable)")
    if durations:
        median = statistics.median(durations)
        remaining = sum(totals.values()) - done_total
        lines.append(
            f"per-job: median {median / 60:.1f} min, max {max(durations) / 60:.1f} min "
            f"(last {min(len(durations), 5)}: {statistics.mean(durations[-5:]) / 60:.1f} min)"
        )
        lines.append(
            f"remaining {remaining} jobs; ETA at median pace ~{timedelta(seconds=int(median * remaining))} "
            f"(later stages use more iterations, so expect slower)"
        )
    revisions = run_dir / "screen" / "simc_revisions.json"
    if revisions.exists():
        lines.append(f"simc revisions seen: {sorted(set(json.loads(revisions.read_text(encoding='utf8')).values()))}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=Path("talents/runs/panel-ptr"))
    parser.add_argument("--stages", type=Path, default=Path("talents/panel-raidbots-stages.yml"))
    parser.add_argument("--scenarios", type=int, default=20, help="Scenario jobs in non-panel stages")
    parser.add_argument("--watch", type=float, metavar="MINUTES", help="Repeat every N minutes (Ctrl+C to stop)")
    parser.add_argument("--log", type=Path, help="Also append reports to this file")
    args = parser.parse_args()
    while True:
        text = report(args.run_dir.resolve(), args.stages, args.scenarios)
        print(text, flush=True)
        if args.log:
            with args.log.open("a", encoding="utf8") as file:
                file.write(text + "\n")
        if not args.watch:
            break
        time.sleep(args.watch * 60)


if __name__ == "__main__":
    main()

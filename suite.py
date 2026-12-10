"""run full suite of sims"""

import argparse
import csv
import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

with open("config.yml", "r", encoding="utf8") as ymlfile:
    config = yaml.load(ymlfile, Loader=yaml.FullLoader)


def call_process(process_args):
    """runs a process and constantly monitors for output"""
    subprocess.check_call(process_args, stdout=sys.stdout, stderr=subprocess.STDOUT)


def update_state(directory, sim_type, output_file, script):
    """updates state text file"""
    with open(output_file, "a+", encoding="utf8") as file:
        file.write(f"{directory},{sim_type},{script},\n")
        file.close()


def check_state(sim_dir, sim_type, output_file, script):
    """opens state file to see if the sim has been ran yet"""
    with open(output_file, "r", encoding="utf8") as file:
        sims = csv.reader(file, delimiter=",")
        for row in sims:
            if len(row) == 0:
                continue
            if row[0] == sim_dir and row[1] == sim_type and row[2] == script:
                return False
    return True


def generate_args(sim_dir, sim_type, script, args):
    """generates arguments for each script based on input"""
    arguments = ["python", script, sim_dir]

    if sim_type == "dungeons":
        arguments.append("--dungeons")

    if args.ptr:
        arguments.append("--ptr")

    if args.apl:
        arguments.append("--apl")

    if args.local:
        arguments.append("--local")

    if args.local:
        arguments.append("--auto_download")

    return arguments


def run_suite(sim_dir, sim_type, output_file, sim, args):
    """helper function to orchestrate other calls"""
    if check_state(sim_dir, sim_type, output_file, "profiles"):
        call_process(generate_args(sim_dir, sim_type, "profiles.py", args))
        update_state(sim_dir, sim_type, output_file, "profiles")

    if check_state(sim_dir, sim_type, output_file, "sim"):
        print(f"Running sim suite for {sim} - {sim_type}")
        call_process(generate_args(sim_dir, sim_type, "sim.py", args))
        update_state(sim_dir, sim_type, output_file, "sim")

def run_talent_suite(args, parser):
    """Run the staged search and confirmation without touching legacy suite state."""
    if args.dungeons or args.composite or args.trinkets or args.local or args.auto_download or args.exclude is not None:
        parser.error("--talents runs the complete Raidbots panel; --exclude, fight filters, --local and --auto_download are unsupported")
    reference = args.reference_simc or os.environ.get("SIMC_PATH")
    if not reference and importlib.util.find_spec("local_secrets") is not None:
        local_secrets = importlib.import_module("local_secrets")
        reference = getattr(local_secrets, "reference_simc", None)
        if reference is not None and (not isinstance(reference, str) or not reference.strip()):
            parser.error("local_secrets.reference_simc must be a nonempty executable path")
    reference = reference or shutil.which("simc")
    if not reference:
        parser.error("--talents requires --reference-simc PATH, SIMC_PATH, local_secrets.reference_simc, or simc on PATH")
    reference = Path(reference).resolve()
    if not reference.is_file():
        parser.error(f"Reference SimC not found: {reference}")
    realm = "ptr" if args.ptr else "live"
    if args.talent_run_dir:
        run_dir = Path(args.talent_run_dir)
        if args.fresh and run_dir.exists():
            parser.error("--fresh with --talent-run-dir requires a path that does not exist")
    elif args.fresh:
        run_dir = Path("talents") / "runs" / f"suite-{realm}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S-%f}"
    else:
        run_dir = Path("talents") / "runs" / f"suite-{realm}"
    command = [
        sys.executable, "-u", "talents/staged.py", "--run-dir", str(run_dir),
        "--search", f"talents/search{'-live' if not args.ptr else ''}.yml",
        "--stages", "talents/panel-raidbots-stages.yml", "--apl", "--raidbots",
        "--reference-simc", str(reference), "--confirm",
    ]
    if args.ptr:
        command.extend(["--ptr", "--overlay", "talents/ptr-overlay.yml"])
    if args.talent_accept_code_changes:
        command.append("--accept-code-changes")
    if not args.talent_plan:
        command.append("--execute")
    print(f"Talent suite directory: {run_dir}", flush=True)
    call_process(command)
    if not args.talent_plan:
        confirmation = run_dir.with_name(run_dir.name + "-confirm")
        if not args.talent_no_publish:
            call_process([
                sys.executable, "-u", "talents/publish_reports.py", "--source-run", str(run_dir),
                "--confirmation", str(confirmation), "--reference-simc", str(reference), "--publish",
            ])
        else:
            print(
                f"Chart publication skipped. Publish after review: {sys.executable} talents/publish_reports.py "
                f"--source-run \"{run_dir}\" --confirmation \"{confirmation}\" "
                f"--reference-simc \"{reference}\" --publish",
                flush=True,
            )
        print(
            f"Confirmed recommendations: {confirmation / 'recommended-builds.yml'}.\n"
            f"Charts: {confirmation / 'charts'}.",
            flush=True,
        )
        if args.talent_no_apply or args.talent_no_publish:
            print(
                f"Config update skipped. Preview changes: {sys.executable} talents/apply_builds.py "
                f"--run-dir \"{run_dir}\" --confirmation \"{confirmation}\" "
                f"--reference-simc \"{reference}\"",
                flush=True,
            )
        else:
            call_process([
                sys.executable, "-u", "talents/apply_builds.py", "--run-dir", str(run_dir),
                "--confirmation", str(confirmation), "--reference-simc", str(reference), "--apply",
            ])


def main():
    """main function, runs sim suite"""
    output_file = "internal/suite.csv"

    parser = argparse.ArgumentParser(description="Sims full sim suite")
    parser.add_argument(
        "--exclude",
        help="Exclude certain sim folders from the suite run",
        choices=config["sims"].keys(),
        default=None,
        nargs="+",
        required=False,
    )
    parser.add_argument("--fresh", help="restart suite from start", action="store_true")
    parser.add_argument(
        "--ptr", help="indicate if the sim should use ptr data.", action="store_true"
    )
    parser.add_argument(
        "--dungeons", help="only run the dungeon suite", action="store_true"
    )
    parser.add_argument(
        "--composite", help="only run the composite suite", action="store_true"
    )
    parser.add_argument(
        "--trinkets", help="only run trinkets and trinket-combos", action="store_true"
    )
    parser.add_argument(
        "--apl",
        help="indicate if the sim should use the custom apl.",
        action="store_true",
    )
    parser.add_argument(
        "--local",
        help="indicate if the sim should run locally (not recommended)",
        action="store_true",
    )
    parser.add_argument(
        "--auto_download",
        help="if local enabled will grab the latest simc package",
        action="store_true",
    )
    parser.add_argument(
        "--talents", help="only run talent folders", action="store_true"
    )
    parser.add_argument("--reference-simc", help="SimC executable for staged talent metadata and class checks")
    parser.add_argument("--talent-run-dir", help="Talent run directory (reuse to resume)")
    parser.add_argument("--talent-plan", help="Plan talent jobs without submitting", action="store_true")
    parser.add_argument("--talent-no-publish", help="Do not publish charts or apply builds automatically", action="store_true")
    parser.add_argument("--talent-no-apply", help="Do not automatically apply confirmed builds to config.yml", action="store_true")
    parser.add_argument("--talent-accept-code-changes", help="Resume after reviewing staged pipeline changes", action="store_true")
    args = parser.parse_args()

    if args.talents:
        run_talent_suite(args, parser)
        return
    if args.reference_simc or args.talent_run_dir or args.talent_plan or args.talent_no_publish or args.talent_no_apply or args.talent_accept_code_changes:
        parser.error("Talent-specific options require --talents")
    if args.exclude is None:
        args.exclude = ["apl"]

    if args.fresh or not os.path.exists(output_file):
        with open(output_file, "w", encoding="utf8") as file:
            file.write("dir,type,sim,\n")
            file.close()

    for sim in config["sims"]:
        if sim in ("talents", "talents-top"):
            continue
        if args.trinkets:
            if sim not in ["trinkets", "trinket-combos"]:
                continue
        elif sim in args.exclude:
            continue
        sim_dir = f"{sim}/"

        # By default run Composite and Dungeons suite
        # Can pass in --dungeons to ONLY run the Dungeons suite
        # Can pass in --composite to ONLY run the Composite suite
        if not args.dungeons:
            run_suite(sim_dir, "composite", output_file, sim, args)
        if not args.composite:
            run_suite(sim_dir, "dungeons", output_file, sim, args)


if __name__ == "__main__":
    main()

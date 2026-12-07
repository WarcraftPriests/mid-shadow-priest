"""Preview or publish verified confirmation charts."""

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from internal import talent_reports
from talents import confirm_builds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", type=Path, required=True)
    parser.add_argument("--confirmation", type=Path, required=True)
    parser.add_argument("--reference-simc", type=Path, required=True)
    parser.add_argument("--publish", action="store_true", help="Update published talent results after review")
    args = parser.parse_args()
    if Path.cwd().resolve() != ROOT:
        raise ValueError(f"Run from {ROOT}")
    config_bytes = (ROOT / "config.yml").read_bytes()
    candidates, scores, builds = confirm_builds.confirmed_data(
        args.source_run.resolve(), args.confirmation.resolve(), config_bytes,
        yaml.safe_load(config_bytes), args.reference_simc.resolve(),
    )
    charts = args.confirmation.resolve() / "charts"
    files = talent_reports.write_charts(charts, candidates, scores, builds)
    destination = ROOT / "talents" / "results"
    print(f"Review charts in {charts}. Increase percentages are relative to the overall chart leader.")
    if not args.publish:
        print(f"Preview only; add --publish to update {destination}.")
        return
    destination.mkdir(parents=True, exist_ok=True)
    for source in files:
        target = destination / source.name
        temporary = target.with_suffix(target.suffix + ".talent-update.tmp")
        file = temporary.open("xb")
        try:
            with file:
                file.write(source.read_bytes())
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    print(f"Published {len(files)} chart files to {destination}; unrelated historical files were not removed.")


if __name__ == "__main__":
    main()

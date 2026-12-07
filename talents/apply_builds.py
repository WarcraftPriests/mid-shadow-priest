"""Preview or apply scenario-specific finalists to config.yml."""

import argparse
import difflib
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from internal import talent_recommendations, talent_stages
from talents import confirm_builds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--final-stage", default="final")
    parser.add_argument("--confirmation", type=Path, help="Use verified confirmation results instead of stage scores")
    parser.add_argument("--reference-simc", type=Path, help="SimC used to verify fixed class talents")
    parser.add_argument("--allow-unconfirmed", action="store_true", help="Allow applying stage-only recommendations")
    parser.add_argument("--apply", action="store_true", help="Update config.yml after preview")
    args = parser.parse_args()
    if args.apply and not args.confirmation and not args.allow_unconfirmed:
        raise ValueError("Applying unconfirmed recommendations requires --allow-unconfirmed")
    directory = args.run_dir.resolve()
    config_path = ROOT / "config.yml"
    original = config_path.read_bytes()
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf8"))
    if talent_stages.digest(original) != manifest["config"]:
        raise ValueError("config.yml changed since the run; review and start a new run")
    stage = args.final_stage
    if not stage or not stage.replace("_", "").replace("-", "").isalnum():
        raise ValueError("Invalid final stage name")
    candidates = json.loads((directory / "finalists.json").read_text(encoding="utf8"))
    scores = json.loads((directory / stage / "scores.json").read_text(encoding="utf8"))
    strings = json.loads((directory / "talent_strings.json").read_text(encoding="utf8"))
    if args.confirmation:
        if not args.reference_simc:
            raise ValueError("--confirmation requires --reference-simc")
        recommendations = confirm_builds.confirmed_recommendations(
            directory, args.confirmation.resolve(), original, yaml.safe_load(original),
            args.reference_simc.resolve(),
        )
    else:
        recommendations = talent_recommendations.recommend(
            candidates, scores, strings, yaml.safe_load(original)
        )
        print("WARNING: using unconfirmed stage scores; current builds are not protected.")
    before = original.decode("utf8")
    after = talent_recommendations.replace_build_scalars(before, recommendations)
    print("".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile="config.yml", tofile="config.yml (proposed)",
    )))
    if not args.apply:
        print("Preview only; add --apply to update the talent fields.")
        return
    if config_path.read_bytes() != original:
        raise ValueError("config.yml changed during preview; refusing to overwrite it")
    temporary = config_path.with_suffix(".yml.talent-update.tmp")
    file = temporary.open("x", encoding="utf8", newline="")
    try:
        with file:
            file.write(after)
        temporary.replace(config_path)
    finally:
        temporary.unlink(missing_ok=True)
    print("Updated config.yml talent names and strings.")


if __name__ == "__main__":
    main()

"""Inspect or generate a reproducible Shadow Priest talent build catalog."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from internal import talent_data_check, talent_overlay, talent_search
from internal.talent_promotion import pair_key

GENERATOR_REVISION = "19f2f3eede6ca25c8e8d1767faa46c2c845e7734"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "talents" / "search.yml")
    parser.add_argument("--data", type=Path, help="Local Raidbots talents JSON snapshot")
    parser.add_argument("--ptr", action="store_true", help="Download PTR instead of live data")
    parser.add_argument("--verify-simc", type=Path, help="Compare snapshot metadata to this SimC executable")
    parser.add_argument("--allow-unverified-talent-data", action="store_true")
    parser.add_argument("--overlay", type=Path, help="Apply a reviewed snapshot correction file")
    parser.add_argument(
        "--output",
        type=Path,
        help="Create a catalog at this new path; without it, only show counts",
    )
    args = parser.parse_args()

    config_bytes = args.config.read_bytes()
    config = yaml.safe_load(config_bytes)
    if "seed_builds" in config and not isinstance(config["seed_builds"], list):
        raise TypeError("seed_builds must be a list")
    if args.data:
        data_bytes = args.data.read_bytes()
        source = str(args.data.resolve())
    else:
        realm = "ptr" if args.ptr else "live"
        source = f"https://mimiron.raidbots.com/static/data/{realm}/talents.json"
        response = requests.get(source, timeout=60)
        response.raise_for_status()
        data_bytes = response.content

    data = json.loads(data_bytes)
    overlay_bytes = args.overlay.read_bytes() if args.overlay else b""
    if args.overlay:
        data, changes = talent_overlay.apply_overlay(data, yaml.safe_load(overlay_bytes))
        print(f"Applied overlay {args.overlay}: {len(changes)} corrections")
        for change in changes:
            print(f"  {change}")
    metadata = talent_data_check.snapshot_metadata(data)
    if args.verify_simc:
        try:
            talent_data_check.verify_simc(metadata, args.verify_simc, args.ptr)
        except talent_data_check.TalentDataMismatch as error:
            if not args.allow_unverified_talent_data:
                raise
            print(f"WARNING: {error}", file=sys.stderr)
    shadow, prepared = talent_search.prepare_search(data, config)
    for name, group in sorted(prepared.items()):
        qualifier = " (before dependencies)" if group["dependencies"] else ""
        print(f"{name}: {group['upper_bound']:,} spec/hero combinations{qualifier}")
    print(f"Sampling budget: {config['budget']:,} combined builds; seed: {config['seed']}")
    if not args.output:
        return
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite {args.output}")
    candidates, summary = talent_search.sample_catalog(
        shadow, prepared, config["budget"], config["seed"], config["max_attempt_factor"],
        config.get("exploration_percent", 0), config.get("seed_builds", []),
    )
    for name, result in summary.items():
        print(
            f"{name}: selected {result['accepted']:,} of {result['quota']:,} requested "
            f"after checking {result['attempts']:,} combinations"
        )
        for pool, details in result["pools"].items():
            print(
                f"  {pool}: {details['accepted']:,} of {details['quota']:,} "
                f"({details['seeded']:,} seeded builds including paired variants)"
            )
            for label, count in details["strata"].items():
                print(f"    {label}: {count:,}")
        distinct = {
            pair_key(item, prepared[name]["pairs"], prepared[name]["hero_pairs"])
            for item in candidates if item["hero_group"] == name
        }
        print(f"  Distinct allocations ignoring configured choices: {len(distinct):,}")
    catalog = {
        "schema_version": 1,
        "search_algorithm_version": 5,
        "python_version": sys.version.split()[0],
        "generator_revision": GENERATOR_REVISION,
        "talent_data_source": source,
        "talent_data_sha256": hashlib.sha256(data_bytes).hexdigest(),
        "talent_overlay_source": str(args.overlay.resolve()) if args.overlay else None,
        "talent_overlay_sha256": hashlib.sha256(overlay_bytes).hexdigest() if args.overlay else None,
        "talent_metadata": metadata,
        "talent_metadata_version": 2,
        "config_sha256": hashlib.sha256(config_bytes).hexdigest(),
        "seed": config["seed"],
        "paired_spec_choice_ids": next(iter(prepared.values()))["pairs"],
        "paired_hero_choice_ids": [
            pair for group in prepared.values() for pair in group["hero_pairs"]
        ],
        "summary": summary,
        "candidates": candidates,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8") as file:
        json.dump(catalog, file, separators=(",", ":"))
        file.write("\n")
    print(f"Wrote {len(candidates):,} candidates to {args.output}")


if __name__ == "__main__":
    main()

"""Stage-based execution for a generated talent catalog."""

import csv
import hashlib
import json
import math
import os
import shutil
import subprocess
import time
from collections import Counter, defaultdict

import requests

from internal.talent_promotion import pair_key, promote
from internal.weights import find_weights


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, separators=(",", ":")) + "\n", encoding="utf8")
    temporary.replace(path)


def scenarios(config, dungeon_scenarios=None):
    council_keys = {3: "threeTargetWeights", 4: "fourTargetWeights"}
    if config["councilTargets"] not in council_keys:
        raise ValueError("Staged sims support 3 or 4 council targets")
    weight_keys = {
        "Composite": "compositeWeights",
        "Single": "singleTargetWeights",
        "2T": "twoTargetWeights",
        f"{config['councilTargets']}T": council_keys[config["councilTargets"]],
        "8T": "eightTargetWeights",
    }
    weights = {}
    for label, key in weight_keys.items():
        values = find_weights(config[key])
        if values is None:
            raise ValueError(f"Unknown weights for {label}: {config[key]}")
        weights[label] = {name: weight for name, weight in values.items() if weight}
        total = sum(weights[label].values())
        if not weights[label] or total <= 0 or any(weight < 0 for weight in weights[label].values()):
            raise ValueError(f"No nonzero weights for {label}")
        weights[label] = {name: weight / total for name, weight in weights[label].items()}
    if config["dungeonType"] != "slice":
        raise ValueError("Staged talent sims currently support DungeonSlice only")
    weights["Dungeons-Slice"] = {"slice": 1}
    for label, settings in (dungeon_scenarios or {}).items():
        if (
            not isinstance(label, str)
            or not label
            or not label.replace("_", "").replace("-", "").isalnum()
            or label == "Slice"
        ):
            raise ValueError(f"Invalid additional dungeon scenario name: {label!r}")
        if not isinstance(settings, str) or not settings.strip():
            raise ValueError(f"Additional dungeon scenario {label!r} needs SimC settings")
        weights[f"Dungeons-{label}"] = {f"dungeon_extra_{label}": 1}
    return weights


def validate_stages(config):
    size = config["batch_size"]
    stages = config["stages"]
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise ValueError("batch_size must be a positive integer")
    if not stages or len({stage["name"] for stage in stages}) != len(stages):
        raise ValueError("Stage names must be nonempty and unique")
    for index, stage in enumerate(stages):
        name = stage["name"]
        if not name or not name.replace("_", "").replace("-", "").isalnum():
            raise ValueError(f"Invalid stage name {name!r}")
        if not isinstance(stage["iterations"], int) or isinstance(stage["iterations"], bool) or stage["iterations"] <= 0:
            raise ValueError(f"{name}: iterations must be a positive integer")
        if index < len(stages) - 1:
            if not isinstance(stage.get("promote"), int) or isinstance(stage["promote"], bool) or stage["promote"] <= 0:
                raise ValueError(f"{name}: promote must be a positive integer")
        elif "promote" in stage:
            raise ValueError("The final stage must not have a promote limit")
        if "scenarios" in stage:
            panel = stage["scenarios"]
            if (
                not isinstance(panel, list) or not panel
                or not all(isinstance(item, str) and item for item in panel)
                or len(set(panel)) != len(panel)
            ):
                raise ValueError(f"{name}: scenarios must be a nonempty list of unique scenario names")
            if index == len(stages) - 1:
                raise ValueError("The final stage must simulate every scenario")
        if index and stage["iterations"] <= stages[index - 1]["iterations"]:
            raise ValueError("Each stage must increase the iteration count")
        if index and "promote" in stage and stage["promote"] >= stages[index - 1]["promote"]:
            raise ValueError("Promotion limits must decrease between stages")


def render_base(config, base, apl, ptr):
    data = base.replace("${apl}", apl)
    for key in ("gear", "gems", "enchants"):
        values = config[key]["default"] if key == "gear" else config[key]
        for name, value in values.items():
            if key == "gear" and name == "off_hand":
                value = f"off_hand={value}" if value else ""
            data = data.replace(f"${{{key}.{name}}}", str(value))
    if "${" in data:
        raise ValueError("Unresolved placeholder in talent base actor")
    return f"ptr={int(ptr)}\n" + data + "\n"


def render_job(base, candidates, settings, overrides):
    lines = [base, "\n"]
    for candidate in candidates:
        for key in ("spec_talents", "hero_talents"):
            lines.append(f'profileset."{candidate["id"]}"+="{candidate[key]}"\n')
    return "".join(lines) + "\n" + settings + "\n" + overrides + "\ntarget_error=0\n"


def parse_result(path, expected):
    data = json.loads(path.read_text(encoding="utf8"))
    if data.get("error") or data.get("sim", {}).get("errors"):
        raise ValueError(f"Simulation errors in {path}")
    results = data["sim"]["profilesets"]["results"]
    values = {}
    for result in results:
        name = result["name"]
        value = result["mean"]
        if name in values or not isinstance(value, (float, int)) or not math.isfinite(value):
            raise ValueError(f"Invalid or duplicate result for {name} in {path}")
        values[name] = value
    if set(values) != set(expected):
        raise ValueError(f"Missing or unexpected profilesets in {path}")
    return values


def local_sim(executable, profile, output, iterations):
    log = output.with_suffix(".log")
    temporary = output.with_suffix(".pending.json")
    with log.open("w", encoding="utf8") as file:
        result = subprocess.run(
            [str(executable), str(profile), f"iterations={iterations}", f"json2={temporary}"],
            stdout=file,
            stderr=subprocess.STDOUT,
            check=False,
        )
    if result.returncode:
        raise RuntimeError(f"SimC failed with exit code {result.returncode}; see {log}")
    if not temporary.is_file():
        raise RuntimeError(f"SimC did not create {temporary}; see {log}")
    temporary.replace(output)


def remote_sim(api_base, api_key, simc_build, profile, output, iterations, poll_interval):
    job_file = output.with_suffix(".job.json")
    session = requests.Session()
    session.headers["User-Agent"] = "Shadow Priest staged talent sims"
    if job_file.exists():
        sim_id = json.loads(job_file.read_text(encoding="utf8"))["sim_id"]
    else:
        # Raidbots rejects target_error=0; fixed iteration jobs use its default.
        advanced_input = "\n".join(
            line for line in profile.read_text(encoding="utf8").split("\n")
            if line.strip() != "target_error=0"
        )
        response = session.post(
            f"{api_base}/sim",
            json={
                "apiKey": api_key,
                "type": "advanced",
                "advancedInput": advanced_input,
                "simcVersion": simc_build,
                "reportName": profile.stem,
                "iterations": iterations,
            },
            timeout=60,
        )
        if not response.ok:
            try:
                details = response.json().get("error")
            except (ValueError, AttributeError):
                details = None
            if isinstance(details, str):
                details = details.replace(api_key, "[REDACTED]")[:500]
            else:
                details = "no error message provided"
            raise RuntimeError(f"Raidbots submission failed: HTTP {response.status_code}: {details}")
        sim_id = response.json()["simId"]
        write_json(job_file, {"sim_id": sim_id})
    def get(url):
        # Long runs regularly see dropped connections; the saved job ID makes retrying safe.
        for attempt in range(6):
            try:
                return session.get(url, timeout=60)
            except (requests.ConnectionError, requests.Timeout):
                if attempt == 5:
                    raise
                time.sleep(min(30, 2**attempt))

    while True:
        response = get(f"{api_base}/api/job/{sim_id}")
        if not response.ok:
            raise RuntimeError(f"Raidbots job {sim_id} failed: HTTP {response.status_code}")
        state = response.json()["job"]["state"]
        if state == "complete":
            break
        if state not in ("inactive", "active"):
            raise RuntimeError(f"Raidbots job {sim_id} has unexpected state {state!r}")
        time.sleep(poll_interval)
    response = get(f"{api_base}/reports/{sim_id}/data.json")
    if not response.ok:
        raise RuntimeError(f"Raidbots report {sim_id} failed: HTTP {response.status_code}")
    result = response.json()
    if result.get("simbot", {}).get("hasFullJson"):
        response = get(f"{api_base}/reports/{sim_id}/data.full.json")
        if not response.ok:
            raise RuntimeError(f"Raidbots full report {sim_id} failed: HTTP {response.status_code}")
        result = response.json()
    write_json(output, result)


def write_reports(directory, scores):
    directory.mkdir(parents=True, exist_ok=True)
    for fight, values in scores.items():
        output = directory / f"Results_{fight}.csv"
        with output.open("w", encoding="utf8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["profile", "actor", "DPS"])
            for name, value in sorted(values.items(), key=lambda item: (-item[1], item[0])):
                writer.writerow([fight, name, round(value)])


def write_context_rankings(directory, candidates, scores, top_limit=10):
    with (directory / "context_rankings.csv").open("w", encoding="utf8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["fight", "hero", "rank", "candidate", "dps", "pct_behind_hero_best"])
        for fight, values in sorted(scores.items()):
            for hero in sorted({item["hero_group"] for item in candidates}):
                group = [item for item in candidates if item["hero_group"] == hero]
                ranked = sorted(group, key=lambda item: (-values[item["id"]], item["id"]))
                best = values[ranked[0]["id"]]
                for index, item in enumerate(ranked[:top_limit], 1):
                    score = values[item["id"]]
                    behind = (1 - score / best) * 100 if best > 0 else 0
                    writer.writerow([fight, hero, index, item["id"], score, behind])


def write_choice_comparisons(directory, candidates, scores, choice_pairs, hero_choice_pairs=()):
    rows = []
    for tree, pair in [("spec", pair) for pair in choice_pairs] + [
        ("hero", pair) for pair in hero_choice_pairs
    ]:
        groups = defaultdict(list)
        for candidate in candidates:
            key = pair_key(candidate, [pair] if tree == "spec" else (),
                           [pair] if tree == "hero" else ())
            groups[key].append(candidate)
        for fight, values in scores.items():
            deltas = defaultdict(list)
            for group in groups.values():
                sides = {}
                for candidate in group:
                    assigned = dict(candidate[tree])
                    for entry_id in pair:
                        if assigned.get(entry_id):
                            sides[entry_id] = candidate
                if set(sides) != set(pair):
                    continue
                first, second = (values[sides[entry_id]["id"]] for entry_id in pair)
                if second > 0:
                    deltas[group[0]["hero_group"]].append((first / second - 1) * 100)
            for hero, values in sorted(deltas.items()):
                rows.append([fight, hero, tree, pair[0], pair[1], len(values), sum(values) / len(values)])
    output = directory / "choice_comparisons.csv"
    with output.open("w", encoding="utf8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["fight", "hero", "tree", "first_entry", "second_entry", "pairs", "mean_pct_first_vs_second"])
        writer.writerows(rows)


def write_talent_observations(directory, candidates, scores, metadata, top_limit=20):
    output = directory / "talent_observations.csv"
    with output.open("w", encoding="utf8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow([
            "fight", "hero", "tree", "entry", "name", "top_selected", "top_count",
            "pool_selected", "pool_count",
        ])
        for fight, values in sorted(scores.items()):
            for hero in sorted({item["hero_group"] for item in candidates}):
                group = [item for item in candidates if item["hero_group"] == hero]
                top = sorted(group, key=lambda item: (-values[item["id"]], item["id"]))[:top_limit]
                for tree in ("spec", "hero"):
                    all_counts = Counter(entry for item in group for entry, rank in item[tree] if rank)
                    top_counts = Counter(entry for item in top for entry, rank in item[tree] if rank)
                    for entry in sorted(all_counts):
                        writer.writerow([
                            fight, hero, tree, entry, metadata.get(str(entry), {}).get("name", ""),
                            top_counts[entry], len(top), all_counts[entry], len(group),
                        ])


def verify_remote_revision(run_dir, output, allow_drift=False):
    data = json.loads(output.read_text(encoding="utf8"))
    revision = data.get("simbot", {}).get("simcGitHash")
    if not revision:
        raise ValueError(f"Raidbots result has no SimC revision: {output}")
    path = run_dir / "simc_revision.json"
    if allow_drift:
        # Raidbots "latest" can move mid-run; keep a per-result record for review.
        revisions_path = run_dir / "simc_revisions.json"
        revisions = json.loads(revisions_path.read_text(encoding="utf8")) if revisions_path.exists() else {}
        key = str(output.relative_to(run_dir))
        if revisions.get(key) != revision:
            revisions[key] = revision
            write_json(revisions_path, revisions)
    if path.exists():
        if not allow_drift and json.loads(path.read_text(encoding="utf8"))["revision"] != revision:
            raise ValueError(
                "Raidbots SimC revision changed during the run; start a new run "
                "or rerun with --allow-revision-drift"
            )
    else:
        write_json(path, {"revision": revision})
    return revision


def export_talent_strings(
    run_dir, candidates, base, overrides, backend, validate_output=None, iterations=1
):
    """Ask the selected SimC backend for import strings of final candidates."""
    directory = run_dir / "imports"
    directory.mkdir(parents=True, exist_ok=True)
    strings = {}
    for start in range(0, len(candidates), 199):
        batch = candidates[start : start + 199]
        lines = [base, "\n"]
        for candidate in batch:
            lines.extend(
                [
                    f'copy="{candidate["id"]}","Base"\n',
                    candidate["spec_talents"] + "\n",
                    candidate["hero_talents"] + "\n",
                ]
            )
        content = "".join(lines) + "\n" + overrides + "\nmax_time=10\ntarget_error=0\n"
        profile = directory / f"imports_{start // 199:04d}.simc"
        output = directory / f"imports_{start // 199:04d}.json"
        if profile.exists() and profile.read_text(encoding="utf8") != content:
            raise ValueError(f"Existing import job does not match current inputs: {profile}")
        if not profile.exists():
            profile.write_text(content, encoding="utf8")
        if not output.exists():
            print(f"Import strings: {profile.name}", flush=True)
            backend(profile, output, iterations)
        if validate_output:
            validate_output(output)
        data = json.loads(output.read_text(encoding="utf8"))
        if data.get("error") or data.get("sim", {}).get("errors"):
            raise ValueError(f"Simulation errors in {output}")
        players = data["sim"]["players"]
        found = {
            player["name"]: player["talents"]
            for player in players
            if player["name"] != "Base" and player.get("talents")
        }
        if len(found) != len(players) - 1 or set(found) != {item["id"] for item in batch}:
            raise ValueError(f"Missing, duplicate, or unexpected import strings in {output}")
        strings.update(found)
    write_json(run_dir / "talent_strings.json", strings)
    return strings


def reusable_result(source_dir, stem, content, iterations):
    """Return a previous run's result for an identical job, or None."""
    profile = source_dir / f"{stem}.simc"
    result = source_dir / f"{stem}.json"
    if not profile.exists() or not result.exists() or profile.read_text(encoding="utf8") != content:
        return None
    data = json.loads(result.read_text(encoding="utf8"))
    results = data.get("sim", {}).get("profilesets", {}).get("results", [])
    if not results or any(item.get("iterations") != iterations for item in results):
        return None
    return result


def run_stages(
    run_dir, catalog, stage_config, weights, base, settings, overrides, backend,
    validate_output=None, reuse_dir=None,
):
    validate_stages(stage_config)
    candidates = catalog["candidates"]
    if not candidates or len({item["id"] for item in candidates}) != len(candidates):
        raise ValueError("Catalog must contain unique candidates")
    choice_pairs = catalog.get("paired_spec_choice_ids", [])
    hero_choice_pairs = catalog.get("paired_hero_choice_ids", [])
    all_jobs = sorted({name for values in weights.values() for name in values})
    for stage in stage_config["stages"]:
        stage_dir = run_dir / stage["name"]
        if "scenarios" in stage:
            unknown = set(stage["scenarios"]) - set(all_jobs)
            if unknown:
                raise ValueError(f"{stage['name']}: unknown scenarios {sorted(unknown)}")
            # Panel stages rank each scenario on its own so promotion keeps every context's best.
            stage_weights = {name: {name: 1} for name in stage["scenarios"]}
        else:
            stage_weights = weights
        scores = {fight: dict.fromkeys((item["id"] for item in candidates), 0.0) for fight in stage_weights}
        jobs = sorted({name for values in stage_weights.values() for name in values})
        for start in range(0, len(candidates), stage_config["batch_size"]):
            batch = candidates[start : start + stage_config["batch_size"]]
            expected = [item["id"] for item in batch]
            for scenario in jobs:
                job_dir = stage_dir / "jobs"
                job_dir.mkdir(parents=True, exist_ok=True)
                stem = f"batch_{start // stage_config['batch_size']:04d}_{scenario}"
                profile = job_dir / f"{stem}.simc"
                output = job_dir / f"{stem}.json"
                content = render_job(base, batch, settings[scenario], overrides)
                if profile.exists() and profile.read_text(encoding="utf8") != content:
                    raise ValueError(f"Existing job does not match current inputs: {profile}")
                if not profile.exists():
                    profile.write_text(content, encoding="utf8")
                if not output.exists() and reuse_dir:
                    source = reusable_result(
                        reuse_dir / stage["name"] / "jobs", stem, content, stage["iterations"]
                    )
                    if source:
                        print(f"{stage['name']}: reusing {stem}", flush=True)
                        temporary = output.with_suffix(".reuse.tmp")
                        shutil.copyfile(source, temporary)
                        temporary.replace(output)
                if not output.exists():
                    print(f"{stage['name']}: {stem}", flush=True)
                    backend(profile, output, stage["iterations"])
                if validate_output:
                    validate_output(output)
                values = parse_result(output, expected)
                for fight, fight_weights in stage_weights.items():
                    weight = fight_weights.get(scenario, 0)
                    if weight:
                        for identifier, value in values.items():
                            scores[fight][identifier] += value * weight
        write_reports(stage_dir / "results", scores)
        write_context_rankings(stage_dir, candidates, scores)
        write_json(stage_dir / "scores.json", scores)
        write_choice_comparisons(stage_dir, candidates, scores, choice_pairs, hero_choice_pairs)
        write_talent_observations(stage_dir, candidates, scores, catalog.get("talent_metadata", {}))
        if "promote" in stage:
            candidates = promote(candidates, scores, stage["promote"], choice_pairs, hero_choice_pairs)
            write_json(stage_dir / "promoted.json", [item["id"] for item in candidates])
            groups = Counter(item["hero_group"] for item in candidates)
            print(f"{stage['name']}: promoted {len(candidates)} candidates: {dict(groups)}", flush=True)
    return candidates


def api_key():
    key = os.environ.get("RAIDBOTS_API_KEY")
    if key:
        return key
    try:
        from api_secrets import api_key as key
    except ImportError as error:
        raise RuntimeError("Set RAIDBOTS_API_KEY or configure api_secrets.py") from error
    if not key:
        raise RuntimeError("Raidbots API key is empty")
    return key

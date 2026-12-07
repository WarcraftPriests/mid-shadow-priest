"""Generate reviewable, legacy-compatible charts from verified confirmation scores."""

import csv
import json
import math
from datetime import datetime, timezone

from internal import talent_recommendations


def write_charts(directory, candidates, scores, builds):
    directory.mkdir(parents=True, exist_ok=True)
    names = {}
    for candidate in candidates:
        identifier = candidate["id"]
        if identifier in names or identifier not in builds:
            raise ValueError(f"Duplicate or missing confirmation build: {identifier}")
        if "display_name" in candidate:
            name = f'{candidate["display_name"]}__{identifier}'
        else:
            name = talent_recommendations.build_name(candidate)
        if not isinstance(name, str) or not name or name in names.values():
            raise ValueError(f"Invalid or duplicate chart name: {name!r}")
        names[identifier] = name
    if set(names) != set(builds):
        raise ValueError("Chart candidates do not match confirmation builds")
    strings_path = directory / "talent-strings.json"
    strings_path.write_text(
        json.dumps({names[key]: builds[key] for key in names}, indent=2) + "\n", encoding="utf8"
    )
    date = datetime.now(timezone.utc).date().isoformat()
    files = [strings_path]
    for context, values in sorted(scores.items()):
        if not context or not context.replace("-", "").replace("_", "").isalnum():
            raise ValueError(f"Invalid chart context: {context!r}")
        if set(values) != set(names) or any(
            not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0
            for value in values.values()
        ):
            raise ValueError(f"Invalid chart scores for {context}")
        ranked = sorted(values, key=lambda identifier: (-values[identifier], identifier))
        leader = values[ranked[0]]
        actors = [names[identifier] for identifier in ranked]
        data = {names[identifier]: {"DPS": round(values[identifier])} for identifier in ranked}
        chart = {
            "name": context, "data": data, "ids": dict.fromkeys(actors),
            "simulated_steps": ["DPS"], "sorted_data_keys": actors, "last_updated": date,
        }
        stem = f"Results_{context}"
        json_path, csv_path, md_path = (directory / f"{stem}.{suffix}" for suffix in ("json", "csv", "md"))
        json_path.write_text(json.dumps(chart) + "\n", encoding="utf8")
        with csv_path.open("w", encoding="utf8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["profile", "actor", "DPS", "increase", ""])
            for identifier in ranked:
                writer.writerow([context, names[identifier], round(values[identifier]),
                                 f"{(values[identifier] / leader - 1) * 100:.2f}%", ""])
        lines = [f"# {context}\n\n", "Increase is relative to the overall leader in this chart.\n\n",
                 "| Actor | DPS | Increase |\n|---|:---:|:---:|\n"]
        for identifier in ranked:
            actor = names[identifier].replace("|", r"\|").replace("\n", " ")
            lines.append(f"|{actor}|{round(values[identifier])}|{(values[identifier] / leader - 1) * 100:.2f}%|\n")
        md_path.write_text("".join(lines), encoding="utf8")
        files.extend([csv_path, json_path, md_path])
    return files

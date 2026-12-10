"""Compare snapshot talent metadata with a local SimC executable."""

import json
import re
import subprocess
import tempfile
from pathlib import Path


class TalentDataMismatch(ValueError):
    """Snapshot metadata differs from the reference executable."""


def snapshot_metadata(data):
    trees = [
        tree for tree in data
        if tree.get("className") == "Priest" and tree.get("specName") == "Shadow"
    ]
    if len(trees) != 1:
        raise ValueError(f"Expected one Shadow Priest tree, found {len(trees)}")
    result = {}
    for kind in ("class", "spec", "hero"):
        for node in trees[0][f"{kind}Nodes"]:
            for entry in node["entries"]:
                if "id" not in entry:
                    continue
                identifier = str(entry["id"])
                if identifier in result:
                    raise ValueError(f"Duplicate snapshot entry {identifier}")
                result[identifier] = {
                    "name": entry["name"],
                    "node": node["id"],
                    "rank": entry["maxRanks"],
                    "spell": entry["spellId"],
                    "tree": kind,
                    "definition": entry["definitionId"],
                    "index": entry["index"],
                    "req_points": node.get("reqPoints", 0),
                    "subtree": node.get("subTreeId", 0),
                }
    if not result:
        raise ValueError("Snapshot has no Shadow Priest talent entries")
    return result


def parse_simc_traits(output):
    result = {}
    for block in output.split("\n\n"):
        fields = {}
        for line in block.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                fields[key.strip()] = value.strip()
        if "Entry" not in fields:
            continue
        try:
            identifier = str(int(fields["Entry"]))
            value = {
                "name": fields["Name"],
                "node": int(fields["Node"]),
                "rank": int(fields["Max Rank"]),
                "spell": int(fields["Spell"]),
                "tree": fields["Tree"].split()[0],
                "definition": int(fields["Definition"]),
                "index": int(fields["Sel. Index"]),
                "req_points": int(fields["Req. Points"]),
                "subtree": int(fields["Subtree"]),
                "spec": fields.get("Spec", ""),
            }
        except (KeyError, ValueError) as error:
            raise ValueError(f"Invalid SimC talent query entry {fields.get('Entry')}") from error
        if identifier in result:
            raise ValueError(f"Duplicate SimC talent entry {identifier}")
        result[identifier] = value
    if not result:
        raise ValueError("SimC talent query returned no entries")
    return result


def compare_metadata(snapshot, simc):
    differences = []
    for identifier, expected in snapshot.items():
        actual = simc.get(identifier)
        if actual is None or any(actual.get(key) != value for key, value in expected.items()):
            differences.append(f"{identifier}: snapshot={expected!r}; SimC={actual!r}")
    for identifier, actual in simc.items():
        relevant = (
            actual["tree"] == "class" and not actual["spec"]
            or actual["tree"] in ("class", "spec", "hero") and "shadow (258)" in actual["spec"]
        )
        if relevant and identifier not in snapshot:
            differences.append(f"{identifier}: missing from snapshot; SimC={actual!r}")
    return differences


def verify_simc(snapshot, executable, ptr):
    command = [str(executable), f"ptr={int(ptr)}", "spell_query=talent.class=priest"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError(f"SimC talent query failed: {result.stderr or result.stdout}")
    differences = compare_metadata(snapshot, parse_simc_traits(result.stdout))
    if differences:
        raise TalentDataMismatch(
            "Talent snapshot differs from the reference SimC; update the snapshot or "
            "use --allow-unverified-talent-data to acknowledge the risk:\n"
            + "\n".join(differences)
        )


def reference_revision(executable, ptr):
    """Read the embedded revision, if the executable was built with Git metadata."""
    with tempfile.TemporaryDirectory(prefix="talent-revision-check-") as directory:
        report = Path(directory) / "probe.json"
        command = [
            str(executable), f"ptr={int(ptr)}", "priest=revision_probe", "spec=shadow",
            "iterations=1", "max_time=1", "threads=1", f"json2={report}",
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise RuntimeError(f"SimC revision probe failed: {result.stderr or result.stdout}")
        data = json.loads(report.read_text(encoding="utf8"))
    revision = data.get("git_revision")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-fA-F]{7,40}", revision):
        return None
    return revision.lower()


def revision_warnings(reference):
    """Return a per-run reporter that warns once per distinct Raidbots revision."""
    seen = set()
    if reference is None:
        print(
            "WARNING: Reference SimC does not report a Git revision; its version cannot be "
            "compared with Raidbots. Talent metadata checks still run.",
            flush=True,
        )

    def report(remote):
        if remote in seen:
            return
        seen.add(remote)
        if reference is None:
            return
        if not isinstance(remote, str) or not re.fullmatch(r"[0-9a-fA-F]{7,40}", remote):
            print(f"WARNING: Cannot compare Raidbots SimC revision {remote!r} with the reference.", flush=True)
            return
        remote = remote.lower()
        if not (reference.startswith(remote) or remote.startswith(reference)):
            print(
                f"WARNING: Reference SimC revision {reference} differs from Raidbots {remote}. "
                "The local reference may be outdated or from another branch; its talent and "
                "import-string checks may not match Raidbots. Review and update it if needed.",
                flush=True,
            )

    return report

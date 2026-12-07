"""Apply narrowly scoped, explicitly validated talent snapshot corrections."""

import copy


def apply_overlay(data, overlay):
    data = copy.deepcopy(data)
    trees = [
        tree for tree in data
        if tree.get("className") == "Priest" and tree.get("specName") == "Shadow"
    ]
    if len(trees) != 1:
        raise ValueError(f"Expected one Shadow Priest tree, found {len(trees)}")
    nodes = {
        node["id"]: node
        for kind in ("classNodes", "specNodes", "heroNodes")
        for node in trees[0][kind]
    }
    entries = {
        entry["id"]: (node, entry)
        for node in nodes.values() for entry in node["entries"] if "id" in entry
    }
    changes = []
    for update in overlay["entry_updates"]:
        identifier = update["id"]
        if identifier not in entries:
            raise ValueError(f"Overlay entry {identifier} is absent from snapshot")
        node, entry = entries[identifier]
        before, after = update["before"], update["after"]
        if set(before) != set(after):
            raise ValueError(f"Overlay entry {identifier} has inconsistent fields")
        current = {key: entry.get(key) for key in before}
        if current == before:
            entry.update(after)
            if node["name"] == before.get("name"):
                node["name"] = after["name"]
            changes.append(f"entry {identifier}: {before} -> {after}")
        elif current != after:
            raise ValueError(f"Overlay entry {identifier} changed unexpectedly: {current}")
    for update in overlay["choice_updates"]:
        identifier = update["node"]
        if identifier not in nodes:
            raise ValueError(f"Overlay node {identifier} is absent from snapshot")
        node = nodes[identifier]
        new = update["new_entry"]
        existing = {entry["id"]: entry for entry in node["entries"] if "id" in entry}
        if set(existing) == {update["original_entry"]} and node["type"] == "single":
            node["entries"].append(copy.deepcopy(new))
            node["type"] = "choice"
            node["name"] = f'{existing[update["original_entry"]]["name"]} / {new["name"]}'
            changes.append(f'node {identifier}: add choice {new["id"]} ({new["name"]})')
        elif (
            set(existing) != {update["original_entry"], new["id"]}
            or node["type"] != "choice"
            or any(existing[new["id"]].get(key) != value for key, value in new.items())
        ):
            raise ValueError(f"Overlay choice node {identifier} changed unexpectedly")
    return data, changes

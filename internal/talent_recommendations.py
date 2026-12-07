"""Prepare and apply scenario-specific talent recommendations."""

import json
import math
from itertools import pairwise

import yaml

HEROES = {"AR": "archon", "VW": "voidweaver"}

SPEC_TAGS = (
    (103781, "Nzoth"), (103782, "Cthun"), (103787, "Yshaarj"), (103817, "Yogg"),
    (103786, "ME"), (115671, "DR"), (103809, "Mis"), (136811, "IN"),
)
HERO_TAGS = (
    (117280, "PF"), (141193, "CF"),
)


def build_name(candidate):
    """Keep the complete stable ID while describing key spec and hero choices."""
    identifier = candidate["id"]
    if "spec" not in candidate or "hero" not in candidate:
        return identifier
    spec, hero = dict(candidate["spec"]), dict(candidate["hero"])
    choices = {
        "AR": (((117281, "EC"), (125085, "SP")), ((136033, "RP"), (136688, "SW"))),
        "VW": (((125821, "VE"), (125982, "DH")),),
    }
    group = candidate["hero_group"]
    if group not in choices:
        raise ValueError(f"Unknown hero group {group!r} in {identifier}")
    if not spec.get(103674, 0):
        raise ValueError(f"{identifier} has no Voidform; update the build naming rules")
    prefix = [group]
    for pair in choices[group]:
        selected = [label for entry, label in pair if hero.get(entry, 0)]
        if len(selected) != 1:
            raise ValueError(f"{identifier} must select exactly one of {pair}")
        prefix.extend(selected)
    tags = [label for entry, label in SPEC_TAGS if spec.get(entry, 0)]
    tags.extend(label for entry, label in HERO_TAGS if hero.get(entry, 0))
    tags.append(f"Apex{sum(spec.get(entry, 0) for entry in (136992, 136991, 136990))}")
    return "_".join((*prefix, "VF", identifier, *tags))


def recommend(candidates, scores, strings, config):
    council = config["councilTargets"]
    contexts = {
        "composite": "Composite",
        "single": "Single",
        "2t": "2T",
        f"{council}t": f"{council}T",
        "8t": "8T",
        "dungeons": "Dungeons-Slice",
    }
    missing = set(contexts.values()) - set(scores)
    if missing:
        raise ValueError(f"Missing final score contexts: {missing}")
    result = {}
    for hero, name in HEROES.items():
        builds = [item for item in candidates if item["hero_group"] == hero]
        if not builds:
            raise ValueError(f"Finalists do not include {hero}")
        source = config["builds"][name]
        entry = {"name": source["name"], "gearSetup": source["gearSetup"], "talents": {}}
        for key, fight in contexts.items():
            values = scores[fight]
            if any(item["id"] not in values or not math.isfinite(values[item["id"]]) for item in builds):
                raise ValueError(f"Incomplete final scores for {hero}/{fight}")
            winner = min(builds, key=lambda item: (-values[item["id"]], item["id"]))
            identifier = winner["id"]
            if not isinstance(strings.get(identifier), str) or not strings[identifier]:
                raise ValueError(f"Missing talent string for {identifier}")
            entry["talents"][key] = {
                "name": winner["display_name"] if "display_name" in winner else build_name(winner),
                "string": strings[identifier],
            }
        result[name] = entry
    return {"builds": result}


def replace_build_scalars(source, recommendations):
    root = yaml.compose(source)
    if not isinstance(root, yaml.MappingNode):
        raise TypeError("Config root must be a mapping")

    occurrences = {}

    def count_nodes(node, ancestors):
        occurrences[id(node)] = occurrences.get(id(node), 0) + 1
        if id(node) in ancestors:
            return
        nested = ancestors | {id(node)}
        if isinstance(node, yaml.MappingNode):
            for key, value in node.value:
                count_nodes(key, nested)
                count_nodes(value, nested)
        elif isinstance(node, yaml.SequenceNode):
            for value in node.value:
                count_nodes(value, nested)

    count_nodes(root, set())

    def lookup(node, name):
        if not isinstance(node, yaml.MappingNode):
            raise TypeError(f"Expected mapping containing {name!r}")
        matches = [value for key, value in node.value if key.value == name]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one config key {name!r}")
        return matches[0]

    builds = lookup(root, "builds")
    replacements = []
    for hero, data in recommendations["builds"].items():
        current = lookup(lookup(builds, hero), "talents")
        for context, talent in data["talents"].items():
            target = lookup(current, context)
            for field in ("name", "string"):
                node = lookup(target, field)
                if not isinstance(node, yaml.ScalarNode) or node.style in ("|", ">"):
                    raise ValueError(f"Config {hero}/{context}/{field} must be a plain scalar")
                if occurrences[id(node)] != 1:
                    raise ValueError(f"Config {hero}/{context}/{field} is aliased")
                value = talent[field]
                if not isinstance(value, str) or not value:
                    raise ValueError(f"Invalid recommendation {hero}/{context}/{field}")
                replacements.append((node.start_mark.index, node.end_mark.index, json.dumps(value)))
    spans = sorted(replacements)
    if any(left[1] > right[0] for left, right in pairwise(spans)):
        raise ValueError("Config talent fields share an aliased or overlapping scalar")
    for start, end, value in reversed(spans):
        source = source[:start] + value + source[end:]
    return source

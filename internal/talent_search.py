"""Build a reproducible catalog of candidate Shadow talent builds."""

import hashlib
import json
import random

from internal.vendor.simc_talent_generator import generate_talents


def load_shadow_tree(data):
    matches = [
        tree
        for tree in data
        if tree.get("className") == "Priest" and tree.get("specName") == "Shadow"
    ]
    if len(matches) != 1:
        raise ValueError(f"Expected one Shadow Priest tree, found {len(matches)}")
    return generate_talents.Specialization(matches[0])


def resolve_entry(tree, reference):
    entries = tree.all_entries()
    if isinstance(reference, int):
        matches = [entry for entry in entries if entry.id == reference]
    elif isinstance(reference, str):
        token = generate_talents.tokenize(reference)
        matches = [
            entry
            for entry in entries
            if generate_talents.tokenize(entry.name) == token
        ]
    else:
        raise TypeError(f"Invalid talent reference: {reference!r}")
    if len(matches) != 1:
        raise ValueError(
            f"Talent {reference!r} matches {len(matches)} entries in "
            f"the {tree.tree_type} tree; use an entry ID when a name is ambiguous"
        )
    return matches[0]


def requirements(tree, rules):
    result = {}
    for reference, ranks in rules.items():
        entry = resolve_entry(tree, reference)
        if isinstance(ranks, int) and not isinstance(ranks, bool):
            low, high = ranks, ranks
        elif (
            isinstance(ranks, list)
            and len(ranks) == 2
            and all(isinstance(value, int) and not isinstance(value, bool) for value in ranks)
        ):
            low, high = ranks
        else:
            raise ValueError(f"Invalid ranks for {reference!r}: {ranks!r}")
        if not 0 <= low <= high <= entry.max_ranks:
            raise ValueError(f"Ranks for {reference!r} must be between 0 and {entry.max_ranks}")
        if entry.id in result:
            raise ValueError(f"Duplicate requirement for talent {reference!r}")
        result[entry.id] = (low, high)
    return result


def compile_dependencies(spec_tree, hero_tree, dependencies):
    def resolve(reference):
        if not isinstance(reference, str) or ":" not in reference:
            raise ValueError(f"Dependency reference must be spec:name or hero:name: {reference!r}")
        kind, name = reference.split(":", 1)
        if kind not in ("spec", "hero"):
            raise ValueError(f"Unknown dependency tree {kind!r}")
        tree = spec_tree if kind == "spec" else hero_tree
        if name.isdecimal():
            name = int(name)
        return kind, resolve_entry(tree, name).id

    result = []
    for rule in dependencies:
        if set(rule) != {"if", "then"} or not isinstance(rule["then"], list) or not rule["then"]:
            raise ValueError("Each dependency requires an 'if' and a non-empty 'then' list")
        result.append((resolve(rule["if"]), [resolve(item) for item in rule["then"]]))
    return result


def dependencies_match(spec_build, hero_build, dependencies):
    builds = {"spec": spec_build, "hero": hero_build}
    for condition, required in dependencies:
        if builds[condition[0]].get(condition[1], 0) and any(
            not builds[kind].get(entry_id, 0) for kind, entry_id in required
        ):
            return False
    return True


def build_at_rank(search, entry_ids, rank):
    """Unrank a valid build using the generator's completion counts."""
    state = (0, 0, 0, None)
    total = search.count(state)
    if not 0 <= rank < total:
        raise ValueError(f"Build rank {rank} outside 0..{total - 1}")
    build = dict.fromkeys(entry_ids, 0)
    while state[0] < search.size:
        for next_state, alternatives in search._successors(state):
            count = search.count(next_state)
            alternatives = [[]] if alternatives is None else alternatives
            branch_count = count * len(alternatives)
            if rank >= branch_count:
                rank -= branch_count
                continue
            alternative, rank = divmod(rank, count)
            build.update(alternatives[alternative])
            state = next_state
            break
        else:
            raise RuntimeError("Talent generator returned an inconsistent build count")
    return build


def hero_builds(tree, hero_rules, subtree_id):
    reqs = requirements(tree, hero_rules)
    builds = []
    for build in tree.generate_builds(reqs):
        subtrees = {
            entry.node.sub_tree
            for entry in tree.all_entries()
            if build.get(entry.id, 0) and entry.node.sub_tree is not None
        }
        if subtrees == {subtree_id}:
            builds.append(build)
    return builds


def resolve_pairs(tree, configured):
    pairs = []
    paired_entries = set()
    for pair in configured:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Each paired choice must contain two talent entries")
        first, second = (resolve_entry(tree, reference) for reference in pair)
        if first.id == second.id or first.node.id != second.node.id or first.node.type != "choice":
            raise ValueError(f"{pair!r} is not a two-entry choice node")
        if first.id in paired_entries or second.id in paired_entries:
            raise ValueError(f"Choice node appears more than once: {pair!r}")
        pairs.append((first.id, second.id))
        paired_entries.update((first.id, second.id))
    return pairs


def resolve_excluded_totals(tree, configured):
    """Compile rules that forbid specific total rank counts spent across one node."""
    rules = []
    for rule in configured:
        ranks = rule.get("ranks") if isinstance(rule, dict) else None
        if (
            set(rule) != {"talent", "ranks"}
            or not isinstance(ranks, list)
            or not ranks
            or not all(isinstance(rank, int) and not isinstance(rank, bool) and rank >= 0 for rank in ranks)
        ):
            raise ValueError(f"Invalid excluded node ranks rule: {rule!r}")
        node = resolve_entry(tree, rule["talent"]).node
        entry_ids = [entry.id for entry in tree.all_entries() if entry.node.id == node.id]
        rules.append((entry_ids, frozenset(ranks)))
    return rules


def excluded_by_totals(build, rules):
    return any(sum(build.get(entry_id, 0) for entry_id in ids) in ranks for ids, ranks in rules)


def prepare_search(data, config):
    shadow = load_shadow_tree(data)
    pairs = resolve_pairs(shadow.spec, config.get("paired_spec_choices", []))
    excluded_totals = resolve_excluded_totals(shadow.spec, config.get("excluded_spec_node_ranks", []))
    hero_subtrees = config.get("hero_subtrees", {})
    if not hero_subtrees:
        raise ValueError("Configure at least one hero subtree")
    prepared = {}
    for name, options in hero_subtrees.items():
        spec_rules = requirements(shadow.spec, options.get("spec", {}))
        hero = hero_builds(shadow.hero, options.get("hero", {}), options["subtree_id"])
        search = shadow.spec._build_search(spec_rules, {}, None)
        count = search.count()
        if not count or not hero:
            raise ValueError(f"{name} has no valid spec or hero builds")
        dependencies = compile_dependencies(
            shadow.spec, shadow.hero, options.get("dependencies", [])
        )
        relaxed = {
            resolve_entry(shadow.spec, reference).id
            for reference in options.get("exploration_relax", [])
        }
        if not relaxed <= spec_rules.keys():
            raise ValueError(f"{name}: exploration_relax must reference configured spec locks")
        hero_pairs = resolve_pairs(shadow.hero, options.get("paired_hero_choices", []))
        if any(
            resolve_entry(shadow.hero, entry_id).node.sub_tree != options["subtree_id"]
            for pair in hero_pairs for entry_id in pair
        ):
            raise ValueError(f"{name}: paired hero choices must belong to its subtree")
        exploration_rules = {key: value for key, value in spec_rules.items() if key not in relaxed}
        exploration_search = shadow.spec._build_search(exploration_rules, {}, None) if relaxed else None
        strata_config = options.get("exploration_strata", [])
        if not isinstance(strata_config, list):
            raise TypeError(f"{name}: exploration_strata must be a list")
        strata = []
        seen_strata = set()
        for stratum in strata_config:
            if not isinstance(stratum, dict) or set(stratum) != {"name", "budget", "spec"}:
                raise ValueError(f"{name}: each exploration stratum needs name, budget and spec")
            label, budget = stratum["name"], stratum["budget"]
            if not isinstance(label, str) or not label or label in seen_strata:
                raise ValueError(f"{name}: invalid or duplicate exploration stratum {label!r}")
            if not isinstance(budget, int) or isinstance(budget, bool) or budget <= 0:
                raise ValueError(f"{name}/{label}: budget must be a positive integer")
            seen_strata.add(label)
            extra = requirements(shadow.spec, stratum["spec"])
            rules = dict(exploration_rules)
            for entry_id, (low, high) in extra.items():
                old_low, old_high = rules.get(entry_id, (0, resolve_entry(shadow.spec, entry_id).max_ranks))
                rules[entry_id] = (max(low, old_low), min(high, old_high))
                if rules[entry_id][0] > rules[entry_id][1]:
                    raise ValueError(f"{name}/{label}: conflicts with a non-relaxed lock")
            if not relaxed:
                raise ValueError(f"{name}/{label}: configure exploration_relax")
            strata.append({
                "name": label, "budget": budget, "rules": rules,
                "search": shadow.spec._build_search(rules, {}, None),
            })
        prepared[name] = {
            "search": search,
            "heroes": hero,
            "dependencies": dependencies,
            "upper_bound": count * len(hero),
            "spec_rules": spec_rules,
            "pairs": pairs,
            "excluded_totals": excluded_totals,
            "hero_pairs": hero_pairs,
            "exploration_search": exploration_search,
            "exploration_rules": exploration_rules,
            "relaxed_rules": {key: spec_rules[key] for key in relaxed},
            "exploration_budget": options.get("exploration_budget"),
            "exploration_strata": strata,
        }
    return shadow, prepared


def talent_option(tree, build):
    return tree.tree_type + "_talents=" + "/".join(
        f"{entry_id}:{build[entry_id]}"
        for entry_id in sorted(build)
        if build[entry_id]
    )


def candidate(name, shadow, spec, hero):
    identity = {
        "hero_group": name,
        "spec": sorted((key, value) for key, value in spec.items() if value),
        "hero": sorted((key, value) for key, value in hero.items() if value),
    }
    digest = hashlib.sha256(
        json.dumps(identity, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()[:16]
    labels = sorted(
        entry.name
        for tree, build in ((shadow.spec, spec), (shadow.hero, hero))
        for entry in tree.all_entries()
        if build.get(entry.id, 0)
    )
    return {
        "id": f"{name}_{digest}",
        **identity,
        "spec_talents": talent_option(shadow.spec, spec),
        "hero_talents": talent_option(shadow.hero, hero),
        "talent_names": labels,
    }


def paired_variants(spec, hero, group, pool, hero_keys):
    rules = group.get("spec_rules", {}) if pool == "main" else group["exploration_rules"]
    variants = [(spec, hero)]
    for kind, pairs in (("spec", group.get("pairs", [])), ("hero", group.get("hero_pairs", []))):
        for first, second in pairs:
            for variant_spec, variant_hero in list(variants):
                original = variant_spec if kind == "spec" else variant_hero
                if bool(original.get(first)) == bool(original.get(second)):
                    continue
                swapped = dict(original)
                swapped[first], swapped[second] = swapped.get(second, 0), swapped.get(first, 0)
                new_spec, new_hero = (
                    (swapped, variant_hero) if kind == "spec" else (variant_spec, swapped)
                )
                if any(
                    not lower <= new_spec.get(entry_id, 0) <= upper
                    for entry_id, (lower, upper) in rules.items()
                ) or excluded_by_totals(new_spec, group.get("excluded_totals", [])) or not dependencies_match(
                    new_spec, new_hero, group["dependencies"]
                ):
                    continue
                if kind == "hero" and tuple(sorted(
                    (key, value) for key, value in new_hero.items() if value
                )) not in hero_keys:
                    continue
                if pool == "exploration" and all(
                    lower <= new_spec.get(entry_id, 0) <= upper
                    for entry_id, (lower, upper) in group["relaxed_rules"].items()
                ):
                    continue
                variants.append((new_spec, new_hero))
    return variants


def prepare_seeds(shadow, prepared, seeds):
    if not isinstance(seeds, list):
        raise TypeError("seed_builds must be a list")
    result = []
    names = set()
    for seed in seeds:
        if not isinstance(seed, dict) or set(seed) != {"name", "hero_group", "spec", "hero"}:
            raise ValueError("Each seed requires name, hero_group, spec and hero")
        name, group_name = seed["name"], seed["hero_group"]
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError(f"Invalid or duplicate seed name: {name!r}")
        names.add(name)
        if group_name not in prepared:
            raise ValueError(f"{name}: unknown hero group {group_name!r}")
        group = prepared[group_name]
        builds = []
        for kind, tree in (("spec", shadow.spec), ("hero", shadow.hero)):
            build = seed[kind]
            if not isinstance(build, dict):
                raise TypeError(f"{name}: {kind} must map entry IDs to positive ranks")
            entries = {entry.id: entry for entry in tree.all_entries()}
            for entry_id, rank in build.items():
                if (
                    not isinstance(entry_id, int) or isinstance(entry_id, bool)
                    or entry_id not in entries
                    or not isinstance(rank, int) or isinstance(rank, bool)
                    or not 1 <= rank <= entries[entry_id].max_ranks
                ):
                    raise ValueError(f"{name}: invalid {kind} entry or rank: {entry_id!r}: {rank!r}")
            builds.append(build)
        spec, hero = builds
        exact = {entry_id: (spec.get(entry_id, 0), spec.get(entry_id, 0))
                 for entry_id in shadow.spec.all_entry_ids()}
        if shadow.spec._build_search(exact, {}, None).count() != 1:
            raise ValueError(f"{name}: invalid spec allocation according to talent tree")
        if not any({key: value for key, value in build.items() if value} == hero for build in group["heroes"]):
            raise ValueError(f"{name}: invalid hero allocation for {group_name}")
        if excluded_by_totals(spec, group.get("excluded_totals", [])):
            raise ValueError(f"{name}: excluded by node rank rules")
        if not dependencies_match(spec, hero, group["dependencies"]):
            raise ValueError(f"{name}: violates dependencies")
        pool = "main" if all(
            lower <= spec.get(entry_id, 0) <= upper
            for entry_id, (lower, upper) in group["spec_rules"].items()
        ) else "exploration"
        if pool == "exploration" and (
            not group.get("exploration_search") or any(
                not lower <= spec.get(entry_id, 0) <= upper
                for entry_id, (lower, upper) in group["exploration_rules"].items()
            )
        ):
            raise ValueError(f"{name}: violates a non-relaxed spec lock")
        result.append((name, group_name, pool, spec, hero))
    return result


def sample_catalog(shadow, prepared, budget, seed, max_attempt_factor, exploration_percent=0,
                   seed_builds=None):
    if not isinstance(budget, int) or isinstance(budget, bool) or budget < len(prepared):
        raise ValueError("The build budget must be an integer at least as large as the hero count")
    if (
        not isinstance(max_attempt_factor, int)
        or isinstance(max_attempt_factor, bool)
        or max_attempt_factor < 1
    ):
        raise ValueError("max_attempt_factor must be a positive integer")
    if (
        not isinstance(exploration_percent, int)
        or isinstance(exploration_percent, bool)
        or not 0 <= exploration_percent < 100
    ):
        raise ValueError("exploration_percent must be an integer from 0 to 99")
    rng = random.Random(seed)
    names = sorted(prepared)
    candidates = []
    seen = set()
    summary = {}
    seeds = prepare_seeds(shadow, prepared, [] if seed_builds is None else seed_builds)
    for index, name in enumerate(names):
        group = prepared[name]
        quota = budget // len(names) + (index < budget % len(names))
        exploration_quota = quota * exploration_percent // 100
        if group.get("exploration_budget") is not None:
            exploration_quota = group["exploration_budget"]
            if (
                not isinstance(exploration_quota, int)
                or isinstance(exploration_quota, bool)
                or not 0 <= exploration_quota < quota
            ):
                raise ValueError(f"{name}: exploration_budget must be an integer below its hero quota")
        if exploration_quota and not group.get("exploration_search"):
            raise ValueError(f"{name}: configure exploration_relax for the exploration pool")
        if not exploration_quota and group.get("exploration_strata"):
            raise ValueError(f"{name}: exploration strata require a nonzero exploration quota")
        hero_count = len(group["heroes"])
        hero_keys = {
            tuple(sorted((key, value) for key, value in build.items() if value))
            for build in group["heroes"]
        }
        pool_results = {}
        for pool, pool_quota in (("main", quota - exploration_quota), ("exploration", exploration_quota)):
            if not pool_quota:
                if any(group_name == name and seed_pool == pool for _, group_name, seed_pool, _, _ in seeds):
                    raise ValueError(f"{name}/{pool}: seed builds require a nonzero pool quota")
                continue
            search = group["search"] if pool == "main" else group["exploration_search"]
            total = group["upper_bound"] if pool == "main" else search.count() * hero_count
            attempts = min(total, pool_quota * max_attempt_factor)
            accepted = 0
            inspected = 0
            seeded = {}
            for seed_name, group_name, seed_pool, spec, hero in seeds:
                if group_name != name or seed_pool != pool:
                    continue
                base_id = candidate(name, shadow, spec, hero)["id"]
                for variant_spec, variant_hero in paired_variants(spec, hero, group, pool, hero_keys):
                    item = candidate(name, shadow, variant_spec, variant_hero)
                    if item["id"] not in seeded:
                        item["search_pool"] = pool
                        seeded[item["id"]] = item
                    if item["id"] == base_id:
                        seeded[item["id"]].setdefault("seed_names", []).append(seed_name)
            if len(seeded) > pool_quota:
                raise ValueError(f"{name}/{pool}: {len(seeded)} seeded builds exceed quota {pool_quota}")
            candidates.extend(seeded.values())
            seen.update(seeded)
            accepted = len(seeded)
            stratum_counts = {}
            for stratum in group.get("exploration_strata", []) if pool == "exploration" else []:
                required = stratum["budget"]
                if accepted + required > pool_quota:
                    raise ValueError(f"{name}/{pool}: seeds and strata exceed quota {pool_quota}")
                stratum_search = stratum["search"]
                stratum_total = stratum_search.count() * hero_count
                stratum_attempts = min(stratum_total, required * max_attempt_factor)
                stratum_accepted = 0
                for rank in rng.sample(range(stratum_total), stratum_attempts):
                    inspected += 1
                    spec_rank, hero_index = divmod(rank, hero_count)
                    spec = build_at_rank(stratum_search, shadow.spec.all_entry_ids(), spec_rank)
                    hero = group["heroes"][hero_index]
                    if excluded_by_totals(spec, group.get("excluded_totals", [])):
                        continue
                    if not dependencies_match(spec, hero, group["dependencies"]):
                        continue
                    if all(
                        lower <= spec.get(entry_id, 0) <= upper
                        for entry_id, (lower, upper) in group["relaxed_rules"].items()
                    ):
                        continue
                    variants = paired_variants(spec, hero, group, pool, hero_keys)
                    variants = [
                        (variant_spec, variant_hero) for variant_spec, variant_hero in variants
                        if all(lower <= variant_spec.get(entry_id, 0) <= upper
                               for entry_id, (lower, upper) in stratum["rules"].items())
                    ]
                    items = [
                        candidate(name, shadow, variant_spec, variant_hero)
                        for variant_spec, variant_hero in variants
                    ]
                    items = [item for item in items if item["id"] not in seen]
                    if len(items) > required - stratum_accepted:
                        continue
                    for item in items:
                        item["search_pool"] = pool
                        item["search_stratum"] = stratum["name"]
                    candidates.extend(items)
                    seen.update(item["id"] for item in items)
                    stratum_accepted += len(items)
                    if stratum_accepted == required:
                        break
                if stratum_accepted != required:
                    raise ValueError(
                        f"{name}/{stratum['name']}: selected {stratum_accepted} of {required} "
                        f"after {stratum_attempts} attempts"
                    )
                stratum_counts[stratum["name"]] = stratum_accepted
                accepted += stratum_accepted
            for rank in rng.sample(range(total), attempts):
                if accepted >= min(pool_quota, total):
                    break
                spec_rank, hero_index = divmod(rank, hero_count)
                spec = build_at_rank(search, shadow.spec.all_entry_ids(), spec_rank)
                hero = group["heroes"][hero_index]
                inspected += 1
                if excluded_by_totals(spec, group.get("excluded_totals", [])):
                    continue
                if not dependencies_match(spec, hero, group["dependencies"]):
                    continue
                if pool == "exploration" and all(
                    lower <= spec.get(entry_id, 0) <= upper
                    for entry_id, (lower, upper) in group["relaxed_rules"].items()
                ):
                    continue
                variants = paired_variants(spec, hero, group, pool, hero_keys)
                new_candidates = [
                    candidate(name, shadow, variant_spec, variant_hero)
                    for variant_spec, variant_hero in variants
                ]
                new_candidates = [item for item in new_candidates if item["id"] not in seen]
                if len(new_candidates) > pool_quota - accepted:
                    continue
                for item in new_candidates:
                    item["search_pool"] = pool
                candidates.extend(new_candidates)
                seen.update(item["id"] for item in new_candidates)
                accepted += len(new_candidates)
                if accepted >= min(pool_quota, total):
                    break
            pool_results[pool] = {
                "upper_bound": total,
                "spec_builds": search.count(),
                "hero_builds": hero_count,
                "quota": pool_quota,
                "attempts": inspected,
                "accepted": accepted,
                "seeded": len(seeded),
                "strata": stratum_counts,
                "dependencies_excluded_from_count": bool(group["dependencies"]),
            }
            if not accepted:
                raise ValueError(f"{name}/{pool}: no builds satisfy the configured dependencies and pool rules")
            if accepted < min(pool_quota, total) and inspected < total:
                raise ValueError(
                    f"{name}/{pool}: accepted {accepted} of {pool_quota} candidates after {inspected} attempts; "
                    "adjust dependencies or increase max_attempt_factor"
                )
        summary[name] = {
            **pool_results["main"],
            "quota": quota,
            "attempts": sum(result["attempts"] for result in pool_results.values()),
            "accepted": sum(result["accepted"] for result in pool_results.values()),
            "pools": pool_results,
        }
    if len({item["id"] for item in candidates}) != len(candidates):
        raise RuntimeError("Duplicate candidate IDs")
    return candidates, summary

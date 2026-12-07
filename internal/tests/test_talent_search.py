from types import SimpleNamespace

import pytest

from internal import talent_search


class SmallSearch:
    size = 2

    def count(self, state=(0, 0, 0, None)):
        if state[0] == 0:
            return 3
        if state[0] == 1:
            return 2 if state[1] == 1 else 1
        return 1

    def _successors(self, state):
        if state[0] == 0:
            yield (1, 1, 0, None), [[(1, 1)]]
            yield (1, 2, 0, None), [[(1, 0)]]
        elif state[1] == 1:
            yield (2, 0, 0, None), [[(2, 1)], [(3, 1)]]
        else:
            yield (2, 0, 0, None), None


def entry(entry_id, name, maximum=1, subtree=None):
    return SimpleNamespace(
        id=entry_id,
        name=name,
        max_ranks=maximum,
        node=SimpleNamespace(sub_tree=subtree),
    )


class SmallTree:
    def __init__(self, tree_type, entries):
        self.tree_type = tree_type
        self.entries = entries

    def all_entries(self):
        return self.entries

    def all_entry_ids(self):
        return {item.id for item in self.entries}


def test_build_at_rank_covers_every_build_once():
    search = SmallSearch()
    builds = [talent_search.build_at_rank(search, {1, 2, 3}, n) for n in range(3)]
    assert builds == [
        {1: 1, 2: 1, 3: 0},
        {1: 1, 2: 0, 3: 1},
        {1: 0, 2: 0, 3: 0},
    ]
    with pytest.raises(ValueError, match="outside"):
        talent_search.build_at_rank(search, {1, 2, 3}, 3)


def test_requirements_validate_names_ranks_and_duplicates():
    tree = SmallTree("spec", [entry(1, "Mind's Eye"), entry(2, "Two Ranks", 2)])
    assert talent_search.requirements(tree, {"minds_eye": 1, 2: [0, 2]}) == {
        1: (1, 1),
        2: (0, 2),
    }
    with pytest.raises(ValueError, match="matches 0"):
        talent_search.requirements(tree, {"unknown": 1})
    with pytest.raises(ValueError, match="between"):
        talent_search.requirements(tree, {2: [1, 3]})
    with pytest.raises(ValueError, match="Duplicate"):
        talent_search.requirements(tree, {1: 1, "minds_eye": 1})


def test_dependency_can_cross_trees():
    spec = SmallTree("spec", [entry(1, "A")])
    hero = SmallTree("hero", [entry(2, "B")])
    rules = talent_search.compile_dependencies(
        spec, hero, [{"if": "spec:A", "then": ["hero:B"]}]
    )
    assert talent_search.dependencies_match({1: 0}, {2: 0}, rules)
    assert talent_search.dependencies_match({1: 1}, {2: 1}, rules)
    assert not talent_search.dependencies_match({1: 1}, {2: 0}, rules)
    with pytest.raises(ValueError, match="Unknown dependency tree"):
        talent_search.compile_dependencies(spec, hero, [{"if": "bad:A", "then": ["hero:B"]}])


def test_sample_is_reproducible_balanced_and_unique():
    spec = SmallTree("spec", [entry(1, "A"), entry(2, "B"), entry(3, "C")])
    hero = SmallTree("hero", [entry(4, "Hero")])
    shadow = SimpleNamespace(spec=spec, hero=hero)
    group = {
        "search": SmallSearch(),
        "heroes": [{4: 1}],
        "dependencies": [],
        "upper_bound": 3,
    }
    prepared = {"AR": group, "VW": group}
    first, summary = talent_search.sample_catalog(shadow, prepared, 5, 42, 2)
    second, _ = talent_search.sample_catalog(shadow, prepared, 5, 42, 2)
    assert first == second
    assert len({build["id"] for build in first}) == 5
    assert summary["AR"]["accepted"] == 3
    assert summary["VW"]["accepted"] == 2
    assert all(build["spec_talents"].startswith("spec_talents=") for build in first)


def test_excluded_node_ranks_filter_samples_and_validate_rules():
    shared = SimpleNamespace(id=7, sub_tree=None)
    entries = [
        SimpleNamespace(id=1, name="A", max_ranks=1, node=SimpleNamespace(id=6, sub_tree=None)),
        SimpleNamespace(id=2, name="B", max_ranks=1, node=shared),
        SimpleNamespace(id=3, name="C", max_ranks=1, node=shared),
    ]
    spec = SmallTree("spec", entries)
    hero = SmallTree("hero", [entry(4, "Hero")])
    shadow = SimpleNamespace(spec=spec, hero=hero)
    rules = talent_search.resolve_excluded_totals(spec, [{"talent": 2, "ranks": [1]}])
    assert rules == [([2, 3], frozenset({1}))]
    assert talent_search.excluded_by_totals({2: 1}, rules)
    assert not talent_search.excluded_by_totals({1: 1}, rules)
    group = {
        "search": SmallSearch(),
        "heroes": [{4: 1}],
        "dependencies": [],
        "upper_bound": 3,
        "excluded_totals": rules,
    }
    candidates, _ = talent_search.sample_catalog(shadow, {"AR": group}, 1, 42, 20)
    assert [dict(item["spec"]) for item in candidates] == [{}]
    for bad in ({"talent": 2}, {"talent": 2, "ranks": []}, {"talent": 2, "ranks": [True]}):
        with pytest.raises(ValueError, match="Invalid excluded"):
            talent_search.resolve_excluded_totals(spec, [bad])


def test_sample_fails_instead_of_silently_truncating_after_rejection():
    spec = SmallTree("spec", [entry(1, "A"), entry(2, "B"), entry(3, "C")])
    hero = SmallTree("hero", [entry(4, "Hero")])
    shadow = SimpleNamespace(spec=spec, hero=hero)
    group = {
        "search": SmallSearch(),
        "heroes": [{4: 0}],
        "dependencies": [(("spec", 1), [("hero", 4)])],
        "upper_bound": 3,
    }
    with pytest.raises(ValueError, match="after 2 attempts"):
        talent_search.sample_catalog(shadow, {"AR": group}, 2, 42, 1)


def test_sample_rejects_unsatisfiable_dependencies():
    spec = SmallTree("spec", [entry(1, "A"), entry(2, "B"), entry(3, "C")])
    hero = SmallTree("hero", [entry(4, "Hero")])
    shadow = SimpleNamespace(spec=spec, hero=hero)
    group = {
        "search": SmallSearch(),
        "heroes": [{4: 0}],
        "dependencies": [(("spec", 1), [("hero", 4)]), (("spec", 1), [("spec", 2)])],
        "upper_bound": 2,
    }
    with pytest.raises(ValueError, match="no builds satisfy"):
        talent_search.sample_catalog(shadow, {"AR": group}, 2, 42, 2)


def test_sample_adds_matching_choice_variant_within_budget():
    spec = SmallTree("spec", [entry(1, "A"), entry(2, "B"), entry(3, "C")])
    hero = SmallTree("hero", [entry(4, "Hero")])
    shadow = SimpleNamespace(spec=spec, hero=hero)
    group = {
        "search": SmallSearch(),
        "heroes": [{4: 1}],
        "dependencies": [],
        "upper_bound": 3,
        "pairs": [(2, 3)],
        "spec_rules": {},
    }
    candidates, _ = talent_search.sample_catalog(shadow, {"AR": group}, 2, 1, 5)
    specs = [dict(candidate["spec"]) for candidate in candidates]
    assert {tuple(sorted(spec.items())) for spec in specs} == {
        ((1, 1), (2, 1)), ((1, 1), (3, 1))
    }


def test_exploration_relaxes_locks_and_keeps_hero_pairs():
    class LockedSearch(SmallSearch):
        def count(self, state=(0, 0, 0, None)):
            return 2 if state[0] == 0 else super().count(state)

        def _successors(self, state):
            branches = super()._successors(state)
            if state[0] == 0:
                yield next(branches)
            else:
                yield from branches

    spec = SmallTree("spec", [entry(1, "A"), entry(2, "B"), entry(3, "C")])
    hero = SmallTree("hero", [entry(4, "Hero A"), entry(5, "Hero B")])
    shadow = SimpleNamespace(spec=spec, hero=hero)
    group = {
        "search": LockedSearch(),
        "exploration_search": SmallSearch(),
        "heroes": [{4: 1}, {5: 1}],
        "dependencies": [],
        "upper_bound": 4,
        "spec_rules": {1: (1, 1)},
        "exploration_rules": {},
        "relaxed_rules": {1: (1, 1)},
        "hero_pairs": [(4, 5)],
    }
    candidates, summary = talent_search.sample_catalog(
        shadow, {"AR": group}, 6, 42, 20, exploration_percent=34
    )
    assert summary["AR"]["pools"]["exploration"]["accepted"] == 2
    exploration = [item for item in candidates if item["search_pool"] == "exploration"]
    assert len(exploration) == 2
    assert all(1 not in dict(item["spec"]) for item in exploration)
    assert {tuple(map(tuple, item["hero"])) for item in exploration} == {((4, 1),), ((5, 1),)}


def seeded_fixture():
    class SeedTree(SmallTree):
        def _build_search(self, requirements, node_requirements, points):
            selected = {key: low for key, (low, high) in requirements.items() if low == high and low}
            valid = selected in ({1: 1, 2: 1}, {1: 1, 3: 1}, {})
            return SimpleNamespace(count=lambda: int(valid))

    spec = SeedTree("spec", [entry(1, "A"), entry(2, "B"), entry(3, "C")])
    hero = SmallTree("hero", [entry(4, "Hero A"), entry(5, "Hero B")])
    shadow = SimpleNamespace(spec=spec, hero=hero)
    group = {
        "search": SmallSearch(),
        "exploration_search": SmallSearch(),
        "heroes": [{4: 1}, {5: 1}],
        "dependencies": [],
        "upper_bound": 6,
        "spec_rules": {1: (1, 1)},
        "exploration_rules": {},
        "relaxed_rules": {1: (1, 1)},
        "exploration_budget": 2,
        "pairs": [(2, 3)],
        "hero_pairs": [(4, 5)],
    }
    return shadow, {"AR": group}


def test_seeded_builds_and_paired_variants_fit_pool_quotas():
    shadow, prepared = seeded_fixture()
    seeds = [
        {"name": "main", "hero_group": "AR", "spec": {1: 1, 2: 1}, "hero": {4: 1}},
        {"name": "explore", "hero_group": "AR", "spec": {}, "hero": {5: 1}},
    ]
    builds, summary = talent_search.sample_catalog(shadow, prepared, 6, 42, 2, seed_builds=seeds)
    assert len(builds) == 6
    assert summary["AR"]["pools"]["main"]["seeded"] == 4
    assert summary["AR"]["pools"]["exploration"]["seeded"] == 2
    labeled = {item["seed_names"][0]: item for item in builds if "seed_names" in item}
    assert dict(labeled["main"]["spec"]) == {1: 1, 2: 1}
    assert dict(labeled["main"]["hero"]) == {4: 1}
    assert labeled["explore"]["search_pool"] == "exploration"
    assert dict(labeled["explore"]["spec"]) == {}
    assert dict(labeled["explore"]["hero"]) == {5: 1}


def test_seed_validation_rejects_invalid_excluded_and_over_budget_builds():
    shadow, prepared = seeded_fixture()
    seed = {"name": "example", "hero_group": "AR", "spec": {1: 1, 2: 1}, "hero": {4: 1}}
    with pytest.raises(ValueError, match="duplicate seed name"):
        talent_search.prepare_seeds(shadow, prepared, [seed, seed])
    with pytest.raises(ValueError, match="invalid spec entry or rank"):
        talent_search.prepare_seeds(shadow, prepared, [{**seed, "spec": {1: 2}}])
    with pytest.raises(ValueError, match="invalid spec allocation"):
        talent_search.prepare_seeds(shadow, prepared, [{**seed, "spec": {2: 1}}])
    with pytest.raises(ValueError, match="invalid hero allocation"):
        talent_search.prepare_seeds(shadow, prepared, [{**seed, "hero": {4: 1, 5: 1}}])
    prepared["AR"]["excluded_totals"] = [([2], frozenset({1}))]
    with pytest.raises(ValueError, match="excluded by node rank"):
        talent_search.prepare_seeds(shadow, prepared, [seed])
    prepared["AR"]["excluded_totals"] = []
    with pytest.raises(ValueError, match="seeded builds exceed quota"):
        talent_search.sample_catalog(shadow, prepared, 5, 42, 2, seed_builds=[seed])


def test_seed_validation_enforces_non_relaxed_locks_and_dependencies():
    shadow, prepared = seeded_fixture()
    seed = {"name": "example", "hero_group": "AR", "spec": {}, "hero": {4: 1}}
    prepared["AR"]["exploration_rules"] = {2: (1, 1)}
    with pytest.raises(ValueError, match="non-relaxed spec lock"):
        talent_search.prepare_seeds(shadow, prepared, [seed])
    prepared["AR"]["exploration_rules"] = {}
    prepared["AR"]["dependencies"] = [(("hero", 4), [("spec", 1)])]
    with pytest.raises(ValueError, match="violates dependencies"):
        talent_search.prepare_seeds(shadow, prepared, [seed])


def test_seed_requires_enabled_exploration_quota():
    shadow, prepared = seeded_fixture()
    prepared["AR"]["exploration_budget"] = 0
    seed = {"name": "example", "hero_group": "AR", "spec": {}, "hero": {4: 1}}
    with pytest.raises(ValueError, match="nonzero pool quota"):
        talent_search.sample_catalog(shadow, prepared, 6, 42, 2, seed_builds=[seed])


def test_exploration_stratum_reserves_matching_unique_builds_and_fails_if_too_large():
    class MainSearch(SmallSearch):
        def count(self, state=(0, 0, 0, None)):
            return 2 if state[0] == 0 else super().count(state)

        def _successors(self, state):
            branches = super()._successors(state)
            if state[0] == 0:
                yield next(branches)
            else:
                yield from branches

    shadow, prepared = seeded_fixture()
    prepared["AR"]["search"] = MainSearch()
    prepared["AR"]["upper_bound"] = 4
    prepared["AR"]["exploration_strata"] = [{
        "name": "no_a", "budget": 2, "rules": {1: (0, 0)}, "search": SmallSearch(),
    }]
    builds, summary = talent_search.sample_catalog(shadow, prepared, 6, 42, 20)
    selected = [item for item in builds if item.get("search_stratum") == "no_a"]
    assert len(selected) == 2
    assert all(not dict(item["spec"]).get(1) for item in selected)
    assert summary["AR"]["pools"]["exploration"]["strata"] == {"no_a": 2}
    prepared["AR"]["exploration_strata"][0]["budget"] = 3
    with pytest.raises(ValueError, match="seeds and strata exceed quota"):
        talent_search.sample_catalog(shadow, prepared, 6, 42, 20)

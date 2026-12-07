"""Select diverse talent candidates for the next simulation stage."""

import math
from collections import defaultdict


def pair_key(candidate, choice_pairs, hero_choice_pairs=()):
    spec = dict(candidate["spec"])
    hero = dict(candidate["hero"])
    for build, pairs in ((spec, choice_pairs), (hero, hero_choice_pairs)):
        for first, second in pairs:
            selected = build.pop(first, 0) + build.pop(second, 0)
            if selected:
                build[min(first, second)] = selected
    return (
        candidate["hero_group"],
        tuple(sorted(spec.items())),
        tuple(sorted(hero.items())),
    )


def promote(candidates, scores, limit, choice_pairs=(), hero_choice_pairs=()):
    """Round-robin each fight and hero, carrying paired candidates together.

    scores maps fight names to candidate IDs and their weighted DPS. This is
    rank-based screening, not an uncertainty-aware statistical test.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise ValueError("Promotion limit must be a positive integer")
    by_id = {candidate["id"]: candidate for candidate in candidates}
    if len(by_id) != len(candidates):
        raise ValueError("Duplicate candidate IDs")
    if not scores:
        raise ValueError("No fight scores supplied")
    for fight, values in scores.items():
        if set(values) != set(by_id) or any(
            not math.isfinite(value) for value in values.values()
        ):
            raise ValueError(f"{fight} scores do not cover every candidate with finite values")

    units = defaultdict(list)
    for candidate in candidates:
        units[pair_key(candidate, choice_pairs, hero_choice_pairs)].append(candidate["id"])
    unit_for = {identifier: key for key, ids in units.items() for identifier in ids}
    groups = sorted({candidate["hero_group"] for candidate in candidates})
    rankings = {}
    for group in groups:
        rankings[group] = []
        for fight in sorted(scores):
            ranking = iter(sorted(
                (identifier for identifier in by_id if by_id[identifier]["hero_group"] == group),
                key=lambda identifier: (-scores[fight][identifier], identifier),
            ))
            rankings[group].append(ranking)

    selected = set()
    counts = dict.fromkeys(groups, 0)
    positions = dict.fromkeys(groups, 0)
    while len(selected) < min(limit, len(candidates)):
        progressed = False
        for group in sorted(groups, key=lambda group: (counts[group], group)):
            for _ in rankings[group]:
                ranking = rankings[group][positions[group]]
                positions[group] = (positions[group] + 1) % len(rankings[group])
                for identifier in ranking:
                    if identifier in selected:
                        continue
                    unit = units[unit_for[identifier]]
                    if len(selected) + len(unit) > limit:
                        continue
                    selected.update(unit)
                    counts[group] += len(unit)
                    progressed = True
                    break
                if progressed:
                    break
            if progressed:
                break
        if not progressed:
            break
    if not selected:
        raise ValueError("Promotion limit is too small to preserve a paired build")
    missing = [group for group in groups if not counts[group]]
    if missing:
        raise ValueError(
            f"Promotion limit {limit} cannot preserve paired builds for every hero: {missing}"
        )
    return [candidate for candidate in candidates if candidate["id"] in selected]

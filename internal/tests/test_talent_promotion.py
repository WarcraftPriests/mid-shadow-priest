import pytest

from internal.talent_promotion import promote


def build(identifier, hero, spec):
    return {"id": identifier, "hero_group": hero, "spec": spec, "hero": [[100, 1]]}


def test_promotion_preserves_choice_pairs_and_fight_hero_diversity():
    candidates = [
        build("a", "AR", [[1, 1], [4, 1]]),
        build("b", "AR", [[2, 1], [4, 1]]),
        build("c", "VW", [[1, 1], [4, 1]]),
        build("d", "VW", [[2, 1], [4, 1]]),
        build("e", "AR", [[1, 1], [5, 1]]),
    ]
    scores = {
        "Single": {"a": 100, "b": 99, "c": 80, "d": 79, "e": 90},
        "Dungeon": {"a": 70, "b": 69, "c": 100, "d": 99, "e": 110},
    }
    selected = promote(candidates, scores, 4, [(1, 2)])
    ids = {candidate["id"] for candidate in selected}
    assert ids == {"c", "d", "e"}
    assert promote(candidates, scores, 4, [(1, 2)]) == selected


def test_promotion_rejects_missing_or_nonfinite_scores():
    candidates = [build("a", "AR", [[1, 1]])]
    with pytest.raises(ValueError, match="cover every candidate"):
        promote(candidates, {"Single": {}}, 1)
    with pytest.raises(ValueError, match="finite"):
        promote(candidates, {"Single": {"a": float("nan")}}, 1)


def test_promotion_does_not_exceed_budget_for_pairs():
    candidates = [build("a", "AR", [[1, 1]]), build("b", "AR", [[2, 1]])]
    with pytest.raises(ValueError, match="too small"):
        promote(candidates, {"Single": {"a": 2, "b": 1}}, 1, [(1, 2)])


def test_promotion_keeps_hero_choice_pairs_together():
    first = build("a", "AR", [[1, 1]])
    second = build("b", "AR", [[1, 1]])
    first["hero"], second["hero"] = [[100, 1]], [[101, 1]]
    selected = promote([first, second], {"Single": {"a": 100, "b": 99}}, 2, (), [(100, 101)])
    assert {item["id"] for item in selected} == {"a", "b"}
    with pytest.raises(ValueError, match="too small"):
        promote([first, second], {"Single": {"a": 100, "b": 99}}, 1, (), [(100, 101)])


def test_promotion_balances_heroes_and_preserves_fight_specialists():
    candidates = [
        build("ar_raid", "AR", [[10, 1]]),
        build("ar_dungeon", "AR", [[11, 1]]),
        build("vw_raid", "VW", [[12, 1]]),
        build("vw_dungeon", "VW", [[13, 1]]),
        build("ar_other", "AR", [[14, 1]]),
        build("vw_other", "VW", [[15, 1]]),
    ]
    scores = {
        "Single": dict(zip([x["id"] for x in candidates], [100, 20, 100, 20, 10, 10])),
        "Dungeons-Slice": dict(zip([x["id"] for x in candidates], [20, 100, 20, 100, 10, 10])),
    }
    selected = promote(candidates, scores, 4)
    assert {item["id"] for item in selected} == {
        "ar_raid", "ar_dungeon", "vw_raid", "vw_dungeon",
    }


def test_promotion_rejects_limit_excluding_hero():
    candidates = [build("a", "AR", [[1, 1]]), build("b", "VW", [[1, 1]])]
    with pytest.raises(ValueError, match="every hero"):
        promote(candidates, {"Single": {"a": 100, "b": 99}}, 1)

import copy

import pytest

from internal.talent_overlay import apply_overlay


def fixture():
    original = {
        "id": 10, "name": "Old", "spellId": 20, "index": 100,
        "definitionId": 30, "maxRanks": 1,
    }
    data = [{
        "className": "Priest", "specName": "Shadow", "classNodes": [],
        "specNodes": [], "heroNodes": [{
            "id": 1, "name": "Old", "type": "single", "entries": [original],
        }],
    }]
    new = {
        "id": 11, "name": "New choice", "spellId": 21, "index": 200,
        "definitionId": 31, "maxRanks": 1, "type": "passive",
    }
    overlay = {
        "entry_updates": [{"id": 10, "before": {"name": "Old", "spellId": 20},
                           "after": {"name": "Updated", "spellId": 22}}],
        "choice_updates": [{"node": 1, "original_entry": 10, "new_entry": new}],
    }
    return data, overlay


def test_overlay_applies_without_mutating_input_and_is_idempotent():
    data, overlay = fixture()
    before = copy.deepcopy(data)
    updated, changes = apply_overlay(data, overlay)
    assert data == before
    node = updated[0]["heroNodes"][0]
    assert node["type"] == "choice"
    assert node["name"] == "Updated / New choice"
    assert [entry["id"] for entry in node["entries"]] == [10, 11]
    assert len(changes) == 2
    assert apply_overlay(updated, overlay) == (updated, [])


def test_overlay_rejects_unexpected_snapshot_changes():
    data, overlay = fixture()
    data[0]["heroNodes"][0]["entries"][0]["spellId"] = 999
    with pytest.raises(ValueError, match="changed unexpectedly"):
        apply_overlay(data, overlay)
    data, overlay = fixture()
    data[0]["heroNodes"][0]["type"] = "tiered"
    with pytest.raises(ValueError, match="choice node"):
        apply_overlay(data, overlay)

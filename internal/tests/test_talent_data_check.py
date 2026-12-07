import pytest

from internal import talent_data_check


def test_snapshot_and_simc_metadata_comparison():
    data = [{
        "className": "Priest",
        "specName": "Shadow",
        "classNodes": [],
        "specNodes": [{
            "id": 12,
            "entries": [{
                "id": 34, "name": "Talent", "maxRanks": 1, "spellId": 56,
                "definitionId": 78, "index": 100,
            }],
        }],
        "heroNodes": [],
    }]
    snapshot = talent_data_check.snapshot_metadata(data)
    output = """SimulationCraft test
Name         : Talent
Entry        : 34
Node         : 12
Definition   : 78
Tree         : spec (2)
Max Rank     : 1
Spell        : 56
Req. Points  : 0
Subtree      : 0
Sel. Index   : 100

"""
    actual = talent_data_check.parse_simc_traits(output)
    assert talent_data_check.compare_metadata(snapshot, actual) == []
    actual["34"]["spell"] = 57
    assert "34" in talent_data_check.compare_metadata(snapshot, actual)[0]
    del actual["34"]
    assert "SimC=None" in talent_data_check.compare_metadata(snapshot, actual)[0]
    actual["35"] = {
        "name": "New talent", "node": 12, "tree": "hero", "spec": "shadow (258)",
    }
    assert any("35: missing from snapshot" in item
               for item in talent_data_check.compare_metadata(snapshot, actual))
    actual["36"] = {"tree": "selection", "spec": "shadow (258)"}
    assert not any("36:" in item for item in talent_data_check.compare_metadata(snapshot, actual))
    with pytest.raises(ValueError, match="no entries"):
        talent_data_check.parse_simc_traits("SimulationCraft test\n")


def test_verification_does_not_hide_query_failure(monkeypatch):
    class Result:
        returncode = 1
        stderr = "query failed"
        stdout = ""

    monkeypatch.setattr(talent_data_check.subprocess, "run", lambda *args, **kwargs: Result())
    with pytest.raises(RuntimeError, match="query failed"):
        talent_data_check.verify_simc({}, "simc", True)

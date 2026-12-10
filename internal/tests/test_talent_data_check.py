import json
from pathlib import Path
from types import SimpleNamespace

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


@pytest.mark.parametrize("ptr", [False, True])
@pytest.mark.parametrize("value, expected", [
    ("ABCDEF123456", "abcdef123456"), (None, None), ("unknown", None),
])
def test_reference_revision_reads_embedded_metadata(monkeypatch, ptr, value, expected):
    def run(command, **kwargs):
        assert f"ptr={int(ptr)}" in command
        path = Path(next(arg.removeprefix("json2=") for arg in command if arg.startswith("json2=")))
        path.write_text(json.dumps({"git_revision": value}), encoding="utf8")
        return SimpleNamespace(returncode=0, stderr="", stdout="")
    monkeypatch.setattr(talent_data_check.subprocess, "run", run)
    assert talent_data_check.reference_revision("simc", ptr) == expected


def test_reference_revision_probe_failure_is_explicit(monkeypatch):
    monkeypatch.setattr(
        talent_data_check.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stderr="probe error", stdout=""),
    )
    with pytest.raises(RuntimeError, match="probe error"):
        talent_data_check.reference_revision("simc", True)


def test_revision_warnings_compare_prefixes_and_report_each_mismatch_once(capsys):
    report = talent_data_check.revision_warnings("abcdef123456")
    report("abcdef1234567890")
    assert capsys.readouterr().out == ""
    report("123456789abcdef0")
    report("123456789abcdef0")
    output = capsys.readouterr().out
    assert output.count("WARNING") == 1
    assert "abcdef123456" in output and "123456789abcdef0" in output
    assert "may be outdated" in output
    report("unknown")
    assert "Cannot compare" in capsys.readouterr().out


def test_revision_warning_when_reference_has_no_revision(capsys):
    report = talent_data_check.revision_warnings(None)
    assert "does not report a Git revision" in capsys.readouterr().out
    report("abcdef123456")
    assert capsys.readouterr().out == ""

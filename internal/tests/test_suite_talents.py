import sys
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import suite


@pytest.mark.parametrize("ptr", [False, True])
def test_talent_suite_selects_realm_and_does_not_touch_suite_state(tmp_path, monkeypatch, capsys, ptr):
    reference = tmp_path / "simc.exe"
    reference.write_bytes(b"simc")
    state = tmp_path / "internal" / "suite.csv"
    state.parent.mkdir()
    state.write_text("existing state", encoding="utf8")
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(suite, "call_process", calls.append)
    args = ["suite.py", "--talents", "--reference-simc", str(reference), "--talent-plan"]
    if ptr:
        args.append("--ptr")
    monkeypatch.setattr(sys, "argv", args)
    suite.main()
    assert len(calls) == 1
    command = calls[0]
    assert "--confirm" in command and "--apl" in command and "--raidbots" in command
    assert "--execute" not in command
    assert ("--ptr" in command) is ptr
    assert ("--overlay" in command) is ptr
    assert command[command.index("--search") + 1].endswith("search.yml" if ptr else "search-live.yml")
    assert state.read_text(encoding="utf8") == "existing state"
    assert "Talent suite directory" in capsys.readouterr().out


def test_talent_suite_execution_and_fresh_resume_path(tmp_path, monkeypatch, capsys):
    reference = tmp_path / "simc.exe"
    reference.write_bytes(b"simc")
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(suite, "call_process", calls.append)
    run = Path("talents") / "runs" / "my-run"
    monkeypatch.setattr(sys, "argv", ["suite.py", "--talents", "--ptr", "--reference-simc", str(reference),
                                     "--talent-run-dir", str(run), "--fresh"])
    suite.main()
    assert len(calls) == 3
    assert "--execute" in calls[0]
    assert calls[0][calls[0].index("--run-dir") + 1] == str(run)
    assert calls[1] == [
        sys.executable, "-u", "talents/publish_reports.py", "--source-run", str(run),
        "--confirmation", str(run.with_name(run.name + "-confirm")),
        "--reference-simc", str(reference.resolve()), "--publish",
    ]
    assert calls[2] == [
        sys.executable, "-u", "talents/apply_builds.py", "--run-dir", str(run),
        "--confirmation", str(run.with_name(run.name + "-confirm")),
        "--reference-simc", str(reference.resolve()), "--apply",
    ]
    assert "Confirmed recommendations" in capsys.readouterr().out
    run.mkdir(parents=True)
    with pytest.raises(SystemExit):
        suite.main()


def test_talent_suite_can_skip_publication(tmp_path, monkeypatch, capsys):
    reference = tmp_path / "simc.exe"
    reference.write_bytes(b"simc")
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(suite, "call_process", calls.append)
    monkeypatch.setattr(sys, "argv", [
        "suite.py", "--talents", "--reference-simc", str(reference), "--talent-no-publish",
    ])
    suite.main()
    assert len(calls) == 1
    assert "--execute" in calls[0]
    output = capsys.readouterr().out
    assert "Chart publication skipped" in output
    assert "Config update skipped" in output


def test_talent_suite_can_publish_without_applying(tmp_path, monkeypatch, capsys):
    reference = tmp_path / "simc.exe"
    reference.write_bytes(b"simc")
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(suite, "call_process", calls.append)
    monkeypatch.setattr(sys, "argv", [
        "suite.py", "--talents", "--reference-simc", str(reference), "--talent-no-apply",
    ])
    suite.main()
    assert len(calls) == 2
    assert "--publish" in calls[1]
    assert "Config update skipped" in capsys.readouterr().out


def test_talent_suite_does_not_publish_after_failed_staging(tmp_path, monkeypatch):
    reference = tmp_path / "simc.exe"
    reference.write_bytes(b"simc")
    calls = []
    def fail(command):
        calls.append(command)
        raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr(suite, "call_process", fail)
    monkeypatch.setattr(sys, "argv", ["suite.py", "--talents", "--reference-simc", str(reference)])
    with pytest.raises(subprocess.CalledProcessError):
        suite.main()
    assert len(calls) == 1


def test_talent_suite_propagates_publication_failure(tmp_path, monkeypatch):
    reference = tmp_path / "simc.exe"
    reference.write_bytes(b"simc")
    calls = []
    def fail_publication(command):
        calls.append(command)
        if len(calls) == 2:
            raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr(suite, "call_process", fail_publication)
    monkeypatch.setattr(sys, "argv", ["suite.py", "--talents", "--reference-simc", str(reference)])
    with pytest.raises(subprocess.CalledProcessError):
        suite.main()
    assert len(calls) == 2


def test_talent_suite_propagates_apply_failure(tmp_path, monkeypatch):
    reference = tmp_path / "simc.exe"
    reference.write_bytes(b"simc")
    calls = []
    def fail_apply(command):
        calls.append(command)
        if len(calls) == 3:
            raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr(suite, "call_process", fail_apply)
    monkeypatch.setattr(sys, "argv", ["suite.py", "--talents", "--reference-simc", str(reference)])
    with pytest.raises(subprocess.CalledProcessError):
        suite.main()
    assert len(calls) == 3
    assert "--publish" in calls[1] and "--apply" in calls[2]


@pytest.mark.parametrize("option", ["--talent-no-publish", "--talent-no-apply"])
def test_publication_option_requires_talent_suite(monkeypatch, option):
    monkeypatch.setattr(sys, "argv", ["suite.py", option])
    with pytest.raises(SystemExit):
        suite.main()


def test_reference_from_local_secrets_and_precedence(tmp_path, monkeypatch):
    local = tmp_path / "local.exe"
    env = tmp_path / "env.exe"
    cli = tmp_path / "cli.exe"
    for path in (local, env, cli):
        path.write_bytes(b"simc")
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(suite, "call_process", calls.append)
    monkeypatch.setattr(suite.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(suite.importlib, "import_module", lambda name: SimpleNamespace(reference_simc=str(local)))
    monkeypatch.delenv("SIMC_PATH", raising=False)
    monkeypatch.setattr(sys, "argv", ["suite.py", "--talents", "--talent-plan"])
    suite.main()
    assert calls[-1][calls[-1].index("--reference-simc") + 1] == str(local)
    monkeypatch.setenv("SIMC_PATH", str(env))
    suite.main()
    assert calls[-1][calls[-1].index("--reference-simc") + 1] == str(env)
    monkeypatch.setattr(sys, "argv", ["suite.py", "--talents", "--talent-plan", "--reference-simc", str(cli)])
    suite.main()
    assert calls[-1][calls[-1].index("--reference-simc") + 1] == str(cli)


@pytest.mark.parametrize("value", ["", "  ", 42])
def test_invalid_local_reference_is_an_error(tmp_path, monkeypatch, value):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SIMC_PATH", raising=False)
    monkeypatch.setattr(suite.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(suite.importlib, "import_module", lambda name: SimpleNamespace(reference_simc=value))
    monkeypatch.setattr(sys, "argv", ["suite.py", "--talents", "--talent-plan"])
    with pytest.raises(SystemExit):
        suite.main()


@pytest.mark.parametrize("option", ["--local", "--dungeons", "--composite", "--trinkets", "--auto_download"])
def test_talent_suite_rejects_incompatible_filters(tmp_path, monkeypatch, option):
    reference = tmp_path / "simc.exe"
    reference.write_bytes(b"simc")
    monkeypatch.setattr(sys, "argv", ["suite.py", "--talents", "--reference-simc", str(reference), option])
    with pytest.raises(SystemExit):
        suite.main()


def test_regular_suite_never_runs_legacy_talent_entries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "internal").mkdir()
    monkeypatch.setattr(suite, "config", {"sims": {"talents": {}, "talents-top": {}, "alchemy": {}, "apl": {}}})
    calls = []
    monkeypatch.setattr(suite, "run_suite", lambda *args: calls.append(args[:2]))
    monkeypatch.setattr(sys, "argv", ["suite.py", "--exclude", "apl"])
    suite.main()
    assert calls == [("alchemy/", "composite"), ("alchemy/", "dungeons")]

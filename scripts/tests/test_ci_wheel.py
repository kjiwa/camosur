import os
import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).parent
SCRIPT = TESTS.parent / "ci-wheel.sh"


def _run(tmp_path, script, *args, check_status=0):
    bin_dir, work = tmp_path / "bin", tmp_path / "work"
    bin_dir.mkdir()
    work.mkdir()
    shutil.copy(TESTS / "stub-python3.sh", bin_dir / "python3")
    (bin_dir / "python3").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "TMPDIR": str(work),
        "STUB_CHECK_STATUS": str(check_status),
        "STUB_LOG": str(tmp_path / "calls"),
    }
    run = subprocess.run(
        ["sh", str(script), *args], env=env, capture_output=True, text=True
    )
    assert list(work.iterdir()) == []
    return run, (tmp_path / "calls").read_text()


@pytest.mark.parametrize("check_status", [0, 1])
def test_a_given_directory_is_checked_without_building(tmp_path, check_status):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "camosur-0-py3-none-any.whl").touch()

    run, calls = _run(tmp_path, SCRIPT, str(dist), check_status=check_status)

    assert run.returncode == check_status, run.stdout + run.stderr
    assert f"{dist}/camosur-0-py3-none-any.whl[openai]" in calls
    assert "-m build" not in calls
    assert [path.name for path in dist.iterdir()] == ["camosur-0-py3-none-any.whl"]


def test_a_given_directory_without_a_wheel_fails(tmp_path):
    (tmp_path / "calls").touch()

    run, calls = _run(tmp_path, SCRIPT, str(tmp_path))

    assert run.returncode == 1
    assert "no wheel" in run.stderr
    assert calls == ""


def test_a_deleted_but_unstaged_file_does_not_fail_the_build(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "scripts")
    (repo / "gone.py").touch()
    git = ["git", "-C", str(repo)]
    subprocess.run([*git, "init", "--quiet", "--template="], check=True)
    subprocess.run([*git, "add", "."], check=True)
    (repo / "gone.py").unlink()

    run, calls = _run(tmp_path, repo / "scripts" / SCRIPT.name)

    assert run.returncode == 0, run.stdout + run.stderr
    assert "-m build" in calls

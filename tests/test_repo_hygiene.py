"""Checks that personal data and secrets can never be committed."""

import subprocess

from tailor import ROOT


def _ignored(path: str) -> bool:
    result = subprocess.run(
        ["git", "check-ignore", "-q", path], cwd=ROOT, capture_output=True
    )
    return result.returncode == 0


def test_secrets_and_data_are_ignored():
    for path in [
        ".env",
        "data/master/Resume_Modi.docx",
        "data/runs/x/tailored.pdf",
        "data/cache/abc.json",
        "resume/anything.docx",
        "out/resume.pdf",
    ]:
        assert _ignored(path), f"{path} must be gitignored"


def test_env_example_is_not_ignored():
    assert not _ignored(".env.example")


def test_nothing_personal_is_tracked():
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True
    ).stdout.splitlines()
    for path in tracked:
        assert not path.startswith(("data/", "resume/")), path
        assert path != ".env", path

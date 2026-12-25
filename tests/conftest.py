import os
import subprocess
from pathlib import Path

import pytest


class Repo:
    """시험용 원본 저장소. 브랜치를 origin/* 로도 보이게 한다."""

    def __init__(self, path: Path):
        self.path = path
        self.day = 0
        path.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "core.quotepath", "false")
        self.git("config", "core.precomposeunicode", "false")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args, **env):
        full = {**os.environ, "GIT_AUTHOR_NAME": "26000-작성자", "GIT_AUTHOR_EMAIL": "secret@example.com",
                "GIT_COMMITTER_NAME": "26000-작성자", "GIT_COMMITTER_EMAIL": "secret@example.com", **env}
        return subprocess.run(["git", *args], cwd=self.path, env=full, check=True, capture_output=True).stdout.decode().strip()

    def commit(self, subject, files=None, delete=(), branch=None, create=False):
        if branch:
            self.git("switch", "-q", *(["-c"] if create else []), branch)
        for name in delete:
            self.git("rm", "-q", "--", name)
        for name, data in (files or {}).items():
            f = self.path / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data if isinstance(data, bytes) else data.encode())
            self.git("add", "--", name)
        self.day += 1
        when = f"2026-01-{self.day:02d}T12:00:00+0900"
        self.git("commit", "-q", "--allow-empty", "-m", subject, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        name = self.git("branch", "--show-current")
        self.git("update-ref", f"refs/remotes/origin/{name}", "HEAD")
        return self.git("rev-parse", "HEAD")

    def blob(self, path, ref="HEAD"):
        return self.git("rev-parse", f"{ref}:{path}")


@pytest.fixture
def git_repo(tmp_path):
    return Repo(tmp_path / "source")

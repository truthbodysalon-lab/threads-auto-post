#!/usr/bin/env python3
"""add → commit → push を、失敗してもリポジトリを壊さずに行う（2026-12-24）。

zutsu_threads.py（図解カード）と image_post.py（画像投稿）が使う。作った理由:
pull --rebase に身元（user.name/email）が渡っておらず、GitHub Actions でほかの push と重なると
rebase が「身元不明」で失敗し、rebase 途中（detached HEAD）のまま残って3回とも失敗していた。
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "github-actions[bot]@users.noreply.github.com"


def redact(text: str) -> str:
    """git の出力からトークンらしき物を伏せ、要点だけの1行にする"""
    t = re.sub(r"//[^/\s@]+@", "//[省略]@", text or "")
    t = re.sub(r"\b(?:gh[pousr]|github_pat)_\w+", "[省略]", t)
    t = re.sub(r"(?i)(authorization|access_token|token|password)([=:]\s*).+", r"\1\2[省略]", t)
    lines = [x.strip() for x in t.splitlines() if x.strip() and not x.strip().startswith("hint:")]
    return " / ".join(lines[-4:])[:300]


def commit_and_push(base: Path, paths: list, msg: str, log, pull_args: tuple = (), force_bot: bool = False,
                    attempts: int = 3) -> bool:
    """paths を commit して push する。push が弾かれたら pull --rebase して出し直す。
    pull に失敗したら自分が始めた rebase を必ず中止して元のブランチへ戻す。戻り値=push できたか"""

    def git(*args, timeout=60):
        return subprocess.run(["git", "-C", str(base), *args], capture_output=True, text=True,
                              errors="replace", timeout=timeout)

    def failed(what, r) -> None:
        log(f"git {what} 失敗(rc={r.returncode}): {redact(r.stderr or r.stdout)}")

    def rebasing() -> bool:
        for name in ("rebase-merge", "rebase-apply"):
            p = git("rev-parse", "--git-path", name).stdout.strip()
            if p and (Path(base) / p).exists():
                return True
        return False

    try:
        ident: list[str] = []
        if force_bot or not git("config", "user.name").stdout.strip() or not git("config", "user.email").stdout.strip():
            ident = ["-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}"]
        if rebasing():   # ほかの処理が rebase 中なら触らない
            log("git: rebase の途中なので push を見送り（手を付けない）")
            return False
        branch = git("symbolic-ref", "-q", "--short", "HEAD").stdout.strip()
        r = git("add", "--", *[str(p) for p in paths])
        if r.returncode != 0:
            failed("add", r)
            return False
        r = git(*ident, "commit", "-q", "-m", msg)
        if r.returncode != 0 and git("diff", "--cached", "--quiet").returncode != 0:
            failed("commit", r)
            return False
        for i in range(attempts):
            r = git("push", "-q", timeout=120)
            if r.returncode == 0:
                return True
            failed("push", r)
            if i == attempts - 1:
                break
            try:
                p = git(*ident, "pull", "-q", "--rebase", "--autostash", *pull_args, timeout=120)
                if p.returncode != 0:
                    failed("pull --rebase", p)
            finally:
                if rebasing():
                    a = git(*ident, "rebase", "--abort")
                    if a.returncode != 0:
                        failed("rebase --abort", a)
                if branch and git("symbolic-ref", "-q", "--short", "HEAD").stdout.strip() != branch:
                    c = git("checkout", "-q", branch)
                    if c.returncode != 0:
                        failed("checkout", c)
        return False
    except Exception as e:
        log(f"git失敗: {type(e).__name__}: {redact(str(e))}")
        return False

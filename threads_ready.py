#!/usr/bin/env python3
"""Threadsの「準備がまだの投稿を公開しようとして失敗する」対策（頭痛・ダイエット共通・2027-01-02 masa指示「同じエラーが起きないように修正して」）。

2026-12-31 20:00: ダイエットのツリー3つ目で、下書き（コンテナ）を作って2秒後に公開したら
「Media Not Found」（HTTP 400 / code 24 / error_subcode 4279009）になった。エラー文に OAuthException と書かれているため
停止の判定に当たり、1/2 12:06まで約40時間、全枠の投稿が止まった。

ここでやること: ①公開の前に準備完了(FINISHED)を待つ ②このエラーの時だけ、同じ下書きの公開を待ってやり直す
（下書きは1回しか公開できず、このエラーは「まだ何も出ていない」なので二重投稿にならない。ほかのエラーではやり直さない）
③止まったままの時は1日1回知らせる
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from datetime import datetime
from pathlib import Path


def is_not_ready(err) -> bool:
    """「下書きがまだ見つからない」だけのエラーか。制限・警告・認証切れではない"""
    return bool(re.search(r'"error_subcode"\s*:\s*4279009\b', str(err or "")))


def wait_ready(http, base: str, cid: str, token: str, is_pause=lambda e: False, sleeper=None, tries: int = 10) -> bool:
    """準備完了まで待つ（読み取りだけ・最長 約30秒）。確認できない時は False を返し、公開は試す。
    下書きそのものが壊れている時だけ例外（まだ何も出ていない）"""
    sleeper = sleeper or time.sleep
    q = urllib.parse.urlencode({"fields": "status", "access_token": token})
    for i in range(tries):
        try:
            st = http(f"{base}/{cid}?{q}", None, "GET").get("status")
        except Exception as e:
            if is_pause(str(e)):
                return False   # 制限・認証切れは読み直さない。直後の公開で従来どおり停止を判定する
            st = None          # まだ見えない・通信エラー → 待って確認し直す
        if st in ("FINISHED", "PUBLISHED"):
            return True
        if st in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"投稿の下書きの準備に失敗({st})。この枠は出していません")
        if i < tries - 1:
            sleeper(3)
    return False


def publish(http, base: str, uid: str, cid: str, token: str, is_pause=lambda e: False, sleeper=None,
            wait: bool = True, attempts: int = 3) -> str:
    """下書きを公開して投稿IDを返す。やり直すのは is_not_ready の時だけ・同じ下書きで"""
    sleeper = sleeper or time.sleep
    if wait:
        wait_ready(http, base, cid, token, is_pause, sleeper)
    for n in range(1, attempts + 1):
        try:
            return http(f"{base}/{uid}/threads_publish", {"creation_id": cid, "access_token": token}, "POST")["id"]
        except Exception as e:
            if n == attempts or not is_not_ready(e):
                raise
            sleeper(10 * n)


def paused_reminder(path: Path, now: datetime, name: str) -> str | None:
    """止まったままなら、翌日から1日1回（8時以降の最初の枠）だけ知らせる文を返し、知らせた日を停止ファイルに書く。
    since の無い停止ファイル（人が手で置いたもの）は、わざと止めているとみなして知らせない"""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        since = datetime.fromisoformat(d["since"])
    except Exception:
        return None
    today = now.date().isoformat()
    if since.date() >= now.date() or now.hour < 8 or d.get("last_reminded") == today:
        return None
    d["last_reminded"] = today
    path.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return (f"🙋手動操作のお願い: {name}Threadsの投稿が {since.month}/{since.day} {since:%H:%M} から止まったままです\n"
            f"理由: {str(d.get('reason') or '')[:150]}\n"
            f"Claude Codeに「{name}Threadsを再開して」と伝えてください（止まっている間は1本も出ません）")

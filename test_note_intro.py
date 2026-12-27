#!/usr/bin/env python3
"""note紹介の検査（通信・投稿はしない）。実行: python3 test_note_intro.py"""
import json
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

import auto_post as ap
import inspector
import note_intro as ni
import x_post

ARTS = [{"key": "n2", "url": "https://note.com/truth_nagaoka/n/n2", "title": "長岡市で睡眠と自律神経が肩こりを招く理由", "published": "2026-12-27"},
        {"key": "n1", "url": "https://note.com/truth_nagaoka/n/n1", "title": "長岡市で腰痛と骨盤の歪み", "published": "2026-12-26"}]

# 全ての一言が検品を通り、文字数が収まる
url = "https://note.com/truth_nagaoka/n/n084c16a81171"
for hook in [h for _, hs in ni.TOPICS for h in hs] + ni.GENERIC:
    for acct in ("nagaoka", "truth"):
        r = inspector.inspect_post(ni.threads_body(hook), acct, log=False)
        assert r[0], (hook, r)
    assert x_post.weighted_len(ni.x_text(hook, url)) <= 280, hook
    assert "http" not in ni.threads_body(hook)

# 使った記事は避け、直近の一言は繰り返さない
a = ni.pick([], ni.threads_body, articles=ARTS, today=date(2026, 12, 27))
assert a["key"] == "n2"
used = [{"date": "2026-12-27", "note_key": "n2", "hook": a["hook"]}]
assert ni.pick(used, ni.threads_body, articles=ARTS, today=date(2026, 12, 28))["key"] == "n1"
used.append({"date": "2026-12-28", "note_key": "n1", "hook": "x"})
assert ni.pick(used, ni.threads_body, articles=ARTS, today=date(2026, 12, 29)) is None
assert ni.pick(used, ni.threads_body, articles=ARTS, today=date(2027, 2, 1))["key"] == "n2"

# 投稿の流れ（APIは差し替え・台帳は一時ファイル）
tmp = Path(tempfile.mkdtemp())
ap.ACCOUNTS["nagaoka"]["posted"] = tmp / "posted.jsonl"
ap.ACCOUNTS["nagaoka"]["autopost_log"] = tmp / "auto.log"
calls = []
ap.post_to_threads = lambda acct, text, skip_dup=False: calls.append(("post", text)) or "P1"
ap.post_reply_to_threads = lambda acct, pid, text: calls.append(("reply", pid, text)) or "R1"
ap._notify_discord = lambda t: calls.append(("notify", t)) or True
ap.dg_is_duplicate = lambda n, a: False
ap._account_blocked = lambda a: False
ap._last_post_epoch = lambda a: 0.0
ap._mark_last_post = lambda a: None
ni.fetch_articles = lambda pages=4: ARTS


class Noon(datetime):
    hour_ = 13

    @classmethod
    def now(cls, tz=None):
        return datetime(*date.today().timetuple()[:3], cls.hour_, 0)


ap.datetime = Noon
Noon.hour_ = 8
ap._run_note_intro()
assert not calls, "12時前は出さない"
Noon.hour_ = 13
ap._run_note_intro()
ap._run_note_intro()
assert [c[0] for c in calls] == ["post", "reply"], calls   # 1日1本
assert "http" not in calls[0][1] and ARTS[0]["url"] in calls[1][2] and calls[1][1] == "P1"
assert ap._posted_count_today("nagaoka") == 1, "1日の本数の内数に数える"
if "-v" in sys.argv:
    print(calls[0][1], calls[1][2], sep="\n--- 返信 ---\n")
print("OK test_note_intro")

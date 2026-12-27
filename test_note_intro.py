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

# ── 2026-12-27 追加: truth と頭痛（開始は既定で99＝止めている。ここでは差し替えて動かす） ──
import zutsu_threads as z
import generate_remix

assert ni.NOTE_INTRO_HOUR == {"nagaoka": 12, "truth": 99, "zutsu": 99} or "--started" in sys.argv
ART2 = [{"key": f"h{i}", "url": f"https://note.com/truth_nagaoka/n/h{i}", "title": t, "published": f"2026-12-2{7 - i}"}
        for i, t in enumerate(["長岡市で睡眠と肩こり・頭痛", "長岡市で鉄分不足と頭痛", "長岡市で腰痛と骨盤の歪み", "長岡市で天気と頭痛"])]
NOTE_HEADS = [h for hs in ni.ZUTSU_HOOKS.values() for h in hs] + ni.ZUTSU_GENERIC
for h in NOTE_HEADS:
    t = ni.zutsu_body(h)
    assert not z.inspect_text(t, False), (h, z.inspect_text(t, False))
    assert not z.stock_phrase_errors(t, []), (h, z.stock_phrase_errors(t, []))
    assert "頭" in h
for h in [h for hs in ni.TRUTH_HOOKS.values() for h in hs] + ni.TRUTH_GENERIC:
    r = inspector.inspect_post(ni.truth_body(h), "truth", log=False)
    assert r[0], (h, r)
    assert len(h) <= 60, h
assert set(ni.TRUTH_HOOKS) == set(ni.ZUTSU_HOOKS) == {w[0] for w, _ in ni.TOPICS}
all_sets = [{h for _, hs in ni.TOPICS for h in hs} | set(ni.GENERIC),
            {h for hs in ni.TRUTH_HOOKS.values() for h in hs} | set(ni.TRUTH_GENERIC), set(NOTE_HEADS)]
assert not (all_sets[0] & all_sets[1]) and not (all_sets[0] & all_sets[2]) and not (all_sets[1] & all_sets[2])
# 頭痛は題名が頭痛の話の記事だけ・合う記事が無ければ出さない
assert ni.pick([], ni.zutsu_body, articles=[ART2[2]], style="zutsu") is None
assert ni.pick([], ni.zutsu_body, articles=ART2, style="zutsu", avoid_keys={"h0", "h1"})["key"] == "h3"

# truth: 台帳3つで記事が重ならない
ni.fetch_articles = lambda pages=4: ART2
base = Path(tempfile.mkdtemp())
ni.used_today.__defaults__ = (base,)
ap.ACCOUNTS["nagaoka"]["posted"] = base / "log_nagaoka_posted.jsonl"
ap.ACCOUNTS["truth"]["posted"] = base / "log_truth_posted.jsonl"
ap.ACCOUNTS["truth"]["autopost_log"] = base / "auto.log"
import watchdog_ci
watchdog_ci.api_count_today = lambda a: 0
saved = dict(ni.NOTE_INTRO_HOUR)
calls.clear()
Noon.hour_ = 13
ap._run_note_intro("nagaoka")
ni.NOTE_INTRO_HOUR["truth"] = 99
Noon.hour_ = 17
ap._run_note_intro("truth")
assert len(calls) == 2, "99の間は出ない"
ni.NOTE_INTRO_HOUR["truth"] = 16
Noon.hour_ = 15
ap._run_note_intro("truth")
assert len(calls) == 2
Noon.hour_ = 22   # 遅い回しか残っていない日
ap._run_note_intro("truth")
assert [c[0] for c in calls] == ["post", "reply"] * 2
assert calls[1][2].split()[-1] != calls[3][2].split()[-1], "同じ記事"

# 頭痛: 止めている間は通常投稿 → 始めると22:30で1本・23:15は通常
zlog = base / "log_zutsu_posted.jsonl"
now = datetime(*date.today().timetuple()[:3], 22, 38, tzinfo=z.JST)
ni.NOTE_INTRO_HOUR["zutsu"] = 99
assert not z.note_intro_due("22:30", [], now)
ni.NOTE_INTRO_HOUR["zutsu"] = 20
assert [s for s in z.SLOTS if z.note_intro_due(s, [], now)] == ["22:30", "23:15"]
assert not set(ni.ZUTSU_NOTE_SLOTS) & (z.CTA_SLOTS | z.IMAGE_SLOTS | z.LOCAL_SLOTS)
import os
os.environ["THREADS_ACCESS_TOKEN_ZUTSU"] = "dummy"
z.notify = lambda m: calls.append(("notify", m))
calls.clear()
z.run(slot="22:30", now=now, log_path=zlog, pause_path=base / "pause.json", fetch=lambda t, n: [],
      publisher=lambda t, u, x: calls.append(("post", x)) or "Z1",
      reply_publisher=lambda t, u, x, p: calls.append(("reply", p, x)) or "Z2", sleeper=lambda s: None)
assert [c[0] for c in calls] == ["post", "reply"], calls
assert "http" not in calls[0][1] and "プロフィール" not in calls[0][1] and "note.com" in calls[1][2]
entry = json.loads(zlog.read_text())
assert entry["slot"] == "22:30" and entry["kind"] == "note_intro"
assert z.slot_guard(z.read_log(zlog), "22:30", now)   # その枠は使用済み＝本数は増えない
assert not z.note_intro_due("23:15", z.read_log(zlog), now)
keys = [e["note_key"] for n in ni.LEDGERS for e in ni.records(base / n)]
assert len(keys) == len(set(keys)) == 3, keys
ni.NOTE_INTRO_HOUR.update(saved)
print("OK test_note_intro（truth・頭痛）")

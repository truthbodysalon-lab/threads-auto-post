#!/usr/bin/env python3
"""
投稿インサイト取得・分析スクリプト
両アカウントの投稿パフォーマンス（いいね・閲覧・返信）を取得して分析する。

使い方:
  python3 insights.py           # 両アカウント分析
  python3 insights.py truth     # truth_body_salon のみ
  python3 insights.py masa      # masahide_takahashi_ のみ
"""

import json
import os
import sys
import urllib.request
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from collections import defaultdict

BASE = Path(__file__).parent

_ENV = BASE / ".env"   # 無い場所（集計だけ読み込む側）でも import で落とさない
for line in (_ENV.read_text().splitlines() if _ENV.exists() else []):
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        os.environ[k.strip()] = v.strip()

ACCOUNTS = {
    "truth": {
        "name": "@truth_body_salon",
        "token": os.environ.get("THREADS_ACCESS_TOKEN_TRUTH", ""),
        "user_id": os.environ.get("THREADS_USER_ID_TRUTH", ""),
        "insights_file": BASE / "insights_truth.json",
        "past_posts_file": BASE / "past_posts.json",
    },
    "nagaoka": {
        "name": "@truth_nagaoka",
        "token": os.environ.get("THREADS_ACCESS_TOKEN_NAGAOKA", ""),
        "user_id": os.environ.get("THREADS_USER_ID_NAGAOKA", ""),
        "insights_file": BASE / "insights_nagaoka.json",
        "past_posts_file": BASE / "past_posts_nagaoka.json",
    },
    "masa": {
        "name": "@masahide_takahashi_",
        "token": os.environ.get("THREADS_ACCESS_TOKEN_MASA", ""),
        "user_id": os.environ.get("THREADS_USER_ID_MASA", ""),
        "insights_file": BASE / "insights_masa.json",
        "past_posts_file": BASE / "past_posts_masa.json",
    },
}

BASE_URL = "https://graph.threads.net/v1.0"

# 2026-12-22: 投稿直後の閲覧は伸びきっていない（実測: 6〜24hの中央値は72h以降の約半分以下・24〜72hはほぼ同じ）。
# 勝ち負け・削除・ワーストの判定は、指標を取った時点で48時間以上たった投稿だけで行う。
MATURE_HOURS = 48
_TS_FMT = "%Y-%m-%dT%H:%M:%S%z"
HISTORY_DAYS = 35


def is_mature(p: dict, hours: int = MATURE_HOURS) -> bool:
    """指標の取得時刻(fetched_at・無ければ今) − 投稿時刻 が hours 以上か。時刻が読めなければ False。"""
    try:
        ts = datetime.strptime(p.get("timestamp", ""), _TS_FMT)
        at = (datetime.strptime(p["fetched_at"], _TS_FMT) if p.get("fetched_at")
              else datetime.now(timezone.utc))
    except (ValueError, TypeError):
        return False
    return at - ts >= timedelta(hours=hours)


def history_file(acct: str) -> Path:
    return BASE / f"metrics_history_{acct}.json"


def merge_history(acct: str, posts: list, days: int = HISTORY_DAYS):
    """指標が取れた投稿を id ごとに残す（past_postsは直近200本で上書きされるため）。"""
    path = history_file(acct)
    try:
        hist = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        hist = {}
    for p in posts:
        if "views" in p and p.get("id"):
            hist[str(p["id"])] = {k: p[k] for k in
                                  ("timestamp", "views", "like_count", "replies_count", "fetched_at") if k in p}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    hist = {k: v for k, v in hist.items() if v.get("timestamp", "")[:10] >= cutoff}
    path.write_text(json.dumps(hist, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


# ── API取得 ────────────────────────────────────────

def fetch_post_insights(mid: str, token: str) -> dict:
    """1投稿のいいね・閲覧・返信を /insights エッジから取得。
    ※ /threads の fields= で like_count/views を指定するとnull/500になるため、
      必ずこの media insights エンドポイントを使う。"""
    url = f"{BASE_URL}/{mid}/insights?metric=likes,views,replies&access_token={token}"
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            data = json.loads(r.read())
    except Exception:
        return {}
    out = {}
    for m in data.get("data", []):
        name = m.get("name")
        vals = m.get("values")
        if vals:
            out[name] = vals[-1].get("value", 0)
        elif "total_value" in m:
            out[name] = m["total_value"].get("value", 0)
    return out


def fetch_posts_with_metrics(acct: str, limit: int = 100, mature_only: bool = False) -> list:
    a = ACCOUNTS[acct]
    # 1) 投稿リスト（id/text/timestampのみ。指標はここでは取れない）
    url = (
        f"{BASE_URL}/{a['user_id']}/threads"
        f"?fields=id,text,timestamp"
        f"&limit={limit}&access_token={a['token']}"
    )
    all_posts = []
    try:
        while url and len(all_posts) < limit:
            with urllib.request.urlopen(url, timeout=20) as r:
                data = json.loads(r.read())
            all_posts.extend(data.get("data", []))
            url = data.get("paging", {}).get("next")
    except Exception:
        # ネットワーク障害時は取得済み分で打ち切って部分データで継続（全体クラッシュ回避）
        pass

    # 48時間未満を使わない呼び出し元は、その分の指標取得を省く（APIの回数と実行時間を増やさない）
    if mature_only:
        all_posts = [p for p in all_posts if is_mature(p)]

    # 2) 各投稿の指標を insights エッジから取得して付与
    for p in all_posts:
        ins = fetch_post_insights(p["id"], a["token"])
        p["fetched_at"] = datetime.now(timezone.utc).strftime(_TS_FMT)
        # 取れた指標だけ入れる（取得失敗を「0回」にしない・2026-12-22）
        for src, dst in (("likes", "like_count"), ("views", "views"), ("replies", "replies_count")):
            if src in ins:
                p[dst] = ins[src]
    return all_posts


# ── 分析 ──────────────────────────────────────────

def analyze(posts: list, acct: str) -> dict:
    # テキストなし・テスト投稿を除外
    valid = [
        p for p in posts
        if p.get("text") and "テスト投稿" not in p.get("text", "") and "views" in p
    ]

    if not valid:
        return {}

    total = len(valid)
    total_likes = sum(p.get("like_count", 0) for p in valid)
    total_views = sum(p.get("views", 0) for p in valid)
    total_replies = sum(p.get("replies_count", 0) for p in valid)

    avg_likes = total_likes / total
    avg_views = total_views / total

    # TOP10（いいね順）
    sorted_by_likes = sorted(valid, key=lambda p: p.get("like_count", 0), reverse=True)
    top10 = [
        {
            "text": p["text"][:80],
            "likes": p.get("like_count", 0),
            "views": p.get("views", 0),
            "replies": p.get("replies_count", 0),
            "date": p.get("timestamp", "")[:10],
        }
        for p in sorted_by_likes[:10]
    ]

    # TOP10（閲覧順）= 閲覧がKPI。毎朝のサブエージェントEはこちらを学習源にする。
    # 「実際に伸びた投稿の1文目の型・切り口・長さ」を再現させるため、本文を長めに保持。
    sorted_by_views = sorted(valid, key=lambda p: p.get("views", 0), reverse=True)
    top10_by_views = [
        {
            "text": p["text"][:120],
            "views": p.get("views", 0),
            "likes": p.get("like_count", 0),
            "date": p.get("timestamp", "")[:10],
        }
        for p in sorted_by_views[:10]
    ]
    # 最低層（閲覧ワースト10）= 避けるべき型を学ぶ
    worst10_by_views = [
        {"text": p["text"][:80], "views": p.get("views", 0), "date": p.get("timestamp", "")[:10]}
        for p in [x for x in sorted_by_views if is_mature(x)][-10:]
    ]

    # 文字数帯別パフォーマンス
    def char_bucket(text):
        n = len(text)
        if n < 50: return "〜50字"
        if n < 100: return "50〜100字"
        if n < 150: return "100〜150字"
        return "150字以上"

    bucket_stats = defaultdict(lambda: {"count": 0, "likes": 0, "views": 0})
    for p in valid:
        b = char_bucket(p.get("text", ""))
        bucket_stats[b]["count"] += 1
        bucket_stats[b]["likes"] += p.get("like_count", 0)
        bucket_stats[b]["views"] += p.get("views", 0)

    bucket_avg = {
        b: {
            "count": s["count"],
            "avg_likes": round(s["likes"] / s["count"], 2),
            "avg_views": round(s["views"] / s["count"], 2),
        }
        for b, s in bucket_stats.items()
    }

    # 最近7日間 vs それ以前
    seven_days_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    recent = [p for p in valid if p.get("timestamp", "")[:10] >= seven_days_ago]
    recent_avg_likes = sum(p.get("like_count", 0) for p in recent) / len(recent) if recent else 0

    return {
        "account": ACCOUNTS[acct]["name"],
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total_posts": total,
        "total_likes": total_likes,
        "total_views": total_views,
        "total_replies": total_replies,
        "avg_likes": round(avg_likes, 2),
        "avg_views": round(avg_views, 2),
        "recent_7days_count": len(recent),
        "recent_7days_avg_likes": round(recent_avg_likes, 2),
        "top10_by_likes": top10,
        "top10_by_views": top10_by_views,
        "worst10_by_views": worst10_by_views,
        "performance_by_length": bucket_avg,
    }


def print_report(result: dict):
    print(f"\n{'='*50}")
    print(f"📊 {result['account']} インサイトレポート")
    print(f"   更新: {result['updated_at']}")
    print(f"{'='*50}")
    print(f"  総投稿数:     {result['total_posts']}件")
    print(f"  平均いいね:   {result['avg_likes']}")
    print(f"  平均閲覧:     {result['avg_views']}")
    print(f"  直近7日間:    {result['recent_7days_count']}本 / 平均いいね {result['recent_7days_avg_likes']}")

    print(f"\n📌 文字数別パフォーマンス")
    for bucket, stat in sorted(result["performance_by_length"].items()):
        print(f"  {bucket}: {stat['count']}件 / 平均いいね {stat['avg_likes']} / 平均閲覧 {stat['avg_views']}")

    print(f"\n🏆 TOP10（いいね順）")
    for i, p in enumerate(result["top10_by_likes"], 1):
        print(f"  {i}. いいね{p['likes']} 閲覧{p['views']} [{p['date']}]")
        print(f"     {p['text'][:60].replace(chr(10), ' ')}")


def run(acct: str):
    from account_ownership import is_local
    if not is_local(acct):
        return
    name = ACCOUNTS[acct]["name"]
    print(f"{name} の投稿を取得中...")
    try:
        posts = fetch_posts_with_metrics(acct, limit=200)
        print(f"  {len(posts)}件取得")

        # 0件取得（checkpoint等でAPIが空を返す）時は既存の past_posts/insights を空で上書きしない
        if not posts:
            print("  ⚠ 0件取得のため past_posts / insights の更新をスキップ（既存データ保持）")
            return

        if not any("views" in p for p in posts):
            print("  ⚠ 指標が1件も取れないため past_posts / insights の更新をスキップ（既存データ保持）")
            return

        # past_posts更新
        past_file = ACCOUNTS[acct]["past_posts_file"]
        with open(past_file, "w") as f:
            json.dump(posts, f, ensure_ascii=False, indent=2)
        merge_history(acct, posts)

        # 分析
        result = analyze(posts, acct)

        # 保存
        insights_file = ACCOUNTS[acct]["insights_file"]
        with open(insights_file, "w") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)

        print_report(result)
        print(f"\n  → {insights_file.name} に保存しました")
        if acct == "masa":   # 2026-11-26 masa指示「投稿の反応パターンを見ながら随時更新して」: よく見られる時間帯を数え直す
            try:
                import masa_hour_report
                masa_hour_report.run()
            except Exception as e:
                print(f"  ⚠ 時間帯の集計に失敗（投稿には影響なし）: {type(e).__name__}")

    except urllib.error.HTTPError as e:
        print(f"  ERROR: {e.read().decode()}")


def main():
    target = sys.argv[1].lower() if len(sys.argv) > 1 else "all"
    if target == "truth":
        run("truth")
    elif target == "nagaoka":
        run("nagaoka")
    elif target == "masa":
        run("masa")
    else:
        run("truth")
        print()
        run("nagaoka")
        print()
        run("masa")


if __name__ == "__main__":
    main()

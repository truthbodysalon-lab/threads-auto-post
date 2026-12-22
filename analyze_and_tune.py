#!/usr/bin/env python3
"""
投稿パフォーマンス分析 + 生成重み自動調整

毎朝9時に launchd から実行される。
- insights_*.json（API取得データ）とfeedback.jsonl（手動評価）を統合
- パターン別スコアを計算してweights_*.jsonを更新
- 分析レポートをObsidianに保存

使い方:
  python3 analyze_and_tune.py         # 両アカウント分析
  python3 analyze_and_tune.py truth   # truth のみ
  python3 analyze_and_tune.py --quiet # サイレント（launchd用）
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).parent
TODAY = date.today().strftime("%Y-%m-%d")
QUIET = "--quiet" in sys.argv

MYFILES = Path("/Users/mt112/Desktop/my files/myfiles")
# 2026-09-20調査: このMYFILES/REPORT_DIRはanalyze_and_tune.py内で書き込み専用
# （save_obsidian_report内のmkdir+write_textのみ。全文grep済みで、このリポジトリ内の
# どのスクリプトもREPORT_DIRを読み戻していない）。書くジョブは既知パスなら通る非対称性
# （launchdはDesktop配下の新規ファイル作成はOK・読み取りのみDENIED）に該当するため、
# 読み戻しが無い今の設計では実害なし。よって変更しない（人がFinder/Obsidianで見るだけの出力）。
REPORT_DIR = MYFILES / "SNS・Threads" / "分析レポート"

ACCOUNTS = {
    "truth": {
        "name": "@truth_body_salon",
        "log": BASE / "log_truth.jsonl",
        "posted": BASE / "log_truth_posted.jsonl",
        "insights": BASE / "insights_truth.json",
        "weights": BASE / "weights_truth.json",
        "patterns": ["quote_empathy", "insight", "education", "story", "workmom", "ranking", "question", "selfcare_casual", "variety"],
        "default_weights": {
            "quote_empathy": 6,
            "insight": 5,
            "education": 5,
            "story": 3,
            "workmom": 2,
            "ranking": 4,
            "question": 3,
            "selfcare_casual": 5,
            "variety": 25,
        },
    },
    "nagaoka": {
        "name": "@truth_nagaoka",
        "log": BASE / "log_nagaoka.jsonl",
        "posted": BASE / "log_nagaoka_posted.jsonl",
        "insights": BASE / "insights_nagaoka.json",
        "weights": BASE / "weights_nagaoka.json",
        "patterns": ["keisei_target", "keisei_risk", "keisei_kyokan", "keisei_casual", "quote_empathy", "insight", "education", "story", "ranking", "question", "hochi_risk", "variety"],
        "default_weights": {
            "keisei_target": 7,   # 軽症者ターゲット（メイン）
            "keisei_risk":   5,   # 軽症放置リスク
            "keisei_kyokan": 4,   # 軽症者共感
            "keisei_casual": 5,   # 口語共感・呼びかけ（堀式参考）
            "quote_empathy": 5,
            "insight":       5,
            "education":     4,
            "story":         3,
            "ranking":       4,
            "question":      3,
            "hochi_risk":    5,
            "variety":       32,
        },
    },
    "masa": {
        "name": "@masahide_takahashi_",
        "log": BASE / "log_masa.jsonl",
        "posted": BASE / "log_masa_posted.jsonl",
        "insights": BASE / "insights_masa.json",
        "weights": BASE / "weights_masa.json",
        "patterns": ["insight", "education", "story", "cta", "ranking", "question", "variety"],
        "default_weights": {
            "insight": 7,
            "education": 6,
            "story": 3,
            "cta": 3,
            "ranking": 4,
            "question": 3,
            "variety": 45,
        },
    },
}

FEEDBACK_FILE = BASE / "feedback.jsonl"
FOLLOWERS_HISTORY = BASE / "followers_history.json"
LINE_HISTORY = BASE / "line_history.json"


# ── パターン検出 ───────────────────────────────────

def detect_pattern(text: str, acct: str) -> str:
    if acct == "nagaoka":
        if any(w in text for w in ["多いよね", "ちょろい", "ちょうどいい", "ほんとに", "逆ですよ", "ですよね", "「私も」"]):
            return "keisei_casual"
        if any(w in text for w in ["まだ我慢できる", "軽症のうち", "軽いうちに", "まだ大丈夫", "まだ薬を飲む"]):
            return "keisei_target"
        if any(w in text for w in ["慢性化する前", "放置は禁物", "月に2〜3回", "我慢できる範囲"]) and "[COMMENT]" in text:
            return "keisei_risk"
        if any(w in text for w in ["大げさかな", "後回しにして", "病院に行くほど", "整体に来るのは"]):
            return "keisei_kyokan"
        if any(w in text for w in ["TOP3", "3選", "3つ", "1位", "2位"]):
            return "ranking"
        if any(w in text for w in ["コメントで教えて", "当てはまりますか", "A：", "B："]):
            return "question"
        if text.startswith("「"):
            return "quote_empathy"
        if "[COMMENT]" in text and any(w in text for w in ["放置", "自律神経", "慢性化"]):
            return "hochi_risk"
        lines = [l for l in text.split("\n") if l.strip()]
        if len(lines) <= 2:
            return "insight"
        if any(c in text for c in ["▶", "◎", "①", "②"]):
            return "education"
        if any(w in text for w in ["長岡", "先日", "お客様"]):
            return "story"
        return "insight"
    elif acct == "truth":
        if any(w in text for w in ["1日3分", "1日1分", "1日たった", "寝る前の", "一生付き合う", "頑張らなくていい", "やめるだけ"]):
            return "selfcare_casual"
        if any(w in text for w in ["TOP3", "3選", "3つ", "1位", "2位", "1）", "2）"]):
            return "ranking"
        if any(w in text for w in ["コメントで教えて", "当てはまりますか", "A：", "B："]):
            return "question"
        if text.startswith("「"):
            return "quote_empathy"
        lines = [l for l in text.split("\n") if l.strip()]
        if len(lines) <= 2:
            return "insight"
        if any(c in text for c in ["▶", "◎", "①", "②"]):
            return "education"
        if any(w in text for w in ["ワーママ", "育児", "家事も"]):
            return "workmom"
        if any(w in text for w in ["長岡", "先日", "お客様", "整体師"]):
            return "story"
        return "insight"
    else:
        if any(w in text for w in ["TOP3", "3選", "共通点", "1位", "2位"]):
            return "ranking"
        if any(w in text for w in ["コメントで教えて", "当てはまりますか", "A：", "どれだと思う"]):
            return "question"
        if any(c in text for c in ["①", "②", "③"]):
            return "education"
        if any(w in text for w in ["先日", "お客様"]):
            return "story"
        if any(w in text for w in ["LINE登録", "プロフィールのリンク", "相談"]):
            return "cta"
        return "insight"


# ── データ収集 ────────────────────────────────────

def load_feedback_scores(acct: str) -> dict:
    """パターン別フィードバックスコア {pattern: score} を返す"""
    if not FEEDBACK_FILE.exists():
        return {}
    scores = defaultdict(lambda: {"good": 0, "bad": 0})
    for l in FEEDBACK_FILE.read_text().splitlines():
        try:
            e = json.loads(l)
            if e.get("account") != acct:
                continue
            pattern = e.get("pattern") or detect_pattern(e.get("text", ""), acct)
            if e.get("rating") == "good":
                scores[pattern]["good"] += 1
            elif e.get("rating") == "bad":
                scores[pattern]["bad"] += 1
        except Exception:
            pass
    # スコア = good - bad*2 (badをより重く)
    return {p: v["good"] - v["bad"] * 2 for p, v in scores.items()}


def load_api_scores(acct: str) -> dict:
    """insights.json からパターン別APIスコアを計算"""
    insights_file = ACCOUNTS[acct]["insights"]
    if not insights_file.exists():
        return {}

    try:
        data = json.loads(insights_file.read_text())
    except Exception:
        return {}

    # past_posts.json から各投稿のパターンを特定してスコア付け
    past_file = ACCOUNTS[acct].get("past_posts_file") or BASE / f"past_posts_{acct}.json"
    if acct == "truth":
        past_file = BASE / "past_posts.json"
    if not past_file.exists():
        return {}

    try:
        posts = json.loads(past_file.read_text())
    except Exception:
        return {}

    avg_likes = data.get("avg_likes", 0)
    pattern_scores = defaultdict(list)
    from insights import is_mature

    for p in posts:
        text = p.get("text", "")
        likes = p.get("like_count", 0)
        views = p.get("views", 0)
        # 投稿から48時間未満と指標が取れていないものは点にしない（2026-12-22）
        if not text or (likes == 0 and views == 0) or not is_mature(p):
            continue
        # 閲覧(views)がKPI。閲覧を主信号にし、いいねは補助係数に（旧: likes+views*0.01 はいいね偏重で閲覧をほぼ無視していた）
        score = views + likes * 5
        pattern = detect_pattern(text, acct)
        pattern_scores[pattern].append(score)

    if not pattern_scores:
        return {}

    # 全体平均との差分でスコア化
    all_scores = [s for ss in pattern_scores.values() for s in ss]
    overall_avg = sum(all_scores) / len(all_scores) if all_scores else 1

    result = {}
    for pattern, scores in pattern_scores.items():
        if len(scores) < 5:   # 本数が少ない型は0点（segment_report の min_n と同じ5本）
            result[pattern] = 0.0
            continue
        avg = sum(scores) / len(scores)
        # 全体平均からの乖離を-3〜+3にスケール
        diff = (avg - overall_avg) / (overall_avg + 0.001)
        result[pattern] = round(diff * 3, 2)

    return result


# ── フォロワー増加スコア（KPI直結）────────────────

def _posts_by_date(acct: str) -> dict:
    """投稿日 -> [text, ...] を返す（log_*_posted.jsonl から）"""
    posted = ACCOUNTS[acct]["posted"]
    by_date = defaultdict(list)
    if not posted.exists():
        return by_date
    for l in posted.read_text().splitlines():
        try:
            e = json.loads(l)
            d = e.get("date")
            t = e.get("text", "")
            if d and t:
                by_date[d].append(t)
        except Exception:
            pass
    return by_date


def _attribute_deltas_to_patterns(acct: str, series: list) -> dict:
    """日次デルタ系列 [{date, delta}, ...] を、その日に投稿したパターンへ
    按分し、パターン別スコア（-3〜+3程度）を返す共通処理。"""
    if len(series) < 2:
        return {}  # デルタを算出できる履歴がまだ足りない

    by_date = _posts_by_date(acct)
    if not by_date:
        return {}

    credit = defaultdict(float)
    for snap in series:
        d = snap.get("date")
        delta = snap.get("delta", 0)
        posts = by_date.get(d, [])
        if not posts or delta == 0:
            continue
        day_patterns = defaultdict(int)
        for t in posts:
            day_patterns[detect_pattern(t, acct)] += 1
        total = sum(day_patterns.values())
        for pat, cnt in day_patterns.items():
            credit[pat] += delta * (cnt / total)

    if not credit:
        return {}

    # 信号量に応じた信頼度減衰: 日次デルタの絶対量が少ないうちはspread正規化で
    # ±3級に増幅しない（LINE解除1件(-1)が×係数3でviews実測のapi_scoresを圧殺し、
    # 最高評価のinsightを最低重みに逆転させた2026-07-15の事故対策）
    total_abs = sum(abs(s.get("delta", 0)) for s in series if by_date.get(s.get("date")))
    confidence = min(1.0, total_abs / 10)

    vals = list(credit.values())
    avg = sum(vals) / len(vals) if vals else 0
    spread = max(abs(max(vals) - avg), abs(min(vals) - avg), 1.0)
    return {pat: round((c - avg) / spread * 3 * confidence, 2) for pat, c in credit.items()}


def load_follower_scores(acct: str) -> dict:
    """フォロワー増加デルタを、その日の投稿パターンへ按分したスコア。
    「いいね」ではなく「実際にフォロワーが増えた型」を増やすKPIシグナル。"""
    if not FOLLOWERS_HISTORY.exists():
        return {}
    try:
        history = json.loads(FOLLOWERS_HISTORY.read_text())
    except Exception:
        return {}
    return _attribute_deltas_to_patterns(acct, history.get(acct, []))


def load_line_scores(acct: str) -> dict:
    """LINE登録（友だち追加）デルタを、その日の投稿パターンへ按分したスコア。
    最終KPI=LINE登録に繋がった型。現状はmasaのみ（harness連携）。"""
    if not LINE_HISTORY.exists():
        return {}
    try:
        history = json.loads(LINE_HISTORY.read_text())
    except Exception:
        return {}
    return _attribute_deltas_to_patterns(acct, history.get(acct, []))


# ── 重み計算 ──────────────────────────────────────

def compute_new_weights(acct: str, feedback_scores: dict, api_scores: dict,
                        follower_scores: dict | None = None,
                        line_scores: dict | None = None) -> dict:
    follower_scores = follower_scores or {}
    line_scores = line_scores or {}
    defaults = ACCOUNTS[acct]["default_weights"].copy()
    patterns = ACCOUNTS[acct]["patterns"]

    new_weights = {}
    for pattern in patterns:
        base = defaults.get(pattern, 5)
        fb = feedback_scores.get(pattern, 0)
        api = api_scores.get(pattern, 0)
        fol = follower_scores.get(pattern, 0)
        line = line_scores.get(pattern, 0)
        # 優先度: LINE登録=最終KPI(係数3) > 手動FB(2)・フォロワー増(2)・閲覧実測(2)
        # api(=views+likes*5の乖離)は月間閲覧KPIに直結するため係数1→2に引き上げ
        # （2026-07-15: 係数1では高閲覧パターンが日次デルタのノイズに埋没していた）
        adjustment = line * 3 + fb * 2 + fol * 2 + api * 2
        new_w = round(base + adjustment)
        # 最小1、最大20にクランプ
        new_weights[pattern] = max(1, min(20, new_w))

    return new_weights


def save_weights(acct: str, weights: dict, feedback_scores: dict, api_scores: dict,
                 follower_scores: dict | None = None, line_scores: dict | None = None):
    out = {
        "updated_at": TODAY,
        "pattern_weights": weights,
        "feedback_scores": feedback_scores,
        "api_scores": api_scores,
        "follower_scores": follower_scores or {},
        "line_scores": line_scores or {},
    }
    ACCOUNTS[acct]["weights"].write_text(
        json.dumps(out, ensure_ascii=False, indent=2)
    )


# ── 負け投稿→dead_openings 自動追記PDCA（2026-07-21・Brain記事有料本文第12回）──
# 「負けた投稿を1行、禁止リストに足すたびに工場は賢くなる」。
# past_posts_{acct}.json（Threads API実測views・timestamp付き）から、
# 十分に露出時間を経た(3日以上)低views投稿の1行目モチーフを抽出し、
# 同一モチーフが3件以上負けている場合のみ feedback.json の dead_openings_auto へ
# 前方一致regexとして追記する。inspector.py が dead_openings と合わせて参照する。

FEEDBACK_JSON = BASE / "feedback.json"
DEAD_AUTO_MAX_PER_RUN = 2    # 暴走防止: 1実行あたり最大2件
DEAD_AUTO_MAX_TOTAL = 30     # 暴走防止: 自動追記の累計上限（全アカウント合算）
DEAD_MOTIF_LEN = 8           # 1行目の先頭8文字をモチーフとする
DEAD_MIN_LOSSES = 3          # 同一モチーフが3件以上負けていたら追記


def _is_funnel_post(text: str) -> bool:
    """導線投稿（goals.json保護・prune対象外）の判定。除外は広めに取る=保守的。
    LINE/lin.ee/診断/HPB/店舗アクセス/プロフィール誘導(cta_profile)を全て除外する。"""
    t = text or ""
    if any(m in t for m in ("lin.ee", "LINE", "zutsu-shindan", "beauty.hotpepper.jp",
                            "プロフィール")):
        return True
    if "長岡駅" in t and "車で5分" in t:  # 店舗アクセスアンカー
        return True
    return False


def _load_past_posts_with_views(acct: str) -> list[dict]:
    """past_posts_{acct}.json から {text, views, timestamp} を返す（3日以上経過のみ）。"""
    past_file = BASE / ("past_posts.json" if acct == "truth" else f"past_posts_{acct}.json")
    if not past_file.exists():
        return []
    try:
        posts = json.loads(past_file.read_text(encoding="utf-8"))
    except Exception:
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(days=3)
    out = []
    for p in posts:
        text = p.get("text", "")
        ts_raw = p.get("timestamp", "")
        if not text or not ts_raw or "views" not in p:
            continue
        try:
            ts = datetime.strptime(ts_raw, "%Y-%m-%dT%H:%M:%S%z")
        except Exception:
            continue
        if ts > cutoff:
            continue  # 投稿から3日未満はまだ露出が続くため対象外
        try:
            views = int(p.get("views", 0) or 0)
        except Exception:
            views = 0
        out.append({"text": text, "views": views})
    return out


def _existing_dead_patterns(fb: dict, acct: str) -> list[str]:
    """既存のdead_openings（手動）+ dead_openings_auto（自動）の当該アカウント分regex一覧。"""
    d = fb.get("dead_openings", {}) or {}
    pats = list(d.get("all", []) or []) + list(d.get(acct, []) or [])
    for e in (fb.get("dead_openings_auto", {}) or {}).get(acct, []) or []:
        pats.append(e.get("regex", "") if isinstance(e, dict) else str(e))
    return [p for p in pats if p]


def _count_auto_total(fb: dict) -> int:
    auto = fb.get("dead_openings_auto", {}) or {}
    return sum(len(v or []) for v in auto.values())


def update_dead_openings_from_losers(acct: str, feedback_path: Path = None) -> list[dict]:
    """負け投稿の1行目モチーフを dead_openings_auto[acct] へ追記する。
    仕様: 下位10% かつ views < 中央値の25% の投稿（導線投稿除く）から
    1行目先頭8文字をモチーフとして抽出し、同一モチーフ3件以上でregex化。
    1実行2件まで・累計30件まで。追記した項目のリストを返す（テスト検証用）。"""
    fpath = feedback_path or FEEDBACK_JSON
    posts = _load_past_posts_with_views(acct)
    if len(posts) < 20:
        return []  # 統計が成立しない少数データでは何もしない（保守的）

    views_sorted = sorted(p["views"] for p in posts)
    n = len(views_sorted)
    median = views_sorted[n // 2]
    if median <= 0:
        return []  # viewsが取得できていないデータでは判定しない
    bottom_cut = views_sorted[max(0, n // 10 - 1)]  # 下位10%の境界値
    loser_threshold = median * 0.25

    losers = [p for p in posts
              if p["views"] <= bottom_cut and p["views"] < loser_threshold
              and not _is_funnel_post(p["text"])]
    if not losers:
        return []

    motifs = Counter()
    for p in losers:
        first = p["text"].split("\n")[0].strip()
        if len(first) >= DEAD_MOTIF_LEN:
            motifs[first[:DEAD_MOTIF_LEN]] += 1

    try:
        fb = json.loads(fpath.read_text(encoding="utf-8"))
    except Exception:
        return []

    existing = _existing_dead_patterns(fb, acct)
    added = []
    for motif, cnt in motifs.most_common():
        if cnt < DEAD_MIN_LOSSES:
            break  # most_common順なのでこれ以降は全て未満
        if len(added) >= DEAD_AUTO_MAX_PER_RUN:
            break
        if _count_auto_total(fb) + len(added) >= DEAD_AUTO_MAX_TOTAL:
            if not QUIET:
                print(f"  [dead_openings] 自動追記の累計上限({DEAD_AUTO_MAX_TOTAL})到達 → 追記停止")
            break
        # 既存パターンとの重複防止: 同一regexがある/既存パターンがモチーフにマッチする場合はスキップ
        regex = "^" + re.escape(motif)
        dup = False
        for pat in existing:
            try:
                if pat == regex or re.search(pat, motif):
                    dup = True
                    break
            except re.error:
                continue
        if dup:
            continue
        added.append({"regex": regex, "motif": motif, "losses": cnt,
                      "auto": True, "added": TODAY})

    if not added:
        return []

    auto = fb.setdefault("dead_openings_auto", {})
    auto.setdefault(acct, []).extend(added)
    fb["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    fpath.write_text(json.dumps(fb, ensure_ascii=False, indent=2), encoding="utf-8")

    for a in added:
        # 記事の教訓「負けた投稿を1行、禁止リストに足すたびに工場は賢くなる」— 監査用に必ず1行出す
        print(f"  [dead_openings] {acct}: 負けモチーフ追記 「{a['motif']}」({a['losses']}敗) → {a['regex']}")
    return added


# ── レポート生成 ──────────────────────────────────

def build_report_lines(acct: str, old_weights: dict, new_weights: dict,
                        feedback_scores: dict, api_scores: dict,
                        follower_scores: dict | None = None,
                        line_scores: dict | None = None) -> list[str]:
    follower_scores = follower_scores or {}
    line_scores = line_scores or {}
    name = ACCOUNTS[acct]["name"]

    # KPIサマリー（フォロワー・LINE登録）
    summary_parts = []
    if FOLLOWERS_HISTORY.exists():
        try:
            hist = json.loads(FOLLOWERS_HISTORY.read_text()).get(acct, [])
            if hist:
                week_delta = sum(s.get("delta", 0) for s in hist[-7:])
                summary_parts.append(f"フォロワー: {hist[-1]['followers']}人 / 直近7日 {week_delta:+}")
        except Exception:
            pass
    if LINE_HISTORY.exists():
        try:
            lh = json.loads(LINE_HISTORY.read_text()).get(acct, [])
            if lh:
                week_delta = sum(s.get("delta", 0) for s in lh[-7:])
                summary_parts.append(f"LINE登録: {lh[-1]['friends']}人 / 直近7日 {week_delta:+}")
        except Exception:
            pass

    lines = [
        f"## {name}",
        "",
    ]
    if summary_parts:
        lines += [f"> {' ｜ '.join(summary_parts)}", ""]
    lines += [
        "| パターン | 旧重み | 新重み | FB | フォロワー増の日に出ていた型(仮説) | LINE増の日に出ていた型(仮説) | API |",
        "|---------|-------|-------|----|----------|------|----|",
    ]
    for pattern in ACCOUNTS[acct]["patterns"]:
        old = old_weights.get(pattern, "-")
        new = new_weights.get(pattern, "-")
        fb = feedback_scores.get(pattern, 0)
        fol = round(follower_scores.get(pattern, 0), 2)
        line = round(line_scores.get(pattern, 0), 2)
        api = round(api_scores.get(pattern, 0), 2)
        arrow = "↑" if isinstance(old, (int, float)) and isinstance(new, (int, float)) and new > old else ("↓" if isinstance(old, (int, float)) and isinstance(new, (int, float)) and new < old else ("→" if isinstance(old, (int, float)) else "?"))
        lines.append(f"| {pattern} | {old} | **{new}** {arrow} | {fb:+} | {fol:+} | {line:+} | {api:+} |")

    lines += ["", "---", ""]
    return lines


def save_obsidian_report(report_lines: list[str]):
    try:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        out = REPORT_DIR / f"分析_{TODAY}.md"
        out.write_text("\n".join(report_lines), encoding="utf-8")
        if not QUIET:
            print(f"  → Obsidian保存: {out}")
    except Exception as e:
        if not QUIET:
            print(f"  [WARN] Obsidian保存失敗: {e}")


# ── LINE登録の取得（ローカル専用）──────────────────

def refresh_line_history():
    """line_tracker を呼んで line_history.json を最新化する。
    harness DB はローカルにしか無いため、DBが無い環境では静かにスキップ。"""
    try:
        import line_tracker
        line_tracker.main()
    except Exception as e:
        if not QUIET:
            print(f"  [WARN] LINE登録取得スキップ: {e}")


def refresh_follower_history():
    """follower_tracker を呼んで followers_history.json を最新化する。
    CIのgit競合で履歴が飛ぶのを避け、ローカルの本ジョブで毎日確実に蓄積する。"""
    try:
        import follower_tracker
        follower_tracker.main()
    except Exception as e:
        if not QUIET:
            print(f"  [WARN] フォロワー取得スキップ: {e}")


# ── 重み・履歴をGitHubへ同期 ───────────────────────

def sync_to_github():
    """ローカルで更新した重み・KPI履歴をGitHubへpushし、
    GitHub Actionsのgenerate.ymlが最新の重みで生成できるようにする。"""
    import subprocess
    files = [
        "weights_truth.json", "weights_nagaoka.json", "weights_masa.json",
        "followers_history.json", "line_history.json",
        # dead_openings_auto の追記を正本(origin/main)へ反映する（2026-07-21）。
        # ローカルは30分毎に reset --hard されるため、pushしないと自動追記が消える。
        "feedback.json",
    ]
    files = [f for f in files if (BASE / f).exists()]
    try:
        subprocess.run(["git", "add", *files], cwd=str(BASE), check=False)
        diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(BASE))
        if diff.returncode == 0:
            return  # 変更なし
        subprocess.run(
            ["git", "commit", "-m", f"chore: KPI連動の重み更新 {TODAY} [skip ci]"],
            cwd=str(BASE), check=False,
        )
        # push（とリモート競合の解決）は git_sync.py に委譲。
        # ここで直接 pull --rebase すると、他ジョブの未ステージ変更があるとき
        # 『cannot pull with rebase: You have unstaged changes』で失敗するため、
        # stash安全・冪等な git_sync.py に一本化してerror.log汚染を防ぐ。
        import sys as _sys
        subprocess.run([_sys.executable, "git_sync.py"], cwd=str(BASE), check=False)
        if not QUIET:
            print("  → 重み・KPI履歴をGitHubへ同期（git_sync経由）")
    except Exception as e:
        if not QUIET:
            print(f"  [WARN] GitHub同期スキップ: {e}")


# ── メイン ────────────────────────────────────────

def run(acct: str) -> list[str]:
    from account_ownership import is_local
    if not is_local(acct):
        return []
    name = ACCOUNTS[acct]["name"]
    if not QUIET:
        print(f"\n{name} 分析中...")

    # 既存の重みを読む
    wfile = ACCOUNTS[acct]["weights"]
    if wfile.exists():
        old_data = json.loads(wfile.read_text())
        old_weights = old_data.get("pattern_weights", ACCOUNTS[acct]["default_weights"])
    else:
        old_weights = ACCOUNTS[acct]["default_weights"].copy()

    feedback_scores = load_feedback_scores(acct)
    api_scores = load_api_scores(acct)
    follower_scores = load_follower_scores(acct)
    line_scores = load_line_scores(acct)
    new_weights = compute_new_weights(acct, feedback_scores, api_scores, follower_scores, line_scores)
    save_weights(acct, new_weights, feedback_scores, api_scores, follower_scores, line_scores)

    # 負け投稿→dead_openings自動追記PDCA（2026-07-21・失敗しても重み更新は完了済みなので続行）
    try:
        update_dead_openings_from_losers(acct)
    except Exception as e:
        if not QUIET:
            print(f"  [WARN] dead_openings自動追記スキップ: {e}")

    if not QUIET:
        print(f"  パターン重み更新:")
        for p, w in new_weights.items():
            old = old_weights.get(p, "?")
            arrow = "↑" if isinstance(old, (int, float)) and w > old else ("↓" if isinstance(old, (int, float)) and w < old else ("→" if isinstance(old, (int, float)) else "?"))
            fol = follower_scores.get(p, 0)
            line = line_scores.get(p, 0)
            tags = []
            if line: tags.append(f"LINE増の日の型(仮説) {line:+}")
            if fol: tags.append(f"フォロワー増の日の型(仮説) {fol:+}")
            tag = f"  ({', '.join(tags)})" if tags else ""
            print(f"    {p:<18} {old} → {w} {arrow}{tag}")

    return build_report_lines(acct, old_weights, new_weights, feedback_scores, api_scores, follower_scores, line_scores)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    target = args[0].lower() if args else "all"

    # KPI（フォロワー数・LINE登録）を最新化してから採点する
    refresh_follower_history()
    refresh_line_history()

    report_lines = [
        f"# Threads 投稿分析レポート｜{TODAY}",
        f"> 更新: {datetime.now().strftime('%H:%M')}",
        "",
        "---",
        "",
    ]

    if target == "truth":
        report_lines += run("truth")
    elif target == "nagaoka":
        report_lines += run("nagaoka")
    elif target == "masa":
        report_lines += run("masa")
    else:
        report_lines += run("truth")
        report_lines += run("nagaoka")
        report_lines += run("masa")

    save_obsidian_report(report_lines)
    sync_to_github()

    if not QUIET:
        print("\n  完了。generate_remix.py は次回から新しい重みで生成します。")


if __name__ == "__main__":
    main()

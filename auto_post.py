#!/usr/bin/env python3
"""
自動投稿スクリプト（確認なし・自動エラー修正）
launchd から30分おきに呼ばれ、両アカウントに1本ずつ投稿する。
投稿時間帯: 6:00〜23:00

自動エラー対処:
  - 投稿データなし  → 自動生成して続行
  - トークン期限切れ → 自動リフレッシュして再試行
  - ネットワーク系  → 最大3回リトライ
  - レート制限      → 60秒待機後リトライ
"""

from __future__ import annotations

import fcntl
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
try:
    from duplicate_guard import (
        normalize_text as dg_normalize,
        is_duplicate as dg_is_duplicate,
        mark_pending as dg_mark_pending,
        mark_posted as dg_mark_posted,
        marked_today as dg_marked_today,
    )
except ImportError:
    def dg_normalize(t): return t
    def dg_is_duplicate(t, a): return False
    def dg_mark_pending(t, a): pass
    def dg_mark_posted(t, a, pid): pass
    def dg_marked_today(t, a): return False

try:
    import inspector as _inspector
except Exception:
    _inspector = None

# 2026-10-23 masa承認: Buffer（別系統・@masahide_takahashi_ に1日10枠）の枠±30分は、
# Buffer直近のテーマ・型と重なる候補を後回しにする（masaのみ・本数は減らさない・失敗時は従来挙動）
try:
    import buffer_overlap as _buffer_overlap
except Exception:
    _buffer_overlap = None


def inspect_before_post(text: str, acct: str):
    """投稿直前の検品ゲート（2026-07-21）。inspector未読込・例外時はフェイルオープン
    （検品で全停止しない。既存の自動エラー回復方針と同じ思想）。
    2026-10-07: masaのみ抽象度チェック(_is_abstract_masa)を追加。本文＋コメント部分の両方を見る。
    NGは呼び出し側が既存の検品NG処理（消費済みにして次候補へ・全停止しない）で扱う。"""
    if not text:
        return True, []
    ok, reasons = True, []
    if _inspector is not None:
        try:
            ok, reasons = _inspector.inspect_post(text, acct)
        except Exception:
            ok, reasons = True, []
    if ok and acct == "masa":
        try:
            from generate_remix import _abstract_reasons_masa
            ar = _abstract_reasons_masa(text)
            if ar:
                ok, reasons = False, ["masa抽象度NG: " + "; ".join(ar)]
        except Exception:
            pass
    return ok, reasons

from truth_owner_voice import to_owner_voice   # truthは「当院」を使わない（キュー・台帳の照合・投稿直前）

# get_next_post / get_posted_texts で使う正規化（duplicate_guard と同じロジック）
_normalize_post_key = dg_normalize

BASE = Path(__file__).parent
ERROR_LOG = BASE / "error.log"
LOCK_FILE = BASE / ".autopost.lock"
POST_HOUR_START = 6
POST_HOUR_END = 23
MAX_RETRY = 3

ACCOUNTS = {
    "truth": {
        "name": "@truth_body_salon",
        "log": BASE / "log_truth.jsonl",
        "posted": BASE / "log_truth_posted.jsonl",
        "token_key": "THREADS_ACCESS_TOKEN_TRUTH",
        "uid_key": "THREADS_USER_ID_TRUTH",
        "autopost_log": BASE / "autopost_truth.log",
        "bridge_text": "ご予約・詳細はこちらから 👇",
    },
    "nagaoka": {
        "name": "@truth_nagaoka",
        "log": BASE / "log_nagaoka.jsonl",
        "posted": BASE / "log_nagaoka_posted.jsonl",
        "token_key": "THREADS_ACCESS_TOKEN_NAGAOKA",
        "uid_key": "THREADS_USER_ID_NAGAOKA",
        "autopost_log": BASE / "autopost_nagaoka.log",
        "bridge_text": "ご予約・詳細はこちらから 👇",
    },
    "masa": {
        "name": "@masahide_takahashi_",
        "log": BASE / "log_masa.jsonl",
        "posted": BASE / "log_masa_posted.jsonl",
        "token_key": "THREADS_ACCESS_TOKEN_MASA",
        "uid_key": "THREADS_USER_ID_MASA",
        "autopost_log": BASE / "autopost_masa.log",
        "bridge_text": "詳しくはこちら 👇",
    },
}
BASE_URL = "https://graph.threads.net/v1.0"
ENV_FILE = BASE / ".env"


# ── .env 読み書き ─────────────────────────────────────

def load_env():
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ[k.strip()] = v.strip()

def save_env_key(key: str, value: str):
    lines = ENV_FILE.read_text().splitlines()
    new_lines, updated = [], False
    for line in lines:
        if line.strip().startswith(f"{key}="):
            new_lines.append(f"{key}={value}")
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        new_lines.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(new_lines) + "\n")
    os.environ[key] = value

load_env()


# ── ログ ──────────────────────────────────────────────

def log_info(acct: str, msg: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}\n"
    print(line, end="")
    with open(ACCOUNTS[acct]["autopost_log"], "a") as f:
        f.write(line)

def log_error(msg: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] ERROR: {msg}\n"
    print(line, end="", file=sys.stderr)
    with open(ERROR_LOG, "a") as f:
        f.write(line)


# ── Claude APIで2本目コメント生成 ───────────────────────────

ACCOUNT_PERSONAS = {
    # 2026-12-24 masa決定: 店ではなく「人（院長）」のアカウント。一人称は「僕」
    "truth": "整体院トゥルースの院長・髙橋雅英の個人アカウント。新潟県長岡市で、肩こり・頭痛に悩む人の相談を受けている整体師。一人称は「僕」（「私」「当院」は使わない）。自分の体験・経歴・考え、お客様の話、数字は、投稿内容に書かれていないものを作らない。「治る」「必ず良くなる」のような効果の断言はしない。",
    "masa": "髙橋雅英（インスタ集客の先生）の個人アカウント。月商50万→100万円を目指す店舗オーナー・個人事業主向けに、Instagramを使った店舗の新規集客のノウハウ・考え方・賢い使い方（スマホ1つで作れる動画広告・キャッチコピーの作り方・AIを使ったインスタ運用を含む）を、運用のハードルを下げる伝え方（1日1分・スマホだけ・撮影や編集なしでもOK・フォロワーが少なくてもOK）で、明日使える知識として発信する。中学生にも分かる言葉で、面談・金額・店舗名や所在地・創作した統計は書かない。専門用語はわかりやすい言葉に置き換える（例: MEO対策→グーグルマップで上に出る工夫）。"
        # 2026-10-07 masa指示のルールA〜Cを、2026-11-26 masa指示「形式的な文章で飽きられるから話し言葉に近い文章で」で改定（宛先の必須は廃止）
        "【必須ルール】A.コメントは話し言葉で書く（例「だからこれやってください」「これだけでいいからやってみて」）。1行目で何の話かを名指しする（例「保存が多い投稿の見つけ方は、この3つだけ。」）。「難しくないです。3つだけ。」のような何の話か分からない書き出しはしない。手順を書くときも①②③の箇条書きにせず「まず、〜。次に、〜。最後に、〜。」と話すように書く。B.Instagramの具体的な機能・操作名（プロフィール1行目・ハイライト・固定投稿・リールの冒頭1秒・ストーリーズのスタンプ・保存数・インサイトのリーチ等）を必ず入れる。「大切なのは継続です」「意識してください」「工夫が必要です」「価値を届けましょう」のような抽象的な文は書かない。C.ノウハウは言い切り、最後は今日やってほしいこと1つを、何を・どこで・何分でかが分かるように話し言葉で頼む。",
}

_BRIDGE_DISABLED = False  # 2026-07-03: Anthropic API(従量課金)→Gemini API(既存キー・無料枠)に切替


def _load_gemini_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "")
    if key:
        return key
    # ~/.claude/secrets/gemini.env が正本（2026-07-03ローテーション後）。~/.env は旧キーの可能性あり
    for path in ("~/.claude/secrets/gemini.env", "~/.zshenv", "~/.env"):
        try:
            with open(os.path.expanduser(path)) as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("export "):
                        line = line[len("export "):]
                    if line.startswith("GEMINI_API_KEY"):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            continue
    return ""


def _bridge_default(clean_text: str, acct: str) -> str:
    """Gemini不可・不採用時の既定コメント。masaは情報量のある固定の具体ノウハウ（投稿テーマ別の手順）を返す
    （2026-10-07: 「詳しくはこちら」だけの空コメントを廃止）。他アカウントは従来どおり。"""
    if acct == "masa":
        try:
            from masa_insta_content import masa_bridge_fallback
            return masa_bridge_fallback(clean_text)
        except Exception:
            pass
    return ACCOUNTS[acct].get("bridge_text", "詳しくはこちら 👇")


def _masa_bridge_bad(text: str) -> list[str]:
    """masaのブリッジコメントが抽象的ならNG理由を返す（空=合格）。検査器が読めない時はフェイルオープン。"""
    try:
        from generate_remix import _abstract_reasons_masa_comment
        return _abstract_reasons_masa_comment(text)
    except Exception:
        return []


def generate_bridge_comment(clean_text: str, acct: str) -> str:
    """メイン投稿の内容をもとにGemini APIで補足説明コメントを生成する。失敗時はデフォルトテキストを返す。
    masaは抽象的なコメント(手順/具体例＋機能名なし・抽象語)を弾き、1回だけ再生成→それでもNGなら固定の具体ノウハウ。"""
    global _BRIDGE_DISABLED
    api_key = _load_gemini_key()
    if not api_key or _BRIDGE_DISABLED:
        return _bridge_default(clean_text, acct)

    persona = ACCOUNT_PERSONAS.get(acct, "")
    if acct == "masa":
        conditions = (
            "【条件】\n"
            "- 投稿内容を、読んだ人が今日そのまま実行できる具体的なノウハウに落とす\n"
            "- 手順は「① ② ③」の番号付き2〜4ステップ。実際に書く文言は「」で囲んで例を示す\n"
            "- Instagramの具体的な機能・操作名（プロフィール1行目・ハイライト・固定投稿・リールの冒頭1秒・ストーリーズのスタンプ・保存数・インサイトのリーチ等）を必ず入れる\n"
            "- 誰に向けた話かが分かるように、院長・店主・サロンオーナー等の対象を明示する\n"
            "- 「大切なのは」「意識して」「工夫が必要」「価値を届ける」のような抽象的な文は絶対に書かない\n"
            "- 最後は『今日は、〇〇を△分でやってください』のように、何を・どこに・何分で、を1つだけ書く\n"
            "- 150〜350文字程度。絵文字は使わない\n"
            "- URLや「ご予約はこちら」などの案内は絶対に含めない\n"
            "- コメント本文のみを出力（前置き・説明不要）\n\n"
        )
        max_len = 400
    else:
        conditions = (
            "【条件】\n"
            "- 投稿内容の原因・メカニズム・具体的な補足情報を解説する\n"
            "- 100〜180文字程度\n"
            "- 自然な話し言葉。絵文字は1〜2個まで\n"
            "- URLや「ご予約はこちら」などの案内は絶対に含めない\n"
            "- コメント本文のみを出力（前置き・説明不要）\n\n"
        )
        max_len = 250
    prompt = (
        f"あなたは{persona}\n\n"
        "以下のThreads投稿（1/3）に続く、2/3のコメントを書いてください。\n"
        + conditions +
        f"【投稿内容】\n{clean_text}"
    )

    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        # thinkingBudget:0 で思考トークンを止めないと、maxOutputTokens を思考が食い潰して本文が途切れる
        "generationConfig": {"maxOutputTokens": 768 if acct == "masa" else 512, "thinkingConfig": {"thinkingBudget": 0}},
    }, ensure_ascii=False).encode()

    # 503(高負荷)・429(レート制限)は一時的なので、モデルを変えつつ最大3回試す
    attempts = ["gemini-flash-latest", "gemini-flash-lite-latest", "gemini-flash-latest"]
    regen_used = False  # masa: 抽象的だった場合の再生成は1回だけ
    for i, model in enumerate(attempts):
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
            data=payload,
            headers={"content-type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                result = json.loads(r.read())
            parts = result["candidates"][0]["content"].get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            # 途切れ・極端な長短は不採用（デフォルト文の方がマシ）
            if text and 40 <= len(text) <= max_len and result["candidates"][0].get("finishReason") == "STOP":
                if acct != "masa":
                    return text
                bad = _masa_bridge_bad(text)
                if not bad:
                    return text
                print(f"[generate_bridge_comment] masaコメントが抽象的のため不採用: {'; '.join(bad)[:80]}", file=sys.stderr)
                if regen_used:
                    break  # 2回連続NG → 固定の具体ノウハウ
                regen_used = True
                continue  # 1回だけ再生成
        except Exception as e:
            body = ""
            if isinstance(e, urllib.error.HTTPError):
                try:
                    body = e.read().decode()
                except Exception:
                    body = ""
            # 認証エラー等の恒久的失敗は以降スキップ（無駄打ち・ログ連発を止める）
            if isinstance(e, urllib.error.HTTPError) and e.code in (400, 401, 403):
                if not _BRIDGE_DISABLED:
                    print(f"[generate_bridge_comment] Gemini APIが恒久エラーのため、以降はデフォルト文に固定: {body[:120]}", file=sys.stderr)
                _BRIDGE_DISABLED = True
                break
            if i < len(attempts) - 1:
                time.sleep(3)
    return _bridge_default(clean_text, acct)


# ── トークン自動リフレッシュ ──────────────────────────────

def refresh_token(acct: str) -> bool:
    token = os.environ.get(ACCOUNTS[acct]["token_key"], "")
    url = f"{BASE_URL}/refresh_access_token?grant_type=th_refresh_token&access_token={token}"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            data = json.loads(r.read())
        new_token = data.get("access_token", "")
        if new_token:
            save_env_key(ACCOUNTS[acct]["token_key"], new_token)
            log_info(acct, f"トークン自動リフレッシュ完了")
            return True
    except Exception as e:
        log_error(f"{ACCOUNTS[acct]['name']} トークンリフレッシュ失敗: {e}")
    return False


# ── 投稿データ管理 ────────────────────────────────────

def get_posted_indices(acct: str, today: str) -> set:
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return set()
    return {
        json.loads(l)["index"]
        for l in pfile.read_text().splitlines()
        if l.strip() and json.loads(l).get("date") == today
    }

def _legacy_posted_indices(acct: str, today: str) -> set:
    """text フィールドの無い旧形式エントリー（indexだけ記録していた時代）の index 集合。"""
    pfile = ACCOUNTS[acct]["posted"]
    out = set()
    if not pfile.exists():
        return out
    for l in pfile.read_text().splitlines():
        if not l.strip():
            continue
        try:
            e = json.loads(l)
        except Exception:
            continue
        if e.get("date") == today and not e.get("text") and isinstance(e.get("index"), int):
            out.add(e["index"])
    return out

def mark_posted(acct: str, today: str, index: int, post_id: str, text: str = "", is_line: bool = False, is_shindan: bool = False, orig_text: str = "",
                media: dict | None = None):
    entry = {"date": today, "index": index, "post_id": post_id, "text": text}
    if media:
        import threads_media
        entry.update(threads_media.ledger_fields(media))   # 写真・スライドの記録（2026-12-29）
    # 2026-10-20: 台帳の text は最初の段落(clean_text)だけで全文が残らないため、ヒーロー照合用に
    # 「キューから選んだ原文全体」のキー(hk)を併記する（_hero_key。ヒーローの投稿済み判定・優先順位で使う）。
    if orig_text:
        try:
            from generate_remix import _hero_key as _hk
            entry["hk"] = _hk(orig_text)
        except Exception:
            pass
        # 2026-10-24 fix1: 台帳 text は clean_text（URL・CTAラベル行除去＋「ですか。→？」補正後）で、
        # キュー原文の照合キー _normalize_post_key(原文) と一致しない。診断アンカー等が already_posted_ever に
        # 掛からず、10/14・10/15・10/20・10/23 に同じ診断投稿の同日再選択（047538d6以前は19時台の二重投稿、
        # 以後は投稿直前チェックでの見送りループ）を起こした。選択側と「同じ関数・同じ入力（キュー原文）」で
        # 計算した照合キー pk を併記する（10/20 ヒーロー照合キーの教訓: 書く側と比べる側のキーを必ず揃える）。
        try:
            pk = _normalize_post_key(orig_text)
            if pk:
                entry["pk"] = pk
        except Exception:
            pass
    if is_line:
        # 2026-09-12修正: text は extract_url_and_cta 後の本文（URL除去済み）を保存するため、
        # _is_line_listin(text) では二度とLINEリストイン投稿だと判定できない
        # （2026-08-18のURL全面コメント化以降、7日重複ガードが常に空集合を返し無効化していた
        # 実障害。例: truthの同一テンプレが09-05/09-08/09-10と7日以内に3回連続投稿）。
        # 判定結果をログ自体に残し、_recent_listin_firstlines 側で再利用する。
        entry["is_line"] = True
    if _is_hpb_cta(orig_text):
        entry["is_hpb"] = True   # 2026-12-06: HPB予約案内の1日1本判定に使う（台帳本文はURL除去後）
    if is_shindan:
        # 2026-09-22修正: is_lineと同型の障害。判定結果をログに残し、
        # _last_post_had_visible_url 側でclean_textの再判定を不要にする。
        entry["is_shindan"] = True
    with open(ACCOUNTS[acct]["posted"], "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def get_posted_texts(acct: str) -> set:
    """全期間の投稿済みテキスト一覧（重複防止用）"""
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return set()
    texts = set()
    for l in pfile.read_text().splitlines():
        if l.strip():
            try:
                entry = json.loads(l)
                if entry.get("text"):
                    texts.add(entry["text"])
                # 2026-10-24 fix1: キュー原文由来の照合キー（pk 無しの旧エントリーは text のみ＝従来どおり）
                if entry.get("pk"):
                    texts.add(entry["pk"])
                # 「当院」で出した過去分も、言い換え後のキューと同じ原稿として数える（truth）
                texts.update(to_owner_voice(entry[k], acct) for k in ("text", "pk") if entry.get(k))
            except json.JSONDecodeError:
                pass  # 書き込み競合で生じた不完全行はスキップ
    return texts

# ── LINEリストイン投稿：定期織り込み（1日1回・重複ガード免除）─────
# 「織り交ぜる」意図どおり毎日確実に出すため、通常の7日重複ガードを免除し
# 1日1回に制限する（同URL系を重複扱いしてブロックされ続ける問題への対処）。
# truth/nagaoka: lin.ee/qbRbPAm (頭痛改善情報配信LINE)
# masa: lin.ee/8PsIHHC (SNS集客相談LINE)
_LINE_LISTIN_URLS = ["lin.ee/qbRbPAm", "lin.ee/8PsIHHC"]
_LINE_STATE_FILE = BASE / "line_listin_state.json"
# 1日あたりのLINEリストイン投稿回数の上限。
# 2026-09-26修正: generate_remix.pyは2026-08-16是正でtruth/nagaokaとも
# キューに3本（anchor 3件）を積む設計になっているが、ここの上限が2のまま
# 据え置かれていたため実投稿が常に2/日に頭打ちし、truthのLINEリストイン頻度が
# 目標5〜7%を割り込み4%/日に固定化していた（30日実測25/1483・検証で発覚）。
# キュー本数(3)に上限を合わせて是正する。
# masaは月間URL上限2本の別ルールがあるため1のまま（実質は月2本程度）。
# 2026-12-01: 2026-11-25/26の本人指示「案内は各1日1本」（goals.json・playbook・アカウント別ルール）に合わせ truth/nagaoka を2→1。
# 上限が2のままで頭痛LINE講座が毎日2本出ていた（11/27〜11/30の実測）。整体LINE(F34x8yz)はこの上限の対象外（下の別判定）。
_LINE_DAILY = {"truth": 1, "nagaoka": 1, "masa": 1}


def _is_line_listin(text: str) -> bool:
    return any(url in (text or "") for url in _LINE_LISTIN_URLS)


# 整体公式LINE(無料相談)の案内（truth専用・1日1本）
_SEITAI_LINE_URL_KEY = "lin.ee/F34x8yz"


def _is_seitai_line(text: str) -> bool:
    return _SEITAI_LINE_URL_KEY in (text or "")


def _seitai_line_anchor_ok(acct: str, today: str, text: str) -> bool:
    """整体公式LINEアンカーの重複ガード緩和判定（2026-12-01追加）。
    原稿が6本だけなのに通常投稿扱い（全期間dedup）だったため、一度出た原稿は二度と選ばれず、
    11/28・11/29は案内が0本になった（6本を出し切ると恒久的に0本。店舗アクセス・診断と同じ障害パターン）。
    1日1本まで・直近3日の同一1文目は回避、の条件で再利用を許可する。
    台帳のtextはURL抽出後の本文なので、1文目を原稿プールと照合して判定する。"""
    if not _is_seitai_line(text):
        return False
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return True
    first = _firstline_key(text)
    pool = {first}
    try:
        from generate_remix import SEITAI_LINE_TEMPLATES
        pool |= {_firstline_key(t) for t in SEITAI_LINE_TEMPLATES}
    except Exception:
        pass
    cutoff = (date.today() - timedelta(days=3)).strftime("%Y-%m-%d")
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        d = (e.get("date") or "")[:10]
        key = _firstline_key(e.get("text") or "")
        if d == today and key in pool:
            return False  # 本日すでに整体LINEの案内を投稿済み（1日1本まで）
        if d >= cutoff and key == first:
            return False  # 3日以内に同一原稿を使用済み
    return True


def _recent_listin_firstlines(acct: str, days: int = 7) -> set:
    """直近 days 日に投稿済みのLINEリストイン投稿の1文目集合。
    リストインは重複ガード(skip_dup=True)を免除しているため、同一テンプレが
    7日以内に再投稿されるのを防ぐ目的で個別ログから直接1文目を収集する。"""
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return set()
    cutoff = (date.today() - timedelta(days=days)).strftime("%Y-%m-%d")
    fls = set()
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if (e.get("date") or "")[:10] < cutoff:
            continue
        t = e.get("text", "")
        # 2026-09-12修正: posted ログの text は URL 抽出後の本文（2026-08-18〜）のため
        # _is_line_listin(t) 単独では判定できない。mark_posted が付与する is_line フラグを
        # 優先し、フラグの無い旧エントリ（Aug 18以前・URLが本文に残っていた期間）は
        # 従来どおり _is_line_listin(t) にフォールバックする。
        if e.get("is_line") or _is_line_listin(t):
            fls.add(t.split("\n")[0].strip())
    return fls


_SHINDAN_URL = "https://truthbodysalon-lab.github.io/zutsu-shindan/"


def _is_shindan(text: str) -> bool:
    """頭痛タイプ診断アンカー投稿の判定（2026-07-05導入）"""
    return _SHINDAN_URL in (text or "")


def _shindan_anchor_ok(acct: str, today: str, text: str) -> bool:
    """頭痛タイプ診断アンカー投稿の7日重複ガード緩和判定（2026-07-11追加）。
    各アカウントのテンプレは4種のみで毎日2本必要なため、7日ガードだと
    2日目以降は全滅して一度も投稿されない実障害があった
    （_access_anchor_ok と同じ問題パターン）。当日未使用の1文目なら通す。"""
    if not _is_shindan(text):
        return False
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return True
    first = (text or "").split("\n")[0].strip()
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if (e.get("date") or "")[:10] != today:
            continue
        t = e.get("text", "")
        # 2026-10-06修正: 台帳textはURL抽出後の本文（2026-08-18〜）のため _is_shindan(t) は常にFalseで、
        # 当日同一テンプレの判定が一度も効かず同日二重投稿が常態化していた（10/06 06:09と13:05ほか
        # 8/27〜10月に多数）。_hpb_anchor_ok と同様、種別を問わず1文目一致で判定する。
        if t.split("\n")[0].strip() == first:
            return False  # 本日すでに同一テンプレ使用済み
    return True


def _guide_done_today(acct: str, today: str, text: str, all_posts: list) -> bool:
    """truth/nagaoka: ホットペッパー予約案内・頭痛タイプ診断は各1日1本（2026-11-25/26 本人指示「案内は各1日1本」）。
    2026-12-06追加: 当日重複の判定が「同じ1文目」だけで、別の原稿なら2本目が出ていた
    （12/02〜12/04 truth 診断2本、12/05 nagaoka HPB2本・診断2本）。種類ごとに数える。
    台帳の本文はURL除去後なので、is_hpb/is_shindan の印か、キュー内の同じ種類の原稿の1文目で照合する。"""
    if acct not in ("truth", "nagaoka"):
        return False
    kinds = [(flag, fn) for flag, fn in (("is_hpb", _is_hpb_cta), ("is_shindan", _is_shindan)) if fn(text)]
    pfile = ACCOUNTS[acct]["posted"]
    if not kinds or not pfile.exists():
        return False
    pools = {flag: {_firstline_key(t) for t in all_posts if fn(t)} for flag, fn in kinds}
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if (e.get("date") or "")[:10] != today:
            continue
        key = _firstline_key(e.get("text") or "")
        if any(e.get(flag) or key in pools[flag] for flag, _ in kinds):
            return True
    return False


def _is_store_access(text: str) -> bool:
    """店舗アクセスアンカー投稿の判定（全テンプレ共通の確定フレーズで判定）"""
    t = text or ""
    return "長岡駅" in t and "車で5分" in t


def _access_anchor_ok(acct: str, today: str, text: str) -> bool:
    """店舗アクセス投稿の7日重複ガード緩和判定（2026-07-03追加）。
    テンプレ約9種が7日ガードで全滅し nagaoka は06-26以降0本になっていたため、
    『1日1本まで・3日以内の同一1文目は回避』に緩和して毎日のアンカー投稿を確保する。"""
    if not _is_store_access(text):
        return False
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return True
    cutoff = (date.today() - timedelta(days=3)).strftime("%Y-%m-%d")
    first = (text or "").split("\n")[0].strip()
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        d = (e.get("date") or "")[:10]
        t = e.get("text", "")
        if not _is_store_access(t):
            continue
        if d == today:
            return False  # 本日すでにアクセス投稿済み（1日1本まで）
        if d >= cutoff and t.split("\n")[0].strip() == first:
            return False  # 3日以内に同一テンプレを使用済み
    return True


def _is_hpb_cta(text: str) -> bool:
    """ホットペッパー予約導線CTA投稿の判定（肩こり/頭痛CTA共通）"""
    return "beauty.hotpepper.jp" in (text or "")


def _hpb_anchor_ok(acct: str, today: str, text: str) -> bool:
    """ホットペッパー予約導線CTAの7日重複ガード緩和判定（2026-07-15追加）。
    CTA_KATAKORI_TEMPLATES/CTA_ZUTSUU_TEMPLATESは各12種のみで固定フレーズの
    1文目が実質12パターンしかなく、7日ガード＋truth/nagaoka共有の
    shared_posted_guardにより全滅し、実測で1度も実投稿されていなかった
    （_access_anchor_ok/_shindan_anchor_ok と同じ障害パターン）。
    実投稿ログ(clean_text=URL抽出後の本文)は1文目が候補と一致するため、
    本日まだ同一1文目を使っていなければ通す。"""
    if not _is_hpb_cta(text):
        return False
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return True
    first = (text or "").split("\n")[0].strip()
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if (e.get("date") or "")[:10] != today:
            continue
        if (e.get("text") or "").split("\n")[0].strip() == first:
            return False  # 本日すでに同一テンプレ使用済み
    return True


def _is_cta_profile(text: str) -> bool:
    """masa: プロフィール経由の無料診断アンカー投稿の判定（cta_profileテンプレ、2026-07-16導入）。
    「プロフィールのリンク」はtruth/nagaokaのHPB予約CTAにも使われる文言のため、
    診断関連の言い回し（診断/3問）と組み合わせて誤検知を避ける。"""
    t = text or ""
    return "プロフィールのリンク" in t and ("診断" in t or "3問" in t)


def _cta_profile_anchor_ok(acct: str, today: str, text: str) -> bool:
    """プロフィール経由診断アンカーの7日重複ガード緩和判定（2026-08-17追加）。
    テンプレは12種のみで毎日2本必要なため、7日ガード（さらに全期間dedupで
    already_posted_ever該当）だと全テンプレが枯渇し、2026-08-03以降0本化していた
    実障害を修正（_hpb_anchor_ok/_shindan_anchor_ok と同じ障害パターン）。
    当日まだ同一1文目を使っていなければ通す。"""
    if not _is_cta_profile(text):
        return False
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return True
    first = (text or "").split("\n")[0].strip()
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if (e.get("date") or "")[:10] != today:
            continue
        if (e.get("text") or "").split("\n")[0].strip() == first:
            return False  # 本日すでに同一テンプレ使用済み
    return True


try:
    # masa: AI活用実例/AI活用でこうなる/AIの基礎知識/AI時短LINE誘導の固定テンプレ一覧
    # （generate_remix.py 2026-08-23導入）。exact-match判定のため直接import。
    # generate_remix.py はモジュールトップレベルにファイルI/O等の副作用が無いことを確認済み。
    from generate_remix import (
        AI_JITSUREI_TEMPLATES as _AI_JITSUREI_TEMPLATES,
        AI_DEKIRU_TEMPLATES as _AI_DEKIRU_TEMPLATES,
        AI_KISO_TEMPLATES as _AI_KISO_TEMPLATES,
        AI_TIME_CTA_TEMPLATES as _AI_TIME_CTA_TEMPLATES,
        PRESENT_CTA_TEMPLATES as _PRESENT_CTA_TEMPLATES,
    )
    # 2026-10-17: プレゼント誘導(PRESENT_CTA)も固定テンプレのアンカー扱い（全期間dedupでプールが枯渇しない）
    from present_calendar import all_present_cta_texts as _cal_texts
    _PRESENT_CTA_SET = set(_PRESENT_CTA_TEMPLATES) | _cal_texts()   # 2026-10-17 プレゼント順番表の各期の誘導
    _AI_CONTENT_TEMPLATES = set(
        _AI_JITSUREI_TEMPLATES + _AI_DEKIRU_TEMPLATES + _AI_KISO_TEMPLATES + _AI_TIME_CTA_TEMPLATES
    ) | _PRESENT_CTA_SET
except Exception:
    _AI_CONTENT_TEMPLATES = set()
    _PRESENT_CTA_SET = set()

# プレゼント誘導の受け取り先（公式LINE）。本文にはURLを置かず、投稿後にコメント欄へ足す（2026-10-17 本人指示）。
PRESENT_CTA_COMMENT = "▶ 受け取りはこちら（公式LINE）\nhttps://lin.ee/8PsIHHC"
PRESENT_BRIDGE = "受け取りはこちら 👇"


def _is_present_cta(text: str) -> bool:
    return (text or "") in _PRESENT_CTA_SET


def _is_ai_content(text: str) -> bool:
    """masa: AI活用実例/AI活用でこうなる/AIの基礎知識/AI時短LINE誘導のアンカー判定
    （2026-09-13追加）。各プールは15/10/10/8種のみの固定完全一致文で、
    _hpb_anchor_ok/_cta_profile_anchor_ok と全く同じ障害パターン：
    全期間dedup(posted_texts)に阻まれ2026-08-23導入からプールが枯渇し、
    2026-09-12に実質0本化していた（日次検証2026-09-13で発覚）。"""
    return (text or "") in _AI_CONTENT_TEMPLATES


def _ai_content_anchor_ok(acct: str, today: str, text: str) -> bool:
    """AI活用系アンカーの7日重複ガード緩和判定（2026-09-13追加）。
    当日まだ同一1文目を使っていなければ通す（_hpb_anchor_ok と同じロジック）。"""
    if not _is_ai_content(text):
        return False
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return True
    first = (text or "").split("\n")[0].strip()
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if (e.get("date") or "")[:10] != today:
            continue
        if (e.get("text") or "").split("\n")[0].strip() == first:
            return False  # 本日すでに同一テンプレ使用済み
    return True


# ── URL連続回避（2026-07-21・Brain記事「AIでThreadsを事故ゼロ運用する方法」実測）─
# URL入り投稿の同日連発はリーチを下げる。導線投稿(goals.json保護)は削らないが、
# 直前候補がLINEリストイン/頭痛タイプ診断（=元テキストにURLを含むテンプレ種別）
# だったなら、次はそれ以外の候補を優先選択する。無ければそのまま投稿する
# （導線アンカーを削除しない・新規URL枠も追加しない）。
# 【2026-08-18以降】全テンプレでURLは extract_url_and_cta により本文からコメントへ
# 移動する統一仕様のため、最終投稿本文にURLがそのまま残ることは無い（この関数は
# 「元テキストがLINEリストイン/頭痛診断テンプレか」の判定に使っているのみで、
# 実際に本文にURLが可視で残るという意味ではない。旧仕様の名残でこの名称のままだが
# 意味を変えないよう関数名・呼び出し側は維持する）。

def _text_has_visible_url(text: str) -> bool:
    """元テキスト（抽出前）がLINEリストイン/頭痛タイプ診断テンプレかどうか。
    HPB CTA・店舗アクセス等も含め、最終投稿本文のURLは extract_url_and_cta で
    必ずコメント欄へ移動する（2026-08-18社長指示・本文URL全廃）ため、
    実際に本文にURLが可視で残るテンプレは現在存在しない。この関数はURL連続回避の
    候補分類にのみ使用する（関数名は後方互換のため維持）。"""
    return _is_line_listin(text or "") or _is_shindan(text or "")


def _last_post_had_visible_url(acct: str, today: str) -> bool:
    """本日この投稿者の直近投稿がメイン本文にURLを含んでいたか。無ければFalse。
    単体テスト可能な純粋関数（auto_post.py自体は実行しなくても検証できる）。
    2026-09-22修正: 以前はposted.jsonlに保存済みのtext（extract_url_and_cta後の
    clean_text=URL除去済み）に対して_text_has_visible_url（内部で_is_line_listin/
    _is_shindanを呼ぶ）を再判定していたため、2026-08-18のURL全文コメント化以降
    常にFalseを返し続け、URL連続回避機能(pick_avoiding_consecutive_url)が
    1ヶ月以上無音で死んでいた（mark_posted側で判定済みのis_line/is_shindan
    フラグをそのままログへ保存し、それを読むよう変更。テキストの再判定はしない。
    旧ログにフラグが無い行はFalse扱いになるだけで、判定側の安全性は変えない）。"""
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return False
    last_entry = None
    for line in pfile.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            e = json.loads(line)
        except Exception:
            continue
        if (e.get("date") or "")[:10] != today:
            continue
        last_entry = e
    if last_entry is None:
        return False
    return bool(last_entry.get("is_line") or last_entry.get("is_shindan"))


def pick_avoiding_consecutive_url(candidates, last_had_url: bool):
    """候補リスト（選択優先順）から、直前投稿がURL入りだった場合はURL無しの
    候補を優先して返す純粋関数。見つからなければ先頭候補をそのまま返す
    （導線投稿を削らない・取りこぼさない）。candidates: list[(text, index)]。
    候補が空なら None を返す。"""
    if not candidates:
        return None
    if not last_had_url:
        return candidates[0]
    for text, idx in candidates:
        if not _text_has_visible_url(text):
            return (text, idx)
    return candidates[0]


_LINE_MENTION_RE = re.compile(r"LINE|ライン", re.IGNORECASE)

def _masa_line_subject(text: str) -> bool:
    """LINE言及率キャップの対象か（コンテンツ投稿の付随的なLINE言及。導線投稿は対象外）。
    _masa_line_overrate と hero_check.py の共通実装。"""
    if not _LINE_MENTION_RE.search(text or ""):
        return False
    return not (_is_line_listin(text) or _is_shindan(text) or "『AI』" in text or _is_present_cta(text)
                or _is_clear_present_cta(text))


def _is_clear_present_cta(text: str) -> bool:
    """本文で『公式LINEで『キーワード』と送ると』とプレゼントの受け取り方を言い切った原稿か（2026-12-05）。
    固定テンプレ(_is_present_cta)に無い書き下ろし（ヒーロー等）も、はっきりした導線(1日3本まで)として数える
    （2026-11-26 masa指示）。キーワードは順番表 present_calendar.json のものだけ。"""
    body = (text or "").split("[COMMENT]")[0]
    if "公式LINE" not in body:
        return False
    try:
        from present_calendar import load_calendar
        kws = [str(p.get("keyword") or "") for p in load_calendar().get("presents", [])]
    except Exception:
        return False
    return any(k and re.search("[『「]" + re.escape(k) + "[』」]と(送|入力)", body) for k in kws)

def _masa_line_daily_max() -> int:
    """masaのLINE言及の1日上限＝1日の本数の10%（verify rule:line_rate と同じ式）。"""
    try:
        from daily_budget import DAILY_POSTS as _dp
    except Exception:
        _dp = 30
    return max(1, int(_dp) // 10)


_MASA_CTA_DAILY_MAX = 3   # 2026-11-26 masa指示: はっきりした導線（公式LINE・プレゼント）の1日の上限（旧=1日の本数の10%＝1本）


def _masa_line_overrate(text: str) -> bool:
    """masaのLINE言及率キャップ（verify rule:line_rate=1日の本数の10%）。
    2026-08-27版: 導線投稿（リストイン/診断/時短CTA=『AI』誘導/プレゼント）は常時許可し、
    コンテンツ投稿の付随的なLINE言及だけを本日2本でブロックしていた（50本時代=3導線+2=最大5本=10%）。
    2026-11-13改定: 1日30本化(11/11〜12)で上限が3本になったのに導線を無制限に通していたため、
    キューが1日3〜5回作り直されるたびに各回の導線(『AI』『MEO』誘導・診断)が出て、
    11/8〜11/13に1日8〜10本(上限の約3倍)になり rule:line_rate:masa が毎日FAILしていた。
    → 導線も含めた本日のLINE言及が上限(_masa_line_daily_max)に達したら導線もブロックする。
      コンテンツ投稿の付随的なLINE言及は「上限−2本」(30本なら1本)で止め、導線の枠を残す。
      LINE言及の無い投稿は対象外＝本数は減らない（次の候補が選ばれる）。"""
    if not _LINE_MENTION_RE.search(text or "") or _is_line_listin(text):
        return False
    cap = _masa_line_daily_max()
    # 2026-11-26 masa指示「CTAを公式LINEにしてプレゼントも投稿して」「CTAを明確にする文章であれば問題ない」:
    # はっきりした導線（プロフィールの公式LINE・プレゼント・診断・『AI』）は1日 _MASA_CTA_DAILY_MAX 本まで。付随的なLINE言及は従来どおり。
    limit = max(cap, _MASA_CTA_DAILY_MAX) if not _masa_line_subject(text) else max(1, cap - 2)
    today = date.today().strftime("%Y-%m-%d")
    n = 0
    try:
        with open(ACCOUNTS["masa"]["posted"], encoding="utf-8") as f:
            for l in f:
                if not l.strip():
                    continue
                r = json.loads(l)
                if r.get("date") == today and _LINE_MENTION_RE.search(r.get("text", "")) \
                        and not _is_line_listin(r.get("text", "")):
                    n += 1
    except Exception:
        return False
    return n >= limit

def _posted_count_today(acct: str) -> int:
    """log_{acct}_posted.jsonl の本日の投稿件数（バッチ投稿の打ち切り判定用）"""
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return 0
    today = date.today().strftime("%Y-%m-%d")
    n = 0
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
            # 2026-11-11: 1日20本化によりuplink追加投稿(kind=uplink_repost)も合計20本に数える
            if e.get("date") == today:
                n += 1
        except Exception:
            pass
    return n


def _listin_last_used_order(acct: str) -> dict:
    """LINEリストイン候補のLRU判定用: 台帳(log_<acct>_posted.jsonl)から
    1文目 → 最終使用日(YYYY-MM-DD) の辞書を返す。未使用は辞書に無い（=空文字扱いで最優先）。
    2026-09-24: 呼び出し側(get_next_post)だけ残り定義が欠落 → NameErrorで全アカウント
    処理が停止しmasaが丸1日0本になった障害の復旧で定義を復元。"""
    order: dict = {}
    try:
        with open(ACCOUNTS[acct]["posted"], encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                text = r.get("text", "") or ""
                if not (r.get("is_line") or _is_line_listin(text)):
                    continue
                first = text.split("\n")[0].strip()
                d = r.get("date", "") or ""
                if first and d >= order.get(first, ""):
                    order[first] = d
    except Exception:
        return {}
    return order


def _line_count_today(acct: str, today: str) -> int:
    """本日すでに投稿したLINEリストインの回数。旧形式（値が日付文字列）も後方互換で解釈。"""
    try:
        v = json.loads(_LINE_STATE_FILE.read_text()).get(acct)
    except Exception:
        return 0
    if isinstance(v, dict):
        return v.get("count", 0) if v.get("date") == today else 0
    # 旧形式: {acct: "YYYY-MM-DD"} は「その日1回済み」を意味する
    return 1 if v == today else 0


def _monthly_line_url_count(acct: str) -> int:
    """当月に実投稿済みのLINE URL(lin.ee)付き投稿数。
    feedbackルール『masa: LINE URLありは月間2本以下』の実投稿側ガード用。
    2026-09-22修正: 2026-08-18のURL全面コメント化以降、log_*_posted.jsonlのtextは
    extract_url_and_cta後（URL除去済み）のため "lin.ee" in text では常に0件になる
    偽陰性バグだった（同型バグはverify_line_listin側で2026-09-12に同じ理由で修正済み）。
    mark_posted が付与する is_line フラグを優先し、フラグの無い旧エントリ（Aug 18以前）
    のみ従来の "lin.ee" 文字列一致にフォールバックする。"""
    pfile = ACCOUNTS[acct]["posted"]
    if not pfile.exists():
        return 0
    month = date.today().strftime("%Y-%m")
    n = 0
    for line in pfile.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if (e.get("date") or "")[:7] != month:
            continue
        if e.get("is_line") or "lin.ee" in (e.get("text") or ""):
            n += 1
    return n


def _line_done_today(acct: str, today: str) -> bool:
    # masaはfeedbackルール「LINE URL付きは月間2本以下」が最優先。
    # 「1日1回確実に織り込む」ロジックがmasaにも毎日適用され月30本ペースに
    # なっていた設計矛盾を修正（2026-07-03）。上限到達後はLINE投稿を完了扱いにする。
    if acct == "masa" and _monthly_line_url_count("masa") >= 2:
        return True
    return _line_count_today(acct, today) >= _LINE_DAILY.get(acct, 1)


def _mark_line_done(acct: str, today: str):
    try:
        d = json.loads(_LINE_STATE_FILE.read_text()) if _LINE_STATE_FILE.exists() else {}
    except Exception:
        d = {}
    cur = _line_count_today(acct, today)
    d[acct] = {"date": today, "count": cur + 1}
    try:
        _LINE_STATE_FILE.write_text(json.dumps(d, ensure_ascii=False))
    except Exception:
        pass


# ── ヒーロー投稿の優先投稿（2026-10-20 オーナー指示「ヒーロー投稿は全て投稿」）────────
# 経緯: 毎朝のヒーロー(hero_<acct>.json)は朝6:47の生成バッチの「後」に push → generate_remix を再実行して
# 追加バッチとして log_<acct>.jsonl に積まれる。get_next_post は全バッチを「先着順」で並べて先頭から
# 未投稿を選ぶため、ヒーローは最初のバッチ(約100本)の後ろ＝位置100超に回り、1日50本では届かず
# 直近7日の生成30本/アカに対し実投稿0本だった(10/14〜10/20)。
# 対策: 未投稿のヒーローを「今日の残り枠に均等に散らして」割り込ませる。誘導アンカー(LINE/アクセス/
# 診断/HPB/プロフィール/AI)は常にヒーローより先に選ぶ（アンカー固定ルールを壊さない）。
def _hero_priority_order(acct: str, today: str, all_posts: list, posted_texts: set) -> list:
    """get_next_post の走査順(インデックス列)を返す。ヒーローが「今出す番」なら、先頭のアンカー群の
    直後にヒーローを差し込む。失敗時・該当なしは自然順(range)を返す（フェイルオープン）。"""
    natural = list(range(len(all_posts)))
    try:
        from generate_remix import _load_hero_posts, _hero_key, _hero_para_key, _hero_ledger_key
        pending = _load_hero_posts(acct)                       # 未投稿のヒーロー（NG/重複フィルタ済み）
        if not pending:
            return natural
        # 台帳エントリーが「ヒーローの投稿」か: hk(原文全文キー)があれば全文で厳密照合、無い旧エントリーだけ
        # 最初の段落で照合（通常テンプレの1文目がヒーローと同じでもヒーロー扱いしない。2026-10-20）
        _all_h = _load_hero_posts(acct, include_posted=True)
        hero_hk = {_hero_key(h) for h in _all_h}
        hero_para = {_hero_para_key(h) for h in _all_h}
        # 今日の投稿数と「最後のヒーロー投稿からの本数」を台帳(時系列)から数える
        n, since, hero_today = 0, 0, False
        pfile = ACCOUNTS[acct]["posted"]
        if pfile.exists():
            for l in pfile.read_text(encoding="utf-8").splitlines():
                try:
                    e = json.loads(l)
                except Exception:
                    continue
                if e.get("date") != today:
                    continue   # 2026-11-11: uplink転載も合計20本に数える(_posted_count_todayと同じ)
                n += 1
                if (e.get("hk") in hero_hk) if e.get("hk") else (_hero_ledger_key(e.get("text", "")) in hero_para):
                    since, hero_today = 0, True
                else:
                    since += 1
        s_rem = max(0, _daily_target(acct) - n)
        h_rem = len(pending)
        # 残り枠(の8割)にヒーローを等間隔で配置。残り枠がヒーロー数の2倍以上あるうちは最低1本は通常投稿を挟む
        gap = max(0, (s_rem * 4 // 5) // h_rem - 1)
        if s_rem >= 2 * h_rem:
            gap = max(gap, 1)
        if not hero_today:
            gap = min(gap, 3)   # 1日の最初のヒーローは早めに（序盤3本以内）
        # ヒーローを all_posts 上のインデックスに対応づける。照合は「全文キー」のみ（最初の段落が同じだけの
        # 通常テンプレをヒーローと取り違えない。無ければ末尾に追加＝本物のヒーローを必ず出す）
        idx_by_key = {}
        for i, t in enumerate(all_posts):
            idx_by_key.setdefault(_hero_key(t), i)
        hero_idx = []
        for h in pending:
            j = idx_by_key.get(_hero_key(h))
            if j is None:
                all_posts.append(h)
                j = len(all_posts) - 1
                idx_by_key[_hero_key(h)] = j
            if j not in hero_idx:
                hero_idx.append(j)
        hs = set(hero_idx)
        # 最初の段落がヒーローと同じ通常テンプレ(全文は別物)は、先に投稿されるとヒーローが全期間dedup/7日ガードで
        # 永久に出なくなる（後から出た方が弾かれる）。ヒーローが未投稿の間は走査対象から外す（2026-10-20）。
        # ヒーローが投稿された後は、どのみち同じ理由でテンプレ側が弾かれる。
        hero_norms = {_normalize_post_key(all_posts[j])[:80] for j in hero_idx}
        shadow = {i for i, t in enumerate(all_posts)
                  if i not in hs and _normalize_post_key(t)[:80] in hero_norms and not _is_line_listin(t)
                  and not (_is_store_access(t) or _is_shindan(t) or _is_hpb_cta(t) or _is_cta_profile(t) or _is_ai_content(t)
                           or _is_seitai_line(t))}
        natural = [i for i in range(len(all_posts)) if i not in shadow]   # 未投稿ヒーローは(出番前でも)末尾までに必ず含める＝キュー枯渇時の取りこぼし防止
        if since < gap:
            return natural
        rest = [i for i in natural if i not in hs]
        # 先頭の「アンカー系 or 投稿済み」を飛ばした最初の通常投稿の手前にヒーローを差し込む
        p_ins = 0
        for pos, i in enumerate(rest):
            t = all_posts[i]
            norm = _normalize_post_key(t)
            is_anchor = (_is_line_listin(t) or _is_store_access(t) or _is_shindan(t) or _is_hpb_cta(t)
                         or _is_cta_profile(t) or _is_ai_content(t) or _is_seitai_line(t))
            if is_anchor or norm in posted_texts:
                p_ins = pos + 1
                continue
            break
        order = rest[:p_ins] + hero_idx + rest[p_ins:]
        return order
    except Exception as ex:
        log_error(f"ヒーロー優先順の計算失敗(自然順で続行): {type(ex).__name__}: {ex}")
        return list(range(len(all_posts)))


def _buffer_ctx(acct: str):
    """masa専用（2026-10-23）: Buffer枠±window内なら {"cfg","items","slot"} を返す。
    枠外・他アカウント・設定なし・Buffer直近テーマ取得ゼロ・例外は None（＝従来どおりの選択）。"""
    if acct != "masa" or _buffer_overlap is None:
        return None
    try:
        cfg = _buffer_overlap.load_config()
        if not cfg.get("enabled") or cfg.get("account", "masa") != acct:
            return None
        now = datetime.now(_buffer_overlap.JST)
        slot = _buffer_overlap.active_slot(now, cfg)
        if slot is None:
            return None
        items = _buffer_overlap.buffer_items(
            acct, now, cfg,
            token=os.environ.get(ACCOUNTS[acct]["token_key"], ""),
            uid=os.environ.get(ACCOUNTS[acct]["uid_key"], ""),
            posted_file=ACCOUNTS[acct]["posted"],
            guard_file=BASE / "shared_posted_guard.jsonl",
            keyfn=_firstline_key, log=log_error)
        if not items:
            return None
        return {"cfg": cfg, "items": items, "slot": slot}
    except Exception as e:
        log_error(f"[{acct}] Buffer回避の判定失敗（従来どおり選択）: {type(e).__name__}: {e}")
        return None


def get_next_post(acct: str, today: str, avoid_url: bool = False):
    log_file = ACCOUNTS[acct]["log"]
    if not log_file.exists():
        return None, -1
    entries = [json.loads(l) for l in log_file.read_text().splitlines() if l.strip()]
    today_entries = [e for e in entries if e.get("date") == today]
    if not today_entries:
        return None, -1

    # 全バッチから候補を収集（正規化キーで重複排除）
    seen_keys = set()
    all_posts = []
    for entry in today_entries:
        for post in entry.get("posts", []):
            post = to_owner_voice(post, acct)
            key = _normalize_post_key(post)[:80]
            if key not in seen_keys:
                seen_keys.add(key)
                all_posts.append(post)

    # 投稿済みテキスト（新フォーマット: text フィールドあり）
    posted_texts = get_posted_texts(acct)

    # 旧フォーマット対応: インデックス→テキスト変換（最終バッチ基準・正規化済み）
    # 2026-10-20: 対象は text フィールドの無い本物の旧エントリーだけ。text 付きエントリーの index は
    # 「全バッチ統合キュー(all_posts)」上の位置であり、最終バッチの位置とは別物。これを最終バッチへ
    # 当てはめると無関係な最終バッチ原稿（前半に差し込まれたヒーロー等）が「投稿済み」扱いで永久に
    # 飛ばされた（模擬で truth のヒーロー4本・nagaoka 1本が出ず）。text 付きは posted_texts で判定済み。
    last_batch = [to_owner_voice(p, acct) for p in today_entries[-1].get("posts", [])]
    old_posted_keys = set()
    for idx in _legacy_posted_indices(acct, today):
        if idx < len(last_batch):
            old_posted_keys.add(_normalize_post_key(last_batch[idx])[:80])

    line_done = _line_done_today(acct, today)

    # API実投稿の直近1文目（CIが先に投稿した分をローカルが再選択しないよう除外）
    api_recent = (_recent_api_firstlines(acct) | _RUN_BLOCKED_FIRSTLINES.get(acct, set()) | _selfwatch_excluded(acct)
                  | _BATCH_SKIP_FIRSTLINES.get(acct, set()))   # fix2: 同一バッチで不成立だった候補（2026-10-24）
    # 2026-10-24: 本日すでに投稿した1文目（台帳）。アンカー系は台帳textがURL除去・「。→？」補正後で
    # キュー原文と一致せず already_posted_ever が False になり、API12h窓が切れる(朝投稿→19時台)と
    # 同じ診断アンカーを選び続けて投稿直前の同日チェックで毎回見送り→連続3回失敗で諦める、を繰り返した
    # （10/23 truth 19:08〜22:57の約4時間0本・40/50本）。選択段階で同日同一1文目のアンカーを除外する。
    today_first_keys = _today_ledger_firstline_keys(acct, today)
    today_pkeys = _today_ledger_pkeys(acct, today)   # fix1: 本日投稿済み原稿の照合キー（pk付きエントリーのみ）

    # LINEリストインは1日1回、確実に織り込む（重複ガード免除）。
    # フィードバック: truth/nagaoka は5〜7%の頻度で投稿されるべき。
    # 序盤でも投稿される確率を高めて目標達成を目指す。
    if not line_done:
        posted_today = len(get_posted_indices(acct, today))
        # 確率的採用から確定採用へ変更（feedback.json: truth 5-7%, nagaoka <10%）
        # 序盤(0-2本)では確実に出す、3本以上で判定再開するが優先採用維持
        should_post_line = (posted_today <= 1) or (posted_today >= 1 and random.random() < 0.9)
        if should_post_line:
            # リストインは重複ガード免除のため、ここで7日以内の同一1文目を避ける。
            # さらにAPI直近実投稿(12h)とも突き合わせ、重複で弾かれる候補を最初から選ばない
            # （2026-08-21障害: プール枯渇→先頭固定→API重複→未投稿のまま枠消化、の再発防止）。
            recent_listin = _recent_listin_firstlines(acct)
            line_candidates = [(i, t) for i, t in enumerate(all_posts) if _is_line_listin(t)]
            eligible = [(i, t) for i, t in line_candidates
                        if dg_normalize(_fix_question_endings(t)).split("\n")[0].strip()[:40] not in api_recent]
            for i, text in eligible:
                if text.split("\n")[0].strip() not in recent_listin:
                    return text, i
            # 全候補が7日以内使用済み → 最も昔に使った候補(LRU)を採用（先頭固定にしない）
            if eligible:
                order = _listin_last_used_order(acct)
                eligible.sort(key=lambda it: order.get(it[1].split("\n")[0].strip(), ""))
                return eligible[0][1], eligible[0][0]
            # 適格候補ゼロ（全てAPI直近重複）→ 今回はLINEを見送り通常投稿へ（枠は温存）

    # avoid_url=True の場合、直前投稿URL連発回避のため候補を集めてから選ぶ
    # （既定のavoid_url=Falseでは従来どおり最初の適格候補を即返す＝挙動を変えない）
    eligible: list[tuple[str, int]] = []
    # Buffer枠±30分（masaのみ）は候補を集めてから重なりの少ないものを選ぶ。枠外は None＝従来どおり即返す
    _bw = _buffer_ctx(acct)
    _scan_order = _hero_priority_order(acct, today, all_posts, posted_texts)   # ヒーロー優先(2026-10-20)
    for i in _scan_order:
        text = all_posts[i]
        if _is_line_listin(text):
            continue  # LINEは上で処理（未実施なら採用済み／実施済みならスキップ）
        # mark_posted が保存するテキストと同じ正規化で比較する
        norm = _normalize_post_key(text)
        already_posted_ever = norm in posted_texts or norm[:80] in old_posted_keys
        # アンカー投稿（店舗アクセス・頭痛タイプ診断・ホットペッパー予約導線・
        # masaプロフィール診断導線）は固定テンプレのプールが小さく、variable無しの
        # 完全一致文が多い。全期間dedup（posted_texts）でしか判定しないと
        # 全テンプレ使用済み後は永久に選ばれなくなる実障害があった
        # （2026-06-21導入以降、truthは07-06・nagaokaは07-11を最後に
        # 0本化＝約1ヶ月間、駐車場/アクセス誘導が実質未投稿だった。2026-08-14検証で発覚・修正。
        # masaのcta_profileも同型障害で2026-08-03以降0本化していたのを2026-08-17検証で修正）。
        # 以下の anchor_ok 緩和ルート（既存・HPB/shindanで実績あり）に必ず到達させる。
        is_anchor_pool_type = (
            _is_store_access(text) or _is_shindan(text) or _is_hpb_cta(text)
            or _is_cta_profile(text) or _is_ai_content(text) or _is_seitai_line(text)
        )
        if _is_seitai_line(text) and not _seitai_line_anchor_ok(acct, today, text):
            continue   # 整体LINEは1日1本まで・直近3日の同一原稿は回避（初出の原稿にも適用）
        if _guide_done_today(acct, today, text, all_posts):
            continue   # HPB予約案内・診断は各1日1本（初出の原稿にも適用・2026-12-06）
        if already_posted_ever and not is_anchor_pool_type:
            continue
        if is_anchor_pool_type and _firstline_key(text) in today_first_keys:
            continue   # 本日すでに同一1文目を投稿済みのアンカーは再選択しない（上記2026-10-24）
        if is_anchor_pool_type and norm in today_pkeys:
            continue   # fix1: 本日すでに同じ原稿を投稿済み（pk一致）のアンカーは再選択しない
        if already_posted_ever or dg_is_duplicate(norm, acct):
            # 7日以内の重複（または全期間で使用済みの固定アンカーテンプレ）は
            # 投稿せずスキップ（ループで次の候補へ）。ただし店舗アクセスアンカー
            # （2026-07-03）・頭痛タイプ診断アンカー（2026-07-11）・
            # ホットペッパー予約導線CTA（2026-07-15）・masaプロフィール診断導線
            # （2026-08-17）は緩和ルールで採用可
            anchor_ok = _access_anchor_ok(acct, today, text) \
                or _shindan_anchor_ok(acct, today, text) \
                or _hpb_anchor_ok(acct, today, text) \
                or _cta_profile_anchor_ok(acct, today, text) \
                or _ai_content_anchor_ok(acct, today, text) \
                or _seitai_line_anchor_ok(acct, today, text)
            if not anchor_ok:
                continue
            # アンカー緩和が効いても、本日すでにshared guardに記録済み
            # （投稿成功済み or 直前の試行がAPI側で重複拒否されPENDING記録済み）なら
            # post_to_threads側の通常dup判定で必ず再度弾かれるため、再選択しない。
            # これを入れないと同一アンカー候補を延々選び続けて丸1日投稿が止まる
            # （2026-07-15 truth/nagaoka障害・2026-07-16修正）。
            if dg_marked_today(norm, acct):
                continue
        # API実投稿の直近に同じ1文目があれば飛ばす（系統間ラグ対策）
        if dg_normalize(_fix_question_endings(text)).split("\n")[0].strip()[:40] in api_recent:
            continue
        if not avoid_url and _bw is None:
            return text, i  # 従来どおり即返す（挙動不変）
        eligible.append((text, i))
        if len(eligible) >= (int(_bw["cfg"].get("max_scan", 60)) if _bw is not None else 20):
            break  # 取りすぎない（性能・挙動は従来と同等の範囲で十分）

    if _bw is not None and eligible:
        # 重なり点数: 2=テーマ重複 / 1=型一致 / 0=なし。最小点の候補群から（URL連続回避も保って）選ぶ。
        # 全候補が重なる時も先頭を出す（本数を削らない）。後回しにした候補は消費済みにしない＝枠外で出る
        _thr = float(_bw["cfg"].get("similarity_threshold", 0.3))
        _best = _buffer_overlap.best_group(eligible, _bw["items"], _thr)
        _pick = pick_avoiding_consecutive_url(_best, last_had_url=avoid_url) or eligible[0]
        _sc0, _why0 = _buffer_overlap.overlap_score(eligible[0][0], _bw["items"], _thr)
        _scp, _whyp = _buffer_overlap.overlap_score(_pick[0], _bw["items"], _thr)
        if _pick != eligible[0] or _scp > 0:
            try:
                log_info(acct, f"{ACCOUNTS[acct]['name']} [Buffer回避 {_bw['slot']}枠] "
                               f"先頭候補={_why0 or '重なりなし'} → 採用={_whyp or '重なりなし'}"
                               f"{'（全候補が重なるため従来どおり）' if _scp >= 2 else ''} / "
                               f"Buffer直近: {_buffer_overlap.describe(_bw['items'])[:160]}")
            except Exception:
                pass
        return _pick

    if avoid_url:
        picked = pick_avoiding_consecutive_url(eligible, last_had_url=True)
        if picked is not None:
            return picked

    # 通常投稿が尽きていて、LINEが未実施なら最後に出す（取りこぼし防止）
    if not line_done:
        recent_listin = _recent_listin_firstlines(acct)
        line_candidates = [(i, t) for i, t in enumerate(all_posts) if _is_line_listin(t)]
        for i, text in line_candidates:
            if text.split("\n")[0].strip() not in recent_listin:
                return text, i
        if line_candidates:
            return line_candidates[0][1], line_candidates[0][0]
    return None, -1

def ensure_generated(acct: str, today: str):
    log_file = ACCOUNTS[acct]["log"]
    if log_file.exists():
        entries = [json.loads(l) for l in log_file.read_text().splitlines() if l.strip()]
        # posts が空配列のエントリーは「生成済み」とみなさない
        if any(e.get("date") == today and e.get("posts") for e in entries):
            return
    log_info(acct, "投稿データなし → 自動生成中...")
    result = subprocess.run(
        [sys.executable, str(BASE / "generate_remix.py"), acct],
        capture_output=True, text=True
    )
    if result.returncode == 0:
        log_info(acct, result.stdout.splitlines()[0] if result.stdout else "生成完了")
    else:
        log_error(f"{ACCOUNTS[acct]['name']} 生成失敗: {result.stderr[:200]}")


# ── API呼び出し（リトライ付き） ────────────────────────────

def api_request(url: str, data: bytes = None, retry: int = 0) -> dict:
    try:
        req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        err_data = json.loads(body) if body.startswith("{") else {}
        code = err_data.get("error", {}).get("code", 0)
        # レート制限 → 60秒待機リトライ
        if code in (4, 17, 32) and retry < MAX_RETRY:
            log_error(f"レート制限(code={code}) → 60秒後リトライ ({retry+1}/{MAX_RETRY})")
            time.sleep(60)
            return api_request(url, data, retry + 1)
        # 2026-11-23: 本文はここで読み切るので、呼び出し側が読めるよう例外に持たせる。
        # 以前は呼び出し側が e.read() をもう一度呼んで空になり、code=0・本文なしの「投稿失敗」に化けて
        # 原因（nagaokaのセキュリティ確認=code190）が30時間以上だれにも見えなかった
        e.threads_body = body
        raise e
    except urllib.error.URLError as e:
        # ネットワーク系 → 10秒待機リトライ
        if retry < MAX_RETRY:
            log_error(f"ネットワークエラー → 10秒後リトライ ({retry+1}/{MAX_RETRY}): {e}")
            time.sleep(10)
            return api_request(url, data, retry + 1)
        raise e


_URL_RE = re.compile(r'https?://\S+')

# 恒久ルール（検証サブエージェントD運用ルール）: 問いかけ文は「〜ですか？」のように
# 疑問符で終える。生成テンプレート側の表記揺れ（「ですか。」等の句点終わり）を
# 投稿直前に一括で統一する。「ですか/でしょうか/ますか」限定でマッチさせ、
# 「そうか。」等の非疑問文への誤爆を避ける（2026-09-10検証で表記揺れを検出し追加）。
# 2027-01-01 点検: 「ませんか。」が漏れていた（2026-07/08に3回「問いかけには？を」の指摘）
_Q_END_RE = re.compile(r'(ですか|でしょうか|ますか|ませんか)。')


def _fix_question_endings(text: str) -> str:
    """疑問文の句点終わりを疑問符に統一する。"""
    return _Q_END_RE.sub(r'\1？', text or "")


def extract_url_and_cta(text: str):
    """
    本文からURLとその直前のCTAラベル行を切り出す。
    戻り値: (URL除去済み本文, CTAブロック文字列 or None)
    例: CTAブロック = "▶ 予約はこちら\nhttps://beauty.hotpepper.jp/..."
    """
    match = _URL_RE.search(text)
    if not match:
        return text, None

    lines = text.split('\n')
    url_idx = next(i for i, l in enumerate(lines) if _URL_RE.search(l))

    # URLの直前に空でない行があればCTAラベルとして含める
    cta_start = url_idx
    if url_idx > 0 and lines[url_idx - 1].strip():
        cta_start = url_idx - 1

    # 2026-09-24: cta_startがテキスト先頭行(0)まで遡ると本文が全消滅するバグへの対処。
    # 「診断できます。\nLINEの無料・集客の健康診断はこちら👉 https://...」のように、
    # URL直前の行がCTAラベルではなく本文そのもの（文末が「。」等で終わる通常の文）で、
    # かつそれが全文の1行目である場合、そこまで吸収するとclean_textが空になり
    # post_to_threadsでAPI拒否→再選択の無限ループを招く実障害があった
    # （2026-09-21 masa 44/50、2026-09-23 masa 18/50で確認）。
    # この場合は前の行を本文側に残し、CTAブロックはURL自身の行（同一行内の
    # 誘導文言＋URL）のみとする。
    if cta_start == 0 and url_idx > 0:
        cta_start = url_idx

    # 本文末尾の空行を除去
    body_end = cta_start
    while body_end > 0 and not lines[body_end - 1].strip():
        body_end -= 1

    body = '\n'.join(lines[:body_end])
    cta_block = '\n'.join(lines[cta_start:url_idx + 1])
    return body, cta_block


def post_reply_to_threads(acct: str, reply_to_id: str, text: str) -> str:
    """指定投稿へのコメント（返信）を投稿してpost IDを返す"""
    text = to_owner_voice(text, acct)
    token = os.environ[ACCOUNTS[acct]["token_key"]]
    user_id = os.environ[ACCOUNTS[acct]["uid_key"]]

    data = urllib.parse.urlencode({
        "media_type": "TEXT",
        "text": text,
        "reply_to_id": reply_to_id,
        "access_token": token,
    }).encode()
    container_id = api_request(f"{BASE_URL}/{user_id}/threads", data)["id"]
    time.sleep(2)
    data2 = urllib.parse.urlencode({"creation_id": container_id, "access_token": token}).encode()
    return api_request(f"{BASE_URL}/{user_id}/threads_publish", data2)["id"]


def _recently_posted_on_threads(acct: str, text: str, hours: int = 12) -> bool:
    """Threads APIの実投稿を正とする最終重複チェック（投稿系統をまたぐ二重投稿を防ぐ）。
    直近 hours 時間内に同じ1文目の投稿があれば True。API失敗時は False（通常フローに委ねる）。"""
    try:
        target_fl = dg_normalize(_fix_question_endings(text)).split("\n")[0].strip()[:40]
        if not target_fl:
            return False
        # 2026-10-24 fix3: 選択側(_recent_api_firstlines)と同じ窓・同じページ送り
        cutoff = _api_dedup_cutoff(hours=hours)
        for _pts, ptext in _api_posts_since(acct, cutoff):
            if not ptext:
                continue
            if dg_normalize(_fix_question_endings(ptext)).split("\n")[0].strip()[:40] == target_fl:
                return True
        return False
    except Exception:
        return False


def _parse_ts(ts: str):
    try:
        return datetime.strptime(ts.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z")
    except Exception:
        return None


# 2026-09-29: 同一プロセス内で[API直近重複]に弾かれた候補の1文目。選択側の api_recent 取得が
# CIで空振り(API失敗は空集合で握りつぶす)すると、LINE等 skip_dup 投稿は消費済みにならないため
# 同じ候補を選び続け「連続3回失敗→諦める」を毎ラン繰り返し、truthが4時間以上0本になった。
_RUN_BLOCKED_FIRSTLINES: dict = {}


# 2026-10-24 fix2: 1回の _run_account_batch（特に「遅れ検知→まとめて回復」）の中で、投稿が増えなかった
# 試行で選ばれた候補の1文目。同じバッチ内で同じ候補が連続で選ばれたら2回目以降は飛ばして次の候補へ進む
# （10/23: まとめて回復が同じ診断アンカーを選んでは見送り、連続3回失敗で毎サイクル打ち切られた）。
# バッチ開始ごとにクリアするので、次サイクルでは再び候補になる（恒久的には落とさない）。
_BATCH_SKIP_FIRSTLINES: dict = {}
_LAST_PICK_KEY: dict = {}


def _batch_note_attempt(acct: str, picked_key, grew: bool) -> bool:
    """バッチ内の1試行の結果を記録する純粋に近い関数。投稿が増えず候補が選ばれていたら、その1文目を
    バッチ内スキップに登録して True を返す（次の試行で同じ候補を選ばない＝次候補へ進む）。"""
    if grew or not picked_key:
        return False
    s = _BATCH_SKIP_FIRSTLINES.setdefault(acct, set())
    if picked_key in s:
        return False
    s.add(picked_key)
    return True


def _firstline_key(text: str) -> str:
    return dg_normalize(_fix_question_endings(text or "")).split("\n")[0].strip()[:40]


# ── 自己検知（2026-10-24）─────────────────────────────────────────────
# 10/23 truth が 19:08〜22:57 に投稿ゼロ（同じ候補を選んでは見送るのを約90回）だったのに、
# 常駐runは正常稼働のため外の見張りは「kick見送り」しか出せず、通知まで3時間以上かかった。
# 投稿側自身が「不足なのに増えないサイクルの連続」と「同じ1文目の繰り返し見送り」を検知する。
#  (1) 不足(need>0)なのに1本も増えなかったサイクルが3回連続（約30分）→ Discord通知（同アカウント2時間に1回まで）
#  (2) 同じ1文目が1時間以内に3回以上見送られたら、その日は選択から外す（アンカーでも外す。翌日に回るだけ）
# 状態は git 追跡外の小さなファイル（サイクルごとにプロセスが変わるため）。全て失敗しても投稿は止めない。
SELFWATCH_STATE = BASE / "selfwatch_state.json"
SELFWATCH_STREAK_N = 3            # 連続サイクル数（約10分×3＝約30分）
SELFWATCH_ALERT_COOLDOWN_S = 2 * 3600
SELFWATCH_REPEAT_N = 3            # 同じ1文目の見送り回数
SELFWATCH_REPEAT_WINDOW_S = 3600  # 上記の窓（1時間）
SELFWATCH_KEEP_S = 3 * 3600       # 見送り記録の保持


def _sw_load() -> dict:
    try:
        return json.loads(SELFWATCH_STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _sw_save(st: dict):
    try:
        tmp = SELFWATCH_STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, SELFWATCH_STATE)
    except Exception:
        pass


# ── アカウント停止（セキュリティ確認・トークン無効）の検知 ─────────────────
# 2026-11-23 masa指示「原因突き止めて同じミス起きないようにして」: nagaokaが11/21夕方からThreadsの
# セキュリティ確認（checkpoint）で投稿できず、10分ごとに失敗を繰り返したまま約30時間だれにも知らされなかった。
# 止まったアカウントは1時間投稿を止め（試し直しは1時間後）、本人へ🙋を1日1回だけ送る。投稿に成功したら解除。
_BLOCK_FILE = BASE / "account_block_state.json"
BLOCK_RETRY_MIN = 60


def _block_state() -> dict:
    try:
        return json.loads(_BLOCK_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _block_save(st: dict) -> None:
    try:
        _BLOCK_FILE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def _account_blocked(acct: str) -> bool:
    e = _block_state().get(acct) or {}
    return time.time() < float(e.get("until") or 0)


def _mark_account_blocked(acct: str, msg: str) -> None:
    st = _block_state()
    e = st.get(acct) or {}
    today = datetime.now().strftime("%Y-%m-%d")
    e["until"] = time.time() + BLOCK_RETRY_MIN * 60
    e["msg"] = str(msg)[:300]
    e.setdefault("since", datetime.now().isoformat(timespec="seconds"))
    if e.get("notified") != today:
        name = ACCOUNTS.get(acct, {}).get("name", acct)
        if "checkpoint" in str(msg).lower():
            how = ("Threadsのセキュリティ確認（チェックポイント）で止まっています。"
                   "このアカウントで https://www.threads.com にログインし、表示される案内を最後まで進めてください。")
        else:
            how = ("アクセストークンが使えなくなっています。Threadsにログインできるか確かめたうえで、"
                   "トークンを作り直してください（python3 auth.py）。")
        text = (f"🙋手動操作のお願い: Threads {name} の自動投稿が止まっています（{e['since']}〜）。{how}"
                f"終われば1時間以内に自動で再開します。理由: {str(msg)[:160]}")
        if _notify_discord(text):
            e["notified"] = today
    st[acct] = e
    _block_save(st)


def _clear_account_block(acct: str) -> None:
    st = _block_state()
    if acct in st:
        st.pop(acct, None)
        _block_save(st)


def _notify_discord(text: str) -> bool:
    """Discord通知（LINE送信なし）。CIは env DISCORD_WEBHOOK_URL、Macは notify.sh。失敗してもFalseで返す。"""
    try:
        from stall_check import discord_send
        if discord_send(text):
            return True
    except Exception:
        pass
    try:
        ns = Path.home() / ".claude" / "scripts" / "notify.sh"
        if ns.exists():
            subprocess.run([str(ns), text], capture_output=True, timeout=60)
            return True
    except Exception:
        pass
    return False


def _note_skip(acct: str, text: str, reason: str):
    """見送り（重複スキップ・検品NG・同日同文・本文空・例外）を記録。同じ1文目が窓内に
    SELFWATCH_REPEAT_N 回以上なら、その日の選択から除外する。"""
    try:
        key = _firstline_key(text)
        if not key:
            return
        now = time.time()
        st = _sw_load()
        a = st.setdefault(acct, {})
        ev = [e for e in a.get("skips", []) if now - e[0] < SELFWATCH_KEEP_S]
        ev.append([now, key, reason])
        a["skips"] = ev
        n = sum(1 for e in ev if e[1] == key and now - e[0] < SELFWATCH_REPEAT_WINDOW_S)
        if n >= SELFWATCH_REPEAT_N:
            today = date.today().strftime("%Y-%m-%d")
            ex = a.get("excluded", {})
            ex = {d: v for d, v in ex.items() if d == today}
            if key not in ex.setdefault(today, []):
                ex[today].append(key)
                log_info(acct, f"{ACCOUNTS[acct]['name']} [自己検知] 同じ1文目が1時間に{n}回見送られたため本日の選択から除外: {key[:30]}")
            a["excluded"] = ex
        st[acct] = a
        _sw_save(st)
    except Exception:
        pass


def _selfwatch_excluded(acct: str) -> set:
    """本日の選択から除外する1文目キー（_firstline_key）。get_next_post が api_recent に合流する。"""
    try:
        today = date.today().strftime("%Y-%m-%d")
        return set(_sw_load().get(acct, {}).get("excluded", {}).get(today, []))
    except Exception:
        return set()


def _selfwatch_cycle(acct: str, need: int, before: int, after: int):
    """1サイクル(=_run_account_batch 1回)の結果を記録。不足があるのに増えなかった連続が閾値に達したら通知。"""
    try:
        st = _sw_load()
        a = st.setdefault(acct, {})
        if need > 0 and after <= before:
            a["streak"] = int(a.get("streak", 0)) + 1
        else:
            a["streak"] = 0
        now = time.time()
        if a["streak"] >= SELFWATCH_STREAK_N and now - float(a.get("last_alert", 0)) >= SELFWATCH_ALERT_COOLDOWN_S:
            ev = [e for e in a.get("skips", []) if now - e[0] < 5400]
            reasons: dict = {}
            keys: dict = {}
            for e in ev:
                reasons[e[2]] = reasons.get(e[2], 0) + 1
                keys[e[1]] = keys.get(e[1], 0) + 1
            top_r = " / ".join(f"{r}×{c}" for r, c in sorted(reasons.items(), key=lambda x: -x[1])[:3]) or "見送り記録なし（候補枯渇・選択ゼロの可能性）"
            top_k = max(keys.items(), key=lambda x: x[1]) if keys else None
            msg = (f"🚨Threads {acct}: 不足{need}本なのに{a['streak']}サイクル連続（約{a['streak'] * 10}分）で1本も増えていません。"
                   f"直近の見送り理由: {top_r}。"
                   + (f"同じ候補（{top_k[1]}回）の1文目: 「{top_k[0]}」" if top_k else ""))
            if _notify_discord(msg):
                a["last_alert"] = now
            log_info(acct, f"{ACCOUNTS[acct]['name']} [自己検知] {msg[:160]}")
        st[acct] = a
        _sw_save(st)
    except Exception:
        pass


def _today_ledger_firstline_keys(acct: str, today: str) -> set:
    """本日の投稿台帳に載っている1文目キー（_firstline_key）の集合。読めなければ空集合。"""
    out = set()
    try:
        pf = ACCOUNTS[acct]["posted"]
        if not pf.exists():
            return out
        for l in pf.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(l)
            except Exception:
                continue
            if (e.get("date") or "")[:10] != today or e.get("kind") == "uplink_repost":
                continue
            k = _firstline_key(to_owner_voice(e.get("text", ""), acct))
            if k:
                out.add(k)
    except Exception:
        pass
    return out


def _today_ledger_pkeys(acct: str, today: str) -> set:
    """本日の台帳エントリーの照合キー pk（キュー原文の _normalize_post_key）の集合（2026-10-24 fix1）。
    アンカー系は全期間dedupを緩和ルート(anchor_ok)で通すが、anchor_ok の同日判定は1文目の生文字列比較で
    「ですか。」(原文)と「ですか？」(台帳)を取り違える。pk で同日同一原稿を確実に除外する。"""
    out = set()
    try:
        pf = ACCOUNTS[acct]["posted"]
        if not pf.exists():
            return out
        for l in pf.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(l)
            except Exception:
                continue
            if (e.get("date") or "")[:10] == today and e.get("pk"):
                out.add(to_owner_voice(e["pk"], acct))
    except Exception:
        pass
    return out


# ── API重複窓（2026-10-24 fix3）─────────────────────────────────────
# 旧: 直近12時間固定。朝7:08の診断アンカーは19:08に窓から外れ、台帳照合の不一致と重なって
# 同日再選択（047538d6以前は二重投稿・以後は見送りループ）になった。窓を「本日0:00 JST以降」と
# 「直近12時間」の長い方にする。API取得は limit=100（実測で約2日分）に加え、窓の始点より古い投稿に
# 届くまで paging.next を最大 API_DEDUP_MAX_PAGES ページ辿る（GETのみ）。
_JST = timezone(timedelta(hours=9))
API_DEDUP_MIN_HOURS = 12
API_DEDUP_MAX_PAGES = 4


def _api_dedup_cutoff(now_utc=None, hours: int = API_DEDUP_MIN_HOURS):
    """API重複窓の始点(UTC aware)。min(本日0:00 JST, now-hours)。純粋関数（テスト用に now_utc を渡せる）。"""
    now_utc = now_utc or datetime.now(timezone.utc)
    midnight_jst = now_utc.astimezone(_JST).replace(hour=0, minute=0, second=0, microsecond=0)
    return min(midnight_jst.astimezone(timezone.utc), now_utc - timedelta(hours=hours))


def _api_posts_since(acct: str, cutoff, fetch=None, max_pages: int = API_DEDUP_MAX_PAGES) -> list:
    """cutoff 以降の Threads 実投稿 [(timestamp, text)] を返す（読み取り専用GET・ページ送りあり）。
    取得失敗は例外を上げる（呼び出し側で従来どおり握る）。fetch はテスト用の差し替え（url->dict）。"""
    if fetch is None:
        def fetch(u):
            with urllib.request.urlopen(u, timeout=15) as r:
                return json.loads(r.read())
    token = os.environ[ACCOUNTS[acct]["token_key"]]
    uid = os.environ[ACCOUNTS[acct]["uid_key"]]
    url = f"{BASE_URL}/{uid}/threads?fields=id,text,timestamp&limit=100&access_token={token}"
    out = []
    for page in range(max(1, max_pages)):
        try:
            data = fetch(url)
        except Exception:
            if page == 0:
                raise          # 1ページ目の失敗は従来どおり呼び出し側へ（空集合扱い）
            break              # 2ページ目以降の失敗は取得済み分で判定（窓を狭めるだけで止めない）
        reached_old = False
        for p in data.get("data", []):
            pts = _parse_ts(p.get("timestamp", ""))
            if pts is not None and pts < cutoff:
                reached_old = True
                continue
            out.append((pts, p.get("text", "") or ""))
        nxt = (data.get("paging") or {}).get("next")
        if reached_old or not nxt:
            break
        url = nxt
    return out


def _recent_api_firstlines(acct: str, hours: int = 12) -> set:
    """直近 hours 時間に Threads へ実投稿された1文目の集合（選択段階での除外用）。
    get_next_post がこれを使い、CIが先に投稿した記事をローカルが再選択して
    投稿が止まる事故を防ぐ。API失敗時は空集合（通常フローに委ねる）。"""
    try:
        # 2026-10-24 fix3: 窓 = max(本日0:00 JST以降, 直近 hours 時間)・ページ送りあり
        cutoff = _api_dedup_cutoff(hours=hours)
        out = set()
        for _pts, ptext in _api_posts_since(acct, cutoff):
            if not ptext:
                continue
            fl = dg_normalize(_fix_question_endings(ptext)).split("\n")[0].strip()[:40]
            if fl:
                out.add(fl)
        return out
    except Exception as e:
        log_error(f"[{acct}] _recent_api_firstlines 取得失敗（選択側の重複回避が無効）: {type(e).__name__}: {e}")
        return set()


def post_to_threads(acct: str, text: str, skip_dup: bool = False, media: dict | None = None) -> str:
    """Threads に投稿して post ID を返す。
    重複チェックをここで行う — run_account の実装に関わらず必ず通る。
    重複の場合は DuplicatePost 例外を投げる（呼び出し側でログしてスキップ）。
    skip_dup=True（LINEリストイン等の意図的な定期投稿）は重複ガードを免除する。
    media（threads_media.plan の結果）があれば写真・スライド付きで出す。画像の準備に失敗したら文字だけで出す。
    """
    text = to_owner_voice(text, acct)   # どの経路から来ても truth は「当院」で出さない
    norm = dg_normalize(text)
    if not skip_dup:
        if dg_is_duplicate(norm, acct):
            raise _DuplicatePost(f"{text[:50]}")
    # API実投稿を正とする最終重複チェック（系統をまたぐ二重投稿を防ぐ。LINEも対象）
    if _recently_posted_on_threads(acct, text):
        # 消費済みとして記録してから弾く。これをしないと get_next_post が同じ投稿を
        # 選び続けて最大12時間パイプラインが詰まり、1日50本を割る原因になる。
        if not skip_dup:
            dg_mark_pending(norm, acct)
        raise _DuplicatePost(f"[API直近重複] {text[:50]}")
    if not skip_dup:
        dg_mark_pending(norm, acct)   # API呼び出し前に記録（タイムアウト対策）

    token = os.environ[ACCOUNTS[acct]["token_key"]]
    user_id = os.environ[ACCOUNTS[acct]["uid_key"]]
    container_id = None
    if media:
        import threads_media
        container_id = threads_media.prepare(
            acct, user_id, token, text, media,
            lambda u, d: api_request(u, urllib.parse.urlencode(d).encode() if d else None),
            lambda m: log_info(acct, m), is_fatal=_is_auth_error)
        if not container_id and media["kind"] == "reel":   # 画像が無いと意味が通らない文なので出さない（次の回はいつもの投稿）
            raise _DuplicatePost(f"[解説画像を付けられない] {text[:40]}")
    if not container_id:
        data = urllib.parse.urlencode({"media_type": "TEXT", "text": text, "access_token": token}).encode()
        container_id = api_request(f"{BASE_URL}/{user_id}/threads", data)["id"]
        time.sleep(2)
    data2 = urllib.parse.urlencode({"creation_id": container_id, "access_token": token}).encode()
    post_id = api_request(f"{BASE_URL}/{user_id}/threads_publish", data2)["id"]
    if not skip_dup:
        dg_mark_posted(norm, acct, post_id)   # 成功後に確定記録
    return post_id


def _is_auth_error(e: Exception) -> bool:
    """トークン切れ・本人確認待ち（code=190）は画像のせいではないので、従来の処理へそのまま渡す"""
    body = getattr(e, "threads_body", "") or ""
    return isinstance(e, urllib.error.HTTPError) and '"code":190' in body.replace(" ", "")


class _DuplicatePost(Exception):
    """post_to_threads が重複を検知したときに投げる内部例外"""
    pass


# ── アカウント実行 ────────────────────────────────────

def run_account(acct: str):
    from account_ownership import is_local
    if not is_local(acct):
        return
    today = date.today().strftime("%Y-%m-%d")
    name = ACCOUNTS[acct]["name"]

    ensure_generated(acct, today)

    avoid_url = _last_post_had_visible_url(acct, today)
    text, index = get_next_post(acct, today, avoid_url=avoid_url)
    if text is None and _posted_count_today(acct) < _daily_target(acct):
        # 適格な投稿が尽きたが目標50本に未達 → 追加バッチを生成して補充する
        # （キューはあっても重複除外で選べる投稿が枯渇するケースがある）
        log_info(acct, f"{name} 適格投稿が枯渇（{_posted_count_today(acct)}本/{_daily_target(acct)}）→ 追加生成")
        subprocess.run([sys.executable, str(BASE / "generate_remix.py"), acct],
                       capture_output=True, text=True, timeout=300)
        text, index = get_next_post(acct, today, avoid_url=avoid_url)

    # ── 検品ゲート（2026-07-21）: 投稿直前に最終チェック。NGは既存のpending消費済み
    # マーク機構で弾いて次候補へ（無限ループ禁止のため最大5回まで・全停止しない）。
    _MAX_INSPECT_ATTEMPTS = 5
    _inspect_attempts = 0
    while text is not None:
        _ok, _reasons = inspect_before_post(text, acct)
        if _ok and acct == "masa" and _masa_line_overrate(text):
            _ok, _reasons = False, [f"LINE言及の上限(はっきりした導線{max(_masa_line_daily_max(), _MASA_CTA_DAILY_MAX)}本/日・付随的な言及{_masa_line_daily_max()}本/日)"]
        if _ok:
            break
        log_info(acct, f"{name} [検品NG] {'; '.join(_reasons)[:100]} → {text[:30].replace(chr(10), ' ')}...")
        _note_skip(acct, text, "検品NG")
        try:
            dg_mark_pending(dg_normalize(text), acct)  # 消費済みにして次回同一候補を再選択しない
        except Exception:
            pass
        _inspect_attempts += 1
        if _inspect_attempts >= _MAX_INSPECT_ATTEMPTS:
            log_info(acct, f"{name} 検品NGが{_inspect_attempts}回連続 → 本サイクルは見送り")
            text = None
            break
        text, index = get_next_post(acct, today, avoid_url=avoid_url)

    is_line = _is_line_listin(text or "")  # 元テキスト(URL付き)でLINEリストイン判定
    is_shindan = _is_shindan(text or "")   # 頭痛タイプ診断アンカー判定（2026-07-11）
    # ホットペッパー予約CTA・店舗アクセスアンカーも get_next_post 側で7日重複ガードを
    # 緩和して選ばれている（_hpb_anchor_ok/_access_anchor_ok）。post_to_threads側の
    # 通常dup判定（緩和なし）に skip_dup=False のまま渡すと、選ばれた直後に必ず
    # [重複スキップ]で弾かれ実質0投稿になる実障害があったため、同様にskip_dup対象に含める
    # （2026-07-18検証で発覚: 07-10以降HPB CTA本文が一度も実投稿されていなかった。
    # 2026-08-17検証で発覚: masaのcta_profile（プロフィール診断導線）も同型障害で
    # 08-03以降0本化していたため同様にskip_dup対象へ追加）。
    is_hpb = _is_hpb_cta(text or "")
    is_access = _is_store_access(text or "")
    is_ctaprofile = _is_cta_profile(text or "")
    is_aicontent = _is_ai_content(text or "")  # AI活用系アンカー判定（2026-09-13追加・同型障害修正）
    is_seitailine = _is_seitai_line(text or "")  # 整体LINEアンカー（2026-12-01追加。選択側で緩和するため投稿側も免除）
    if text is None:
        log_info(acct, f"{name} 今日の投稿完了")
        return
    _LAST_PICK_KEY[acct] = _firstline_key(text)   # fix2: バッチ側の「同じ候補の連続選択」判定用

    comment_parts: list[str] = []

    # 【2026-08-18 社長指示で方針変更】「URLは最初の投稿に載せるな。URLはコメント欄に掲載しろ」
    # （2026-08-06・08-18の2回にわたり同じ指摘。旧仕様=LINEリストイン/頭痛診断のみ本文末尾に
    #  URLを残す設計だったが、本文にURLがあると到達が落ち（実測8〜13閲覧）、結果として
    #  登録数も伸びないため全面的にコメント欄方式へ統一する。**この分岐を元に戻さないこと**）
    # 「👇」等でURLを指し示す文言は extract_url_and_cta 側で本文から除去されるため、
    # 本文が「👇」で終わって宙に浮かないよう、末尾の指示記号を落としてから使う。
    clean_text, cta_block = extract_url_and_cta(text)
    is_present = _is_present_cta(text)
    if is_present and cta_block is None:
        cta_block = PRESENT_CTA_COMMENT   # プレゼント誘導: 公式LINEのURLはコメント欄に置く（本文は無URL）
    clean_text = re.sub(r"[\s👇⬇️↓]+$", "", clean_text).strip()
    clean_text = _fix_question_endings(clean_text)

    # テキストをコメント部分に分割する
    # 優先順位: [COMMENT] タグ → 【続き】マーカー → \n\n 段落区切り
    if "[COMMENT]" in clean_text:
        # [COMMENT] で複数コメントに分割
        # 前後の改行・空白の有無に関わらず確実に分割する（末尾に改行のない
        # [COMMENT] が本文に混入して literal 表示される実障害を防ぐ・2026-07-21）
        segments = [s.strip() for s in re.split(r"\[COMMENT\]", clean_text) if s.strip()]
        clean_text = segments[0] if segments else ""
        comment_parts = segments[1:]
    elif "\n\n【続き】\n" in clean_text:
        parts = clean_text.split("\n\n【続き】\n", 1)
        clean_text = parts[0].strip()
        if parts[1].strip():
            comment_parts = [parts[1].strip()]
    elif "\n\n" in clean_text:
        # マーカーなし長文 → 最初の段落のみ本文、残りをコメントへ
        first_para, rest = clean_text.split("\n\n", 1)
        rest = rest.strip()
        if rest:
            clean_text = first_para.rstrip()
            comment_parts = [rest]

    # 最終防衛: どの分岐を通っても [COMMENT]/【続き】マーカーが本文・コメントに
    # 残らないよう除去する（literal 表示の再発防止・2026-07-21）
    def _strip_markers(s: str) -> str:
        return re.sub(r"\s*(?:\[COMMENT\]|【続き】)\s*", "\n", s or "").strip()
    clean_text   = _strip_markers(clean_text)
    comment_parts = [p for p in (_strip_markers(p) for p in comment_parts) if p]

    if not clean_text.strip():
        # 2026-09-22: extract_url_and_cta が本文とURLの間に改行が無いテンプレ
        # （例:「診断できます。\nLINEの...👉 https://...」）を全文CTA扱いし、
        # clean_textが空になるケースがある。空本文をそのままpost_to_threadsへ
        # 渡すとThreads API側で拒否され（HTTPError・body空→code=0）、この失敗パスは
        # dg_mark_pendingを呼ばないため同一候補が延々再選択され続け、バースト予算
        # （max_attempts = n+6）を消費して目標本数に届かない実障害があった
        # （2026-09-21 masa 44/50本・run=35563956767で確認、[115本目]表記で毎回本文空）。
        # 検品NGと同様に消費済みにして見送る（投稿数を増やす変更ではない）。
        log_info(acct, f"{name} [本文空につき見送り] {text[:40].replace(chr(10), ' ')}...")
        _note_skip(acct, text, "本文空")
        try:
            dg_mark_pending(dg_normalize(text), acct)
        except Exception:
            pass
        return

    log_info(acct, f"{name} [{index+1}本目]: {clean_text[:40].replace(chr(10), ' ')}...")

    # 2026-10-14: 診断アンカーは skip_dup=True で投稿されるため、選定後〜投稿直前に台帳が更新された場合
    # （常駐run重複・再選択）に同日同文が2本出ていた（10/12 truth index6が2回）。投稿直前に台帳を再読して弾く。
    if is_shindan:
        _first = clean_text.split("\n")[0].strip()
        _pf = ACCOUNTS[acct]["posted"]
        if _pf.exists():
            for _l in _pf.read_text(encoding="utf-8").splitlines():
                try:
                    _e = json.loads(_l)
                except Exception:
                    continue
                if (_e.get("date") or "")[:10] == today and (_e.get("text", "").split("\n")[0].strip() == _first):
                    log_info(acct, f"{name} [同日同文の診断アンカー済みにつき見送り] {_first[:30]}")
                    _RUN_BLOCKED_FIRSTLINES.setdefault(acct, set()).add(_firstline_key(clean_text))   # 同一run内の再選択防止
                    _note_skip(acct, clean_text, "同日同文")
                    return

    # URLがある場合のみ補足説明コメントをAIで事前生成（投稿前に準備）
    bridge = PRESENT_BRIDGE if is_present else (generate_bridge_comment(clean_text, acct) if cta_block else None)

    def _post_comments(post_id: str, suffix: str = ""):
        """コメント部分→CTAを順番に投稿するヘルパー"""
        last_id = post_id
        for part in comment_parts:
            try:
                time.sleep(3)
                last_id = post_reply_to_threads(acct, last_id, part)
                log_info(acct, f"{name} ✓ コメント投稿完了{suffix}")
            except Exception as ce:
                log_error(f"{name} コメント投稿失敗{suffix}: {ce}")
        if cta_block:
            try:
                b = bridge or ACCOUNTS[acct].get("bridge_text", "詳しくはこちら 👇")
                time.sleep(3)
                r1 = post_reply_to_threads(acct, last_id, b)
                time.sleep(2)
                post_reply_to_threads(acct, r1, cta_block)
                log_info(acct, f"{name} ✓ コメントにURL投稿完了{suffix}")
            except Exception as ce:
                log_error(f"{name} URL投稿失敗{suffix}: {ce}")

    # 反応が良かったリールの解説画像（この投稿と入れ替え。キューの投稿は次の回に残る）か、院の写真（2026-12-29 masa指示）。
    # 案内の投稿（LINE・診断・予約・アクセス等）には付けない・入れ替えない
    media = None
    if not (is_line or is_shindan or is_hpb or is_access or is_ctaprofile or is_aicontent or is_seitailine or is_present or cta_block):
        import threads_media
        _now, _log = datetime.now(_JST), lambda m: log_info(acct, f"{name} {m}")
        media = threads_media.reel(acct, _now, _log)
        if media:
            text = clean_text = media["text"]
            index, comment_parts = -1, []
            log_info(acct, f"{name} リールの解説画像に入れ替え: {media['deck']}")
        else:
            media = threads_media.plan(acct, clean_text, _now, _log)
    is_reel = bool(media and media["kind"] == "reel")
    media_kw = {"media": media} if media else {}

    try:
        # post_to_threads 内部で重複チェック・pending・posted を一括処理
        post_id = post_to_threads(acct, clean_text, skip_dup=(is_line or is_shindan or is_hpb or is_access or is_ctaprofile or is_aicontent or is_seitailine or is_reel), **media_kw)
        mark_posted(acct, today, index, post_id, clean_text, is_line=is_line, is_shindan=is_shindan, orig_text=text, **media_kw)
        if is_line:
            _mark_line_done(acct, today)
        log_info(acct, f"{name} ✓ 完了 (ID: {post_id})")
        _clear_account_block(acct)
        _post_comments(post_id)

    except _DuplicatePost as dp:
        log_info(acct, f"{name} [重複スキップ] {str(dp)[:60]}")
        _RUN_BLOCKED_FIRSTLINES.setdefault(acct, set()).add(_firstline_key(clean_text))
        _note_skip(acct, clean_text, "重複スキップ")
        if is_line:
            # 2026-08-21改訂: 枠(_mark_line_done)は燃やさない。選択側がAPI直近重複を
            # 事前回避するため同一候補の無限再選択は起きない（全滅時はLINE見送りで前進）。
            # 旧実装は「消化済みマークだけ付いて未投稿」でnagaokaのLINEが3日停止した。
            pass
        else:
            # 設計原則: 弾いた投稿は必ず消費済みにする。本文分割後(clean_text)が重複でも
            # 元のキュー全文は未マークのため、ここで全文normを消費済みにしないと
            # 同じ投稿を無限再選択して停止する（2026-07-16 truthが5本で停止した実障害）。
            try:
                dg_mark_pending(dg_normalize(text), acct)
            except Exception:
                pass

    except urllib.error.HTTPError as e:
        body = getattr(e, "threads_body", None)
        if body is None:
            body = e.read().decode()
        err_data = json.loads(body) if body.startswith("{") else {}
        code = err_data.get("error", {}).get("code", 0)
        _emsg = str(err_data.get("error", {}).get("message", ""))

        # 2026-11-23: アカウントがThreadsのセキュリティ確認（checkpoint）で止まっている → リフレッシュしても直らない。
        # 何度も投稿し直さずに1時間止め、本人に🙋で知らせる（ログインして確認を終えるのは本人だけ）
        if code == 190 and "checkpoint" in _emsg.lower():
            _note_skip(acct, clean_text, "例外")
            log_error(f"{name} 投稿失敗: Threadsのセキュリティ確認待ち（code=190）: {_emsg[:160]}")
            _mark_account_blocked(acct, _emsg)
            return

        # トークン期限切れ → 自動リフレッシュして再投稿
        if code == 190:
            log_info(acct, f"{name} トークン期限切れ → 自動リフレッシュ...")
            if refresh_token(acct):
                try:
                    post_id = post_to_threads(acct, clean_text, skip_dup=(is_line or is_shindan or is_hpb or is_access or is_ctaprofile or is_aicontent or is_seitailine or is_reel), **media_kw)
                    mark_posted(acct, today, index, post_id, clean_text, is_line=is_line, is_shindan=is_shindan, orig_text=text, **media_kw)
                    if is_line:
                        _mark_line_done(acct, today)
                    log_info(acct, f"{name} ✓ 完了（リフレッシュ後） (ID: {post_id})")
                    _post_comments(post_id, "（リフレッシュ後）")
                except _DuplicatePost as dp:
                    log_info(acct, f"{name} [重複スキップ] {str(dp)[:60]}")
                    _RUN_BLOCKED_FIRSTLINES.setdefault(acct, set()).add(_firstline_key(clean_text))
                    _note_skip(acct, clean_text, "重複スキップ")
                except Exception as e2:
                    _note_skip(acct, clean_text, "例外")
                    log_error(f"{name} リフレッシュ後も失敗 → 手動で auth.py を実行してください: {e2}")
                    _mark_account_blocked(acct, f"リフレッシュ後も失敗: {e2}")
            else:
                log_error(f"{name} トークン再取得が必要です（手動: python3 auth.py）: {_emsg[:160]}")
                _mark_account_blocked(acct, _emsg or "トークンのリフレッシュに失敗")
        else:
            _note_skip(acct, clean_text, "例外")
            log_error(f"{name} 投稿失敗 (code={code}): {body[:200]}")

    except Exception as e:
        _note_skip(acct, clean_text, "例外")
        log_error(f"{name} 予期しないエラー: {e}")


# ── メイン ────────────────────────────────────────────

def _ensure_caffeinate():
    """投稿時間帯にAC電源なら、スリープ防止(caffeinate)が動いているか確認し、無ければ起動する。
    Mac再起動・日中の復帰でも自動でスリープ防止を効かせる（sudo不要・AC時のみ）。"""
    try:
        now = datetime.now()
        if not (POST_HOUR_START <= now.hour < POST_HOUR_END):
            return
        batt = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
        if "AC Power" not in batt:        # バッテリー時は何もしない（浪費防止）
            return
        running = subprocess.run(["pgrep", "-f", "caffeinate -s"], capture_output=True, text=True).stdout.strip()
        if running:                        # 既に効いている
            return
        end = now.replace(hour=POST_HOUR_END, minute=0, second=0, microsecond=0)
        sec = max(60, int((end - now).total_seconds()))
        subprocess.Popen(["caffeinate", "-s", "-t", str(sec)])
        log_info("system", f"AC電源を検知 → スリープ防止を自動起動（{sec}秒）")
    except Exception:
        pass


def main():
    now = datetime.now()
    if not (POST_HOUR_START <= now.hour < POST_HOUR_END):
        print(f"[{now.strftime('%H:%M')}] 投稿時間外 → スキップ")
        return

    _ensure_caffeinate()   # AC電源を検知してスリープ防止を自動起動

    # 並行実行防止（launchd が重なった場合にスキップ）
    lock_fd = open(LOCK_FILE, "w")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"[{now.strftime('%H:%M')}] 別プロセスが実行中 → スキップ")
        lock_fd.close()
        return

    try:
        _run_main()
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        lock_fd.close()


# 1回の実行で各アカウント最大何本投稿するか（単一系統で頻度を上げる）
# 1日の投稿目標と上限（過剰投稿=スパムを防ぎつつ、均等ペースで担保。2026-11-11 50→20本→11-12 30本→2026-11-14 10本。内訳は daily_budget.py）
from daily_budget import DAILY_POSTS as DAILY_TARGET, DAILY_CAP   # 各アカウント1日の目標/上限(全種類の合計・2026-11-11に50/55→20/20)
from daily_budget import daily_posts as _daily_target, daily_cap as _daily_cap   # 2026-11-25: アカウント別（truth=20本・他10本）。実処理はこちらを使う
MAX_PER_RUN = int(os.environ.get("MAX_PER_RUN", "4"))      # 通常の1サイクル上限
MAX_BURST = int(os.environ.get("MAX_BURST", "20"))         # 大きく遅れた時の一気回復上限（スリープ復帰時）
# 先読み時間。GitHub Actionsのcronは実測で4時間以上間引かれる日があり（2026-09-04は投稿時間帯内の
# 発火が10:03/14:49/18:58の3回のみ→truth40本/masa43本で50本割れ）、「今あるべき累計」まで埋める
# だけでは次の発火まで進めない。次回発火が LOOKAHEAD_HOURS 後だと仮定してその時点の累計まで先に出す。
# cronが密な日は曲線が3時間前倒しになるだけ（18時に満了）で、昼に使い切って沈黙する事故は起きない。
# 2026-10-06: 常駐ループ化（10分毎に確実に発火）で先読みは不要になった。先読み3hのままだと
# 6時に9時分まで出して19時台に50本満了→夜が3時間以上無投稿になっていた（truth/masa 10/6）。
LOOKAHEAD_HOURS = int(os.environ.get("LOOKAHEAD_HOURS", "0"))
POSTS_PER_RUN = int(os.environ.get("POSTS_PER_RUN", "3"))  # 後方互換


# 累計目標が100%に到達する時刻。POST_HOUR_END(23時)より前倒しにする理由:
# GitHub Actionsのcronは10-20分間隔設定でも実際は40分〜4時間に間引かれるため、
# 22時100%だと21時台以降にcronが発火しない日は取りこぼす
# （2026-07-21 全アカウント47/50本: 21:45の実行後、時間帯内にcron未発火）。
# 21時100%なら、21〜23時のどこか1回の発火で残りを埋め切れる。
PACE_FULL_HOUR = int(os.environ.get("PACE_FULL_HOUR", "22"))   # 2026-10-06: 21→22（22時台まで均等に出す）
# 2026-11-28: 1日30本のアカウントは21時台に満了。常駐ループ10分毎＋25分空けで実際は30分に1本のため、
# 22時満了だと30本目が23時を過ぎて毎日29本になる（11/27 truth 29/30。模擬でも200回すべて29本）。
PACE_FULL_HOUR_30 = int(os.environ.get("PACE_FULL_HOUR_30", "21"))


def _target_cumulative_by_now(hour: int, acct: str | None = None) -> int:
    """投稿時間帯(6時〜PACE_FULL_HOUR時)で そのアカウントの1日目標 を均等配分した、現時点であるべき累計本数。
    PACE_FULL_HOUR 時に100%へ到達し、以降は満額（=1日目標）を要求する。acct省略時は既定本数(DAILY_TARGET)。"""
    start = POST_HOUR_START
    if hour < start:
        return 0
    target = _daily_target(acct)
    full = min(PACE_FULL_HOUR, PACE_FULL_HOUR_30) if target >= 30 else PACE_FULL_HOUR
    frac = min(1.0, (hour - start + 1) / max(1, full - start + 1))
    return int(target * frac)


# 2026-11-14 masa指示「各アカウント合計1日10本にして」: 1日10本だと全アカウントが毎時の同じ10分に
# 投稿するため、アカウントごとにペースの時計を分単位でずらす（常駐ループは10分毎なので実際の投稿は
# truth=毎時40〜50分・nagaoka=50〜60分・masa=15〜25分の間。masaはBufferが10本出ていれば自動分は出ない＝Bufferが欠けた時の穴埋めだけ）。避けている枠: masaのBuffer(Grok側)=毎時10分
# (buffer_slots_masa.json)・頭痛zutsuの枠(起動遅れ込みで7:34/9:04/10:34/12:19/13:49/15:34/17:34/19:04/20:34/22:04頃)。
PACE_OFFSET_MIN = {"truth": 40, "nagaoka": 50, "masa": 15}
# 同じアカウントの投稿間隔の下限（分）。1回の起動では最大1本だけ出す。0で無効（従来どおりまとめて回復）。
MIN_GAP_MIN = int(os.environ.get("MIN_GAP_MIN", "45"))
# 2026-11-26 truth 1日30本（masa指示）: 6〜23時に30本を出すには約34分に1本が必要。45分空け（常駐ループ10分毎で実質50分）だと
# 1日20本前後で頭打ちになるため、truth だけ25分（実質30分に1本）にする。MIN_GAP_MIN=0（無効）の時は従来どおり無効。
MIN_GAP_BY_ACCT = {"truth": int(os.environ.get("MIN_GAP_MIN_TRUTH", "25")),
                   "nagaoka": int(os.environ.get("MIN_GAP_MIN_NAGAOKA", "25"))}   # 2026-11-26 nagaokaも1日30本


def _min_gap_min(acct: str) -> int:
    return min(MIN_GAP_MIN, MIN_GAP_BY_ACCT.get(acct, MIN_GAP_MIN)) if MIN_GAP_MIN > 0 else 0


# 直前の投稿（全種類）からこの分数以上空いたら、ペースが足りていても1本出す（2026-11-23）
# 2026-11-25: 150→135。常駐ループは10分毎のため150では実際の間隔が150〜160分になり、C19の注意しきい値150分を超えていた。
MAX_GAP_MIN = int(os.environ.get("MAX_GAP_MIN", "135"))


def _api_last_post_epoch(acct: str) -> float:
    """Threads APIで、このアカウントの最新の投稿時刻(epoch)を返す（リプライ・コメントは除く）。失敗時0。"""
    try:
        token = os.environ[ACCOUNTS[acct]["token_key"]]
        uid = os.environ[ACCOUNTS[acct]["uid_key"]]
        q = urllib.parse.urlencode({"fields": "id,timestamp,is_reply", "limit": 10, "access_token": token})
        with urllib.request.urlopen(f"{BASE_URL}/{uid}/threads?{q}", timeout=20) as r:
            items = json.loads(r.read()).get("data", [])
        for it in items:
            if it.get("is_reply"):
                continue
            ts = it.get("timestamp", "")
            return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        pass
    return 0.0


def _last_post_file(acct: str):
    import tempfile
    from pathlib import Path as _P
    return _P(tempfile.gettempdir()) / f"threads_last_post_{acct}"


def _last_post_epoch(acct: str) -> float:
    """このマシン(常駐run)で最後に投稿した時刻(epoch)。無ければ0。"""
    try:
        return float(_last_post_file(acct).read_text().strip() or 0)
    except Exception:
        return 0.0


def _mark_last_post(acct: str) -> None:
    try:
        _last_post_file(acct).write_text(str(time.time()))
    except Exception:
        pass

def _run_account_batch(acct: str):
    """ペースに追従して投稿する。
    - 目標(DAILY_TARGET=20)に対し『今あるべき累計』との不足分を、最大 MAX_PER_RUN 本まで埋める
    - DAILY_CAP に達したら出さない（過剰投稿=スパム防止）
    - 遅れていればまとめて回復、進んでいれば控える（Mac休止後のキャッチアップ対応）
    """
    from account_ownership import is_local
    if not is_local(acct):
        return
    if _account_blocked(acct):
        log_info(acct, f"{ACCOUNTS[acct]['name']} 停止中（セキュリティ確認・トークン無効）→ {BLOCK_RETRY_MIN}分おきに試し直す: "
                       f"{(_block_state().get(acct) or {}).get('msg', '')[:80]}")
        return
    posted = _posted_count_today(acct)
    ledger_posted = posted
    api_n = None
    # ログ同期ラグ（pull_syncのreset等）でローカルログが実投稿数を過小カウントし
    # 上限超過する事故（2026-07-16 nagaoka71本）を防ぐため、外形(API実測)と比べて大きい方を使う
    try:
        from watchdog_ci import api_count_today
        api_n = api_count_today(acct)
        if api_n > posted:
            log_info(acct, f"{ACCOUNTS[acct]['name']} ログ{posted}本<API実測{api_n}本 → 実測を採用")
            posted = api_n
    except Exception:
        pass
    if posted >= _daily_cap(acct):
        log_info(acct, f"{ACCOUNTS[acct]['name']} 本日上限({_daily_cap(acct)})到達 → スキップ")
        return
    hour = (datetime.now() - timedelta(minutes=PACE_OFFSET_MIN.get(acct, 0))).hour   # 2026-11-14: アカウント別に時計をずらす
    want = _target_cumulative_by_now(hour + LOOKAHEAD_HOURS, acct)   # 次回発火(先読み)時点であるべき累計
    need = max(0, min(want, _daily_target(acct)) - posted)
    if need == 0 and api_n is not None and (api_n - ledger_posted) > 10:
        log_info(acct, f"{ACCOUNTS[acct]['name']} 台帳{ledger_posted}本だがAPI実測{api_n}本で目標充足→自パイプライン以外の投稿を検知(差分{api_n - ledger_posted}本)")
    # 遅れ幅を自動検知してバースト量を調整（スリープ復帰時に一気に回復）
    # 通常は MAX_PER_RUN まで。大きく遅れている時は最大 MAX_BURST 本まで一気に出す。
    burst_cap = MAX_BURST if need > MAX_PER_RUN else MAX_PER_RUN
    n = min(need, burst_cap)
    if n == 0 and posted < _daily_target(acct) and hour >= 20:
        n = 1   # 終盤（20時以降）のみの取りこぼし防止。終日この床を効かせると毎5分の実行が
                # 常に1本投稿し、50本を昼までに使い切って午後が無音になる
                # （2026-07-10 masaが12:56に50本完了→半日沈黙した実障害）。
    if n == 0 and posted < _daily_target(acct) and POST_HOUR_START <= datetime.now().hour < POST_HOUR_END:
        # 2026-11-23: ペース曲線（切り捨て）と、画像・外部の投稿も本数に数える設計が重なり、truthで朝〜昼に
        # 約5時間投稿が空いた（11/21 11:49〜・11/22 07:41〜）。1日10本の範囲のまま、直前の投稿（全種類・API実測）
        # から MAX_GAP_MIN 分空いたら1本出す（検品の180分FAILより前に埋める）
        _lp = _api_last_post_epoch(acct)
        if _lp and time.time() - _lp >= MAX_GAP_MIN * 60:
            log_info(acct, f"{ACCOUNTS[acct]['name']} 直前の投稿から{int((time.time() - _lp) // 60)}分空いた"
                           f"（{MAX_GAP_MIN}分以上）→ 1本出す")
            n = 1
    if MIN_GAP_MIN > 0 and n > 0:
        # 2026-11-14 1日10本化: 1回の起動で最大1本・同じアカウントの直前の投稿から MIN_GAP_MIN 分以上空ける
        n = 1
        _last = _last_post_epoch(acct)
        if _last and time.time() - _last < _min_gap_min(acct) * 60:
            log_info(acct, f"{ACCOUNTS[acct]['name']} 直前の投稿から{int((time.time() - _last) // 60)}分（{_min_gap_min(acct)}分未満）→ 今回は見送り")
            return
    if n > MAX_PER_RUN:
        log_info(acct, f"{ACCOUNTS[acct]['name']} 遅れ検知（不足{need}本）→ {n}本まとめて回復")
    # 2026-09-15: 固定回数ループだと「重複スキップ」で消費した回が投稿ゼロのまま数えられ、
    # 最終バーストで不足が残る（9/11: 不足14本→重複スキップ2回→12本投稿→48本で終了しDaily Verify FAIL）。
    # 「実際に増えた本数」が n に達するまで回し、試行回数の上限だけ n+6 で抑える。
    _sw_before = _posted_count_today(acct)
    _sw_need = need
    _BATCH_SKIP_FIRSTLINES[acct] = set()   # fix2: バッチごとにリセット
    fails = 0
    done = 0
    attempts = 0
    max_attempts = n + 6
    while done < n and attempts < max_attempts:
        if _posted_count_today(acct) >= _daily_cap(acct):
            break
        before = _posted_count_today(acct)
        _LAST_PICK_KEY.pop(acct, None)
        run_account(acct)
        after = _posted_count_today(acct)
        attempts += 1
        if _batch_note_attempt(acct, _LAST_PICK_KEY.get(acct), after > before):
            log_info(acct, f"{ACCOUNTS[acct]['name']} [{'まとめて回復' if n > MAX_PER_RUN else 'バッチ'}] "
                           f"投稿に至らなかった候補は本バッチで再選択せず次候補へ: {str(_LAST_PICK_KEY.get(acct))[:30]}")
        if after <= before:
            # 1本の失敗（重複スキップ等）で全体を打ち切らない。連続3回失敗で今回は諦める
            fails += 1
            if fails >= 3:
                break
        else:
            fails = 0
            done += after - before
            _mark_last_post(acct)
        if done < n:
            time.sleep(4)
    _selfwatch_cycle(acct, _sw_need, _sw_before, _posted_count_today(acct))


def _run_uplink_repost():
    """uplink閲覧200以上の投稿を、本文そのままmasaへ追加枠で出す（2026-10-06 masa指示）。
    - 合計20本(DAILY_CAP)の内数（台帳 kind=uplink_repost・2026-11-11に別カウンタから変更）。1サイクル最大1本＝時間帯が自然に分散
    - 本文は無加工（URL移動・[COMMENT]分割・ブリッジコメント・CTAコメントを一切付けない）
    - 重複/検品NG/失敗は status=skipped にして次へ（同じものを選び続けない＝9/29障害の教訓）"""
    from account_ownership import is_local
    if not is_local("masa"):
        return
    import uplink_repost as ur
    acct = "masa"
    hour = datetime.now().hour
    if not (POST_HOUR_START <= hour < POST_HOUR_END):
        return
    done = ur.count_today()
    if done >= ur.DAILY_N or done >= ur.want_cumulative(hour):
        return
    if _posted_count_today(acct) >= _daily_cap(acct):
        return   # 2026-11-11: 転載も合計20本の内数。上限に達していたら出さない
    pool = ur.load_pool()
    item = ur.next_item(pool)
    if item is None:
        log_info(acct, "[uplink追加] プール空（queued 0件）")
        return
    text = item["text"]
    src = item.get("source")
    comment = item.get("comment")
    why = ur.judge(text, src, comment)   # 投稿直前に再判定（面談例外はsource=uplink_rewrite_mendanのみ）（ルール更新・masa既出に追従）
    if why:
        item["status"] = "skipped"
        item["skip_reason"] = "judge:" + ",".join(why)[:80]
        ur.save_pool(pool)
        log_info(acct, f"[uplink追加] 検品NGでskip: {item['id']} {why}")
        return
    # 2026-10-23: Buffer枠±30分にBuffer直近のテーマ・型と重なるなら、今回は見送る（状態は変えない＝次サイクル以降に出る）
    _bw = _buffer_ctx(acct)
    if _bw is not None:
        _sc, _why = _buffer_overlap.overlap_score(text, _bw["items"], float(_bw["cfg"].get("similarity_threshold", 0.3)))
        if _sc > 0:
            log_info(acct, f"[uplink追加][Buffer回避 {_bw['slot']}枠] {_why} → 今回は見送り（次サイクル以降）: {item['id']}")
            return
    try:
        post_id = post_to_threads(acct, text)   # 重複ガード＋API直近重複チェックを通る。本文は無加工
    except _DuplicatePost as e:
        item["status"] = "skipped"
        item["skip_reason"] = "duplicate"
        ur.save_pool(pool)
        log_info(acct, f"[uplink追加] 重複でskip: {e}")
        return
    except Exception as e:
        item["fail"] = item.get("fail", 0) + 1
        if item["fail"] >= ur.MAX_FAIL:
            item["status"] = "skipped"
            item["skip_reason"] = f"error:{type(e).__name__}"
        ur.save_pool(pool)
        log_error(f"[{acct}] uplink追加投稿失敗({item['id']} fail={item['fail']}): {type(e).__name__}: {e}")
        return
    now = datetime.now()
    item["status"] = "posted"
    item["posted_at"] = now.strftime("%Y-%m-%dT%H:%M:%S")
    item["masa_post_id"] = post_id
    ur.save_pool(pool)
    if src == ur.SRC_MENDAN and comment:
        # 書き直し投稿: 公式LINE(URL)と個別面談の案内はコメント欄へ（本文にURLを置かない既存ルール）
        try:
            time.sleep(3)
            post_reply_to_threads(acct, post_id, comment)
        except Exception as e:
            log_error(f"[{acct}] uplink面談コメント投稿失敗({item['id']}): {type(e).__name__}: {e}")
    entry = {"date": now.strftime("%Y-%m-%d"), "index": -1, "post_id": post_id, "text": text,
             "kind": "uplink_repost", "source_id": item["id"], "source_views": item.get("views")}
    if src:
        entry["source"] = src
    with open(ACCOUNTS[acct]["posted"], "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    log_info(acct, f"[uplink追加] 投稿 {done + 1}/{ur.DAILY_N}本目 src={item['id']}({item.get('views')}v) → {post_id}")


def _run_note_intro(acct: str = "nagaoka"):
    """整体noteの紹介を1日1本（2026-12-27 masa指示）。nagaoka / truth。開始時刻は note_intro.NOTE_INTRO_HOUR。本文は読み物の導入だけ・noteのURLは返信欄。
    - 1日の本数(DAILY_CAP)の内数（台帳 kind=note_intro）。通常の1本と置き換わる
    - 通常バッチより先に呼ぶ（後だと投稿間隔の下限で毎回押し負ける）
    - 記事や一言の選び方は note_intro.py"""
    from account_ownership import is_local
    if not is_local(acct) or _account_blocked(acct):
        return
    import tempfile
    import note_intro as ni
    now = datetime.now()
    if not (ni.NOTE_INTRO_HOUR.get(acct, 99) <= now.hour < POST_HOUR_END):
        return
    today = now.strftime("%Y-%m-%d")
    pfile = ACCOUNTS[acct]["posted"]
    used = ni.records(pfile)
    posted = _posted_count_today(acct)
    try:   # 通常バッチと同じく、台帳とAPI実測の大きい方で上限を見る
        from watchdog_ci import api_count_today
        posted = max(posted, api_count_today(acct))
    except Exception:
        pass
    if any(e.get("date") == today for e in used) or posted >= _daily_cap(acct):
        return
    last = _last_post_epoch(acct)
    if last and time.time() - last < _min_gap_min(acct) * 60:
        return
    avoid = ni.used_today(today)   # 同じ日に別のアカウントと同じ記事を出さない
    got = ni.pick(used, ni.BODY[acct], style=acct, avoid_keys=avoid,
                  ok=lambda t: inspect_before_post(t, acct)[0] and not dg_is_duplicate(dg_normalize(t), acct))
    if not got:
        log_info(acct, "[note紹介] 出せる記事なし（note一覧が取れない・全部使用済み）")
        flag = Path(tempfile.gettempdir()) / f"threads_note_intro_fail_{acct}_{today}"
        if now.hour >= 21 and not flag.exists():
            flag.write_text("1")
            _notify_discord(f"⚠️Threads note紹介({acct}): 今日は出せていません（note一覧の取得失敗か候補なし）")
        return
    try:
        post_id = post_to_threads(acct, got["text"])
    except _DuplicatePost as e:
        log_info(acct, f"[note紹介] 重複でskip: {e}")
        return
    except Exception as e:
        log_error(f"[{acct}] note紹介の投稿失敗: {type(e).__name__}: {e}")
        return
    entry = {"date": today, "index": -1, "post_id": post_id, "text": got["text"], "kind": ni.KIND,
             "note_key": got["key"], "note_url": got["url"], "hook": got["hook"]}
    with open(pfile, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    _mark_last_post(acct)
    log_info(acct, f"[note紹介] 投稿 {got['key']} → {post_id}")
    try:
        time.sleep(3)
        post_reply_to_threads(acct, post_id, ni.REPLY[acct](got["url"]))
        log_info(acct, "[note紹介] ✓ 返信にURL投稿完了")
    except Exception as e:
        log_error(f"[{acct}] note紹介の返信(URL)失敗: {type(e).__name__}: {e}")
        _notify_discord(f"⚠️Threads note紹介: 返信のURLが付いていません（{ACCOUNTS[acct]['name']}）。手で返信してください: {got['url']}")


def _run_main():
    target = sys.argv[1].lower() if len(sys.argv) > 1 else "all"

    def _safe_batch(acct: str):
        # 2026-09-24: 1アカウントの例外(NameError等)でプロセスごと落ち、後続のmasaが
        # 丸1日0本になった障害の再発防止。例外はログに残して次のアカウントへ進む。
        try:
            _run_account_batch(acct)
        except Exception as e:
            import traceback
            log_error(acct, f"_run_account_batch 例外: {type(e).__name__}: {e}")
            traceback.print_exc()

    def _safe_note_intro(acct: str = "nagaoka"):
        # 失敗しても通常運用に影響させない
        try:
            _run_note_intro(acct)
        except Exception as e:
            log_error(f"[{acct}] _run_note_intro 例外: {type(e).__name__}: {e}")

    if target in ("truth", "nagaoka", "masa"):
        if target in ("nagaoka", "truth"):
            _safe_note_intro(target)
        _safe_batch(target)
    else:
        _safe_note_intro("truth")
        _safe_batch("truth")
        time.sleep(5)
        _safe_note_intro()
        _safe_batch("nagaoka")
        time.sleep(5)
        _safe_batch("masa")

    # uplink追加枠（masaのみ・通常枠の後・失敗しても通常運用に影響させない）
    if target in ("masa", "all"):
        try:
            _run_uplink_repost()
        except Exception as e:
            log_error(f"[masa] _run_uplink_repost 例外: {type(e).__name__}: {e}")

    # 投稿後にObsidianレポートを自動更新
    try:
        subprocess.run([sys.executable, str(BASE / "report.py")],
                       capture_output=True, timeout=30)
    except Exception:
        pass


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""解説画像の在庫（reel_decks.json）を見る・足す固定の入口（毎週の定期タスク threads-reel-deck-weekly が使う）。

  python3 reel_deck_add.py status              在庫の一覧（元のリール・最後に出した日・残り）
  python3 reel_deck_add.py check reel_new.json    新しい中身の検品と見本づくり（在庫には入れない）
  python3 reel_deck_add.py scores             成績（reel_deck_scores.json）だけをGitHubへ送る（足すものが無い週）
  python3 reel_deck_add.py add reel_new.json      検品に通ったものだけを在庫の先頭側へ足し、GitHubへ送る
new.json は reel_decks.json と同じ形の配列。公開の場所に置くので、再生数などの数字は src に書かない。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import reel_deck as rd

BASE = Path(__file__).parent
SCORES = "reel_deck_scores.json"   # reel_deck_learn.py が書いた成績も一緒に送る
OUT = BASE / "reel_preview"   # git には入れない
STORE = re.compile(r"整体|トゥルース|長岡|肩こり|頭痛|施術")


def inspect(acct: str, text: str, slide: bool = False) -> list[str]:
    """各アカウントの投稿前の検品。画像の文字は、投稿文だけの決まり（長さ・1行目・抽象度）を除いて同じ基準"""
    if acct in ("diet", "zutsu"):
        import diet_threads
        import zutsu_threads
        errs = (diet_threads if acct == "diet" else zutsu_threads).inspect_text(text, False)
        skip = ("短すぎ", "字超過")
    else:
        import auto_post
        errs, skip = auto_post.inspect_before_post(text, acct)[1], ("1行目", "抽象度")
    return [e for e in errs if not (slide and any(s in e for s in skip))]


def problems(e: dict) -> list[str]:
    errs = rd.validate(e)
    if errs:
        return errs
    errs = ["投稿文: " + x for x in inspect(e["acct"], e["post"])] + ["画像: " + x for x in inspect(e["acct"], rd.deck_text(e), True)]
    if re.search(r"再生|閲覧|中央値|反応率", e["src"]):
        errs.append("src に数字の成績を書かない（公開の場所）")
    if e["acct"] == "masa" and STORE.search(e["post"] + rd.deck_text(e)):
        errs.append("masa に店の話が入っている")
    return errs


def sheet(files: list[Path], out: Path) -> Path:
    from PIL import Image
    im = Image.new("RGB", (3 * 806, -(-len(files) // 3) * 456), "white")
    for i, f in enumerate(files):
        with Image.open(f) as p:
            im.paste(p.resize((800, 450)), (i % 3 * 806, i // 3 * 456))
    im.save(out, quality=88)
    return out


def main(argv: list[str]) -> int:
    import threads_media as tm
    if argv[:1] == ["status"]:
        for a in tm.REEL:
            used = {}
            for r in tm.rows(a, 3000):
                if r.get("media") == "reel":
                    used[r.get("deck")] = tm._date(r)
            b = rd.bank(a)
            print(f"\n■ {a} 在庫{len(b)}本・まだ出していない{sum(e['id'] not in used for e in b)}本")
            for e in b:
                print(f"  {e['id']}｜{''.join(e['cover']['rows']).replace('*', '')}｜元: {e['src']}｜最後: {used.get(e['id'], 'まだ')}")
        return 0
    if argv == ["scores"]:
        if not subprocess.run(["git", "status", "--porcelain", "--", SCORES], cwd=BASE, timeout=60, capture_output=True, text=True).stdout:
            print("成績に変わりなし")
            return 0
        for c in (["git", "add", SCORES], ["git", "commit", "-q", "-m", "解説画像の成績を更新", "--", SCORES],
                  ["git", "pull", "-q", "--rebase", "--autostash", "origin", "main"], ["git", "push", "-q", "origin", "HEAD:main"]):
            subprocess.run(c, cwd=BASE, timeout=120, check=True)
        print("成績をGitHubへ送った")
        return 0
    if len(argv) != 2 or argv[0] not in ("check", "add"):
        print(__doc__)
        return 2
    if argv[0] == "add":
        subprocess.run(["git", "pull", "-q", "--rebase", "--autostash", "origin", "main"], cwd=BASE, timeout=120, check=True)
    have, ok, bad = {e["id"] for e in rd.bank()}, [], 0
    for e in json.loads(Path(argv[1]).read_text(encoding="utf-8")):
        errs = problems(e) + (["同じ id が在庫にある"] if e.get("id") in have else [])
        if errs:
            bad += 1
            print(f"NG {e.get('id')}: " + " / ".join(errs))
            continue
        have.add(e["id"])
        ok.append(e)
        d = OUT / e["acct"]
        print(f"OK {e['id']} 見本: {sheet(rd.render(e, d / e['id'], e['id']), d / (e['id'] + '.jpg'))}")
    if argv[0] == "add" and ok:
        bank = ok + rd.bank()   # 新しいものから先に出す
        rd.BANK.write_text(json.dumps(bank, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        for c in (["git", "add", rd.BANK.name, SCORES], ["git", "commit", "-q", "-m", f"解説画像を{len(ok)}本足す", "--", rd.BANK.name, SCORES],
                  ["git", "pull", "-q", "--rebase", "--autostash", "origin", "main"], ["git", "push", "-q", "origin", "HEAD:main"]):
            subprocess.run(c, cwd=BASE, timeout=120, check=True)
        print(f"在庫に{len(ok)}本足してGitHubへ送った")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

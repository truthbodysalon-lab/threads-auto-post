#!/usr/bin/env python3
"""反応が良かったリールの中身を、Threadsの解説画像（横1600x900・5〜7枚）にして描く（2026-12-29 masa指示
「最後アカウントのフォロー誘導をCTAにして」「リール投稿で反応良かったやつを解説画像で解説するようにして」）。

中身は reel_decks.json（1本＝1つの解説）。最後のページは必ずフォローのお願い（このファイルが自動で付ける）。
文字の中の *…* は差し色で強調する。写真は院で撮った本物だけ（assets/pose=院長の実演・assets/photos）。
ページの種類: say=大きな一言 / num=番号つきの説明 / vs=2つを比べる / check=当てはまる数を数える / pose=実演写真と手順
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from slide_deck import ASSETS, BAND, H, TEXT, THEMES, W, WHITE, _base, _char
from zutsu_figure import _font, draw_lines, fit_text

BANK = Path(__file__).parent / "reel_decks.json"
BODY_H = H - BAND
PANEL = 720      # 右の写真の幅
FOLLOW = {       # 最後のページ。毎日投稿しているのは事実（1日10〜30本）
    "truth": ("@truth_body_salon", ["整体師の本音と、", "*自分でできる体のケア*を", "毎日投稿しています"]),
    "nagaoka": ("@truth_nagaoka", ["首・肩がつらい人へ", "*今日できること*を", "毎日投稿しています"]),
    "zutsu": ("@truth_nagaoka_zutsuu", ["頭痛でつらい日を", "*減らすヒント*を", "毎日投稿しています"]),
    "diet": ("@truth_nagaoka_daietto", ["がまんしない", "*食べ方のコツ*を", "毎日投稿しています"]),
    "masa": ("@masahide_takahashi_", ["小さなお店の", "*集客のコツ*を", "毎日投稿しています"]),
}
LIMITS = {"kick": 14, "row": 12, "say": 14, "sub": 44, "head": 16, "body": 78, "item": 22, "step": 30, "side": 9, "vbody": 40}


def plain(s) -> str:
    return str(s or "").replace("*", "")


def picture(name: str | None) -> Path | None:
    if not name:
        return None
    for d in ("pose", "photos", "diet"):
        p = ASSETS / d / f"{name}.jpg"
        if p.exists():
            return p
    raise FileNotFoundError(f"写真が無い: {name}")


def validate(e: dict) -> list[str]:
    errs: list[str] = []

    def chk(label, v, lim, lo=1):
        n = len(plain(v).strip())
        if not lo <= n <= lim:
            errs.append(f"{label} は{lo}〜{lim}字({n}字)「{plain(v)[:20]}」")
        if str(v or "").count("*") % 2:
            errs.append(f"{label} の * が閉じていない")

    for k in ("id", "acct", "src", "post"):
        if not e.get(k):
            errs.append(f"{k} が無い")
    if e.get("acct") not in THEMES:
        return errs + ["acct が違う"]
    if not 30 <= len(e.get("post", "")) <= 400:
        errs.append(f"投稿文は30〜400字({len(e.get('post', ''))}字)")
    c, pages = e.get("cover") or {}, e.get("pages") or []
    chk("表紙の小見出し", c.get("kick"), LIMITS["kick"])
    if not 2 <= len(c.get("rows") or []) <= 4:
        errs.append("表紙は2〜4行")
    for r in c.get("rows") or []:
        chk("表紙の行", r, LIMITS["row"])
    if not 3 <= len(pages) <= 7:
        errs.append(f"中のページは3〜7枚({len(pages)}枚)")
    for i, p in enumerate(pages, 2):
        t = p.get("t")
        if t == "say":
            if not 1 <= len(p.get("rows") or []) <= 4:
                errs.append(f"{i}枚目: 一言は1〜4行")
            for r in p.get("rows") or []:
                chk(f"{i}枚目の行", r, LIMITS["say"])
            chk(f"{i}枚目の補足", p.get("sub"), LIMITS["sub"], 0)
        elif t == "num":
            chk(f"{i}枚目の見出し", p.get("head"), LIMITS["head"])
            chk(f"{i}枚目の説明", p.get("body"), LIMITS["body"], 10)
        elif t == "vs":
            chk(f"{i}枚目の見出し", p.get("head"), LIMITS["head"] + 6)
            for s in ("l", "r"):
                chk(f"{i}枚目の{s}", (p.get(s) or {}).get("head"), LIMITS["side"])
                chk(f"{i}枚目の{s}の説明", (p.get(s) or {}).get("body"), LIMITS["vbody"], 4)
        elif t == "check":
            chk(f"{i}枚目の見出し", p.get("head"), LIMITS["head"] + 6)
            if not 3 <= len(p.get("items") or []) <= 5:
                errs.append(f"{i}枚目: 項目は3〜5個")
            for r in p.get("items") or []:
                chk(f"{i}枚目の項目", r, LIMITS["item"])
        elif t == "pose":
            chk(f"{i}枚目の見出し", p.get("head"), LIMITS["head"])
            if not 1 <= len(p.get("steps") or []) <= 3 or not p.get("pic"):
                errs.append(f"{i}枚目: 手順は1〜3個・写真が要る")
            for r in p.get("steps") or []:
                chk(f"{i}枚目の手順", r, LIMITS["step"])
        else:
            errs.append(f"{i}枚目の種類が違う: {t}")
    for n in [c.get("pic")] + [p.get("pic") for p in pages]:
        try:
            picture(n)
        except FileNotFoundError as x:
            errs.append(str(x))
    return errs


def deck_text(e: dict) -> str:
    """検品用に、画像の文字を全部つなげる"""
    out = [e["cover"]["kick"], "".join(e["cover"]["rows"])]
    for p in e["pages"]:
        out += ["".join(p.get("rows") or []), p.get("sub"), p.get("head"), p.get("body")]
        out += [x for s in ("l", "r") if p.get(s) for x in (p[s]["head"], p[s]["body"])]
        out += (p.get("items") or []) + (p.get("steps") or [])
    return "\n".join(plain(x) for x in out if x)


# ── 描く ─────────────────────────────────────

def rich(d, x: int, cy: int, line: str, font, fill, acc, anchor: str = "l") -> None:
    """*…* を差し色にして1行書く"""
    parts = line.split("*")
    if anchor == "m":
        x -= int(d.textlength("".join(parts), font=font)) // 2
    for i, s in enumerate(parts):
        d.text((x, cy), s, font=font, fill=acc if i % 2 else fill, anchor="lm")
        x += d.textlength(s, font=font)


def rows_block(d, x: int, cy: int, rows: list[str], width: int, height: int, fill, acc, sizes, anchor="l", lead=1.36) -> int:
    """行の区切りはそのまま、いちばん大きく置く。上端のyを返す"""
    size = next((z for z in sizes if max(d.textlength(plain(r), font=_font(z)) for r in rows) <= width and z * lead * len(rows) <= height), sizes[-1])
    lh = int(size * lead)
    y0 = cy - lh * len(rows) // 2
    for i, r in enumerate(rows):
        rich(d, x, y0 + lh * i + lh // 2, r, _font(size), fill, acc, anchor)
    return y0


def panel(img, d, t, pic: Path | None, pose: str, focus=(.5, .35), x0: int = W - PANEL):
    if pic:
        img.paste(ImageOps.fit(Image.open(pic).convert("RGB"), (W - x0, BODY_H), Image.LANCZOS, centering=focus), (x0, 0))
        d.polygon([(x0 - 2, 0), (x0 + 74, 0), (x0 - 2, BODY_H)], fill=t["main"])
        d.line([(x0 + 74, 0), (x0 - 2, BODY_H)], fill=t["acc"], width=10)
    else:
        d.rectangle([x0, 0, W, BODY_H - 1], fill=t["bg"])
        d.polygon([(x0 - 2, 0), (x0 + 74, 0), (x0 - 2, BODY_H)], fill=t["main"])
        d.line([(x0 + 74, 0), (x0 - 2, BODY_H)], fill=t["acc"], width=10)
        _char(img, t, pose, (x0 + 40 + W) // 2, 730)
    d.rectangle([0, BODY_H, W, H], fill=t["main"])   # 帯は写真の上に描き直す


def bright(t) -> tuple:
    """濃い面の上で読める差し色"""
    return t["acc"] if sum(t["acc"]) > 380 else (255, 214, 102)


def band(d, t, page, total, last=False):
    d.rectangle([0, BODY_H, W, H], fill=t["main"])
    d.rectangle([0, BODY_H, W, BODY_H + 5], fill=t["acc"])
    d.text((56, BODY_H + BAND // 2 + 2), t["name"], font=_font(36), fill=WHITE, anchor="lm")
    d.text((W - 56, BODY_H + BAND // 2 + 2), f"{page} / {total}" + ("" if last else "　›"), font=_font(36), fill=WHITE, anchor="rm")


def p_cover(e, t, total):
    img, d = _base(t, 1, total)
    x0 = W - PANEL
    d.rectangle([0, 0, W, BODY_H - 1], fill=t["main"])
    panel(img, d, t, picture(e["cover"].get("pic")), e["cover"].get("pose", "think"), (.5, e["cover"].get("fy", .3)))
    y = rows_block(d, 60, BODY_H // 2 + 50, e["cover"]["rows"], x0 - 70, 560, WHITE, bright(t), range(132, 71, -4))
    k = e["cover"]["kick"]
    f = _font(42)
    w = int(d.textlength(k, font=f)) + 60
    d.rounded_rectangle([60, y - 104, 60 + w, y - 28], radius=38, fill=bright(t))
    d.text((60 + w // 2, y - 65), k, font=f, fill=(40, 36, 40), anchor="mm")
    band(d, t, 1, total)
    return img


def p_say(p, t, page, total):
    img, d = _base(t, page, total)
    d.rectangle([0, 0, W, BODY_H - 1], fill=t["main"])
    sub = p.get("sub")
    rows_block(d, W // 2, BODY_H // 2 - (90 if sub else 0), p["rows"], W - 220, 520, WHITE, bright(t), range(148, 79, -4), "m")
    if sub:
        d.rectangle([W // 2 - 60, 606, W // 2 + 60, 612], fill=bright(t))
        f, ls, lh = fit_text(d, plain(sub), W - 300, 150, range(54, 41, -2), 2, 1.4)
        for i, r in enumerate(ls):
            d.text((W // 2, 702 - lh * len(ls) // 2 + lh * i + lh // 2), r, font=f, fill=WHITE, anchor="mm")
    band(d, t, page, total)
    return img


def _head(d, t, head, n=None):
    d.rectangle([0, 0, W, 190], fill=t["main"])
    x = 60
    if n:
        d.ellipse([52, 33, 176, 157], fill=bright(t))
        d.text((114, 95), str(n), font=_font(80), fill=(40, 36, 40), anchor="mm")
        x = 212
    size = next((z for z in range(88, 55, -4) if d.textlength(plain(head), font=_font(z)) <= W - x - 60), 56)
    rich(d, x, 96, head, _font(size), WHITE, bright(t))


def p_num(p, t, page, total):
    img, d = _base(t, page, total)
    pic = picture(p.get("pic"))
    x1 = 1000 if pic else 1170
    if pic:
        img.paste(ImageOps.fit(Image.open(pic).convert("RGB"), (W - x1 - 40, BODY_H - 190), Image.LANCZOS, centering=(.5, p.get("fy", .3))), (x1 + 40, 190))
    _head(d, t, p["head"], p.get("n"))
    f, ls, lh = fit_text(d, plain(p["body"]), x1 - 130, 540, range(80, 53, -2), 7, 1.5)
    draw_lines(d, 72, 190 + (BODY_H - 190) // 2, ls, f, lh, TEXT)
    if not pic:
        _char(img, t, p.get("pose") or ("idea", "point", "think")[page % 3], 1390, 540)
    band(d, t, page, total)
    return img


def p_vs(p, t, page, total):
    img, d = _base(t, page, total)
    _head(d, t, p["head"])
    xo = p.get("mark") == "xo"
    for i, s in enumerate(("l", "r")):
        x = 52 + i * 762
        good = i == 1
        col = ((150, 150, 158) if not good else t["acc"]) if xo else (t["main"] if not good else t["acc"])
        d.rounded_rectangle([x, 226, x + 734, BODY_H - 30], radius=34, fill=WHITE, outline=col, width=8)
        d.rounded_rectangle([x, 226, x + 734, 386], radius=34, fill=col)
        d.rectangle([x, 330, x + 734, 386], fill=col)
        head = p[s]["head"]
        ink = WHITE if sum(col) <= 480 else (40, 36, 40)
        size = next((z for z in range(80, 47, -4) if d.textlength(plain(head), font=_font(z)) <= (560 if xo else 670)), 48)
        cx = x + 367 + (52 if xo else 0)
        d.text((cx, 306), plain(head), font=_font(size), fill=ink, anchor="mm")
        if xo:
            bx = int(cx - d.textlength(plain(head), font=_font(size)) / 2 - 62)
            if good:
                d.ellipse([bx - 34, 272, bx + 34, 340], outline=ink, width=12)
            else:
                d.line([(bx - 30, 276), (bx + 30, 336)], fill=ink, width=12)
                d.line([(bx + 30, 276), (bx - 30, 336)], fill=ink, width=12)
        f, ls, lh = fit_text(d, plain(p[s]["body"]), 640, 350, range(72, 47, -2), 5, 1.44)
        draw_lines(d, x + 48, 386 + (BODY_H - 30 - 386) // 2, ls, f, lh, TEXT)
    band(d, t, page, total)
    return img


def p_check(p, t, page, total):
    img, d = _base(t, page, total)
    _head(d, t, p["head"])
    n, x1 = len(p["items"]), 1190
    step = (BODY_H - 190 - 50) // n
    for i, it in enumerate(p["items"]):
        cy = 190 + 25 + step * i + step // 2
        d.rounded_rectangle([52, cy - step // 2 + 8, x1, cy + step // 2 - 8], radius=24, fill=WHITE, outline=(226, 220, 210), width=3)
        d.rounded_rectangle([84, cy - 32, 148, cy + 32], radius=12, fill=bright(t))
        if p.get("mark") == "num":
            d.text((116, cy), str(i + 1), font=_font(48), fill=(40, 36, 40), anchor="mm")
        else:
            d.line([(99, cy + 2), (112, cy + 15), (134, cy - 13)], fill=(40, 36, 40), width=9)
        size = next((z for z in range(64, 39, -2) if d.textlength(plain(it), font=_font(z)) <= x1 - 214), 40)
        d.text((180, cy), plain(it), font=_font(size), fill=TEXT, anchor="lm")
    _char(img, t, p.get("pose", "point"), 1400, 540)
    band(d, t, page, total)
    return img


def p_pose(p, t, page, total):
    img, d = _base(t, page, total)
    x0 = 700
    img.paste(ImageOps.fit(Image.open(picture(p["pic"])).convert("RGB"), (x0, BODY_H), Image.LANCZOS, centering=(.5, p.get("fy", .4))), (0, 0))
    d.rectangle([x0, 0, x0 + 8, BODY_H], fill=t["acc"])
    d.rectangle([x0 + 8, 0, W, 190], fill=t["main"])
    size = next((z for z in range(80, 47, -4) if d.textlength(plain(p["head"]), font=_font(z)) <= W - x0 - 110), 48)
    rich(d, x0 + 56, 96, p["head"], _font(size), WHITE, bright(t))
    n = len(p["steps"])
    step = (BODY_H - 190 - 40) // n
    for i, s in enumerate(p["steps"]):
        cy = 210 + step * i + step // 2
        d.ellipse([x0 + 52, cy - 44, x0 + 140, cy + 44], fill=bright(t))
        d.text((x0 + 96, cy), str(i + 1), font=_font(56), fill=(40, 36, 40), anchor="mm")
        f, ls, lh = fit_text(d, plain(s), W - x0 - 230, step - 16, range(64, 43, -2), 3, 1.32)
        draw_lines(d, x0 + 176, cy, ls, f, lh, TEXT)
    band(d, t, page, total)
    return img


def p_follow(acct, t, total):
    """最後のページ＝フォローのお願い"""
    img, d = _base(t, total, total)
    d.rectangle([0, 0, W, BODY_H - 1], fill=t["main"])
    handle, rows = FOLLOW[acct]
    panel(img, d, t, None, "greet")
    rows_block(d, 60, 262, rows, W - PANEL - 70, 400, WHITE, bright(t), range(96, 63, -4))
    d.rounded_rectangle([60, 500, 800, 636], radius=68, fill=bright(t))
    d.text((430, 570), "フォローして受け取る", font=_font(58), fill=(40, 36, 40), anchor="mm")
    size = next((z for z in range(52, 35, -2) if d.textlength(handle, font=_font(z)) <= 740), 36)
    d.text((430, 706), handle, font=_font(size), fill=WHITE, anchor="mm")
    band(d, t, total, total, last=True)
    return img


DRAW = {"say": p_say, "num": p_num, "vs": p_vs, "check": p_check, "pose": p_pose}


def render(e: dict, out_dir: Path, stem: str) -> list[Path]:
    t, total = THEMES[e["acct"]], len(e["pages"]) + 2
    pages = [p_cover(e, t, total)] + [DRAW[p["t"]](p, t, i, total) for i, p in enumerate(e["pages"], 2)] + [p_follow(e["acct"], t, total)]
    out_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for i, im in enumerate(pages, 1):
        out.append(out_dir / f"{stem}_{i}.jpg")
        im.save(out[-1], "JPEG", quality=88, optimize=True)
    return out


def bank(acct: str | None = None) -> list[dict]:
    return [e for e in json.loads(BANK.read_text(encoding="utf-8")) if acct in (None, e.get("acct"))]

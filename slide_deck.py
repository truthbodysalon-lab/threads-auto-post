#!/usr/bin/env python3
"""Threadsの投稿文を解説するスライド（横1600x900・4〜5枚）を描く（2026-12-29 masa指示
「写真を使ったり 文章を解説するようなスライド画像を投稿するようにして」）。

表紙（写真つき）→ ポイント2〜3枚 → 今日やること。絵は AI で作らない: 写真=院で撮った本物（assets/photos）、
キャラクター・ダイエットの絵=すでにある素材（assets/char・assets/diet）。文字は Pillow で置く。
deck = {"title": "18字まで", "points": [{"head": "14字まで", "body": "60字まで"} x 2〜3], "action": "36字まで"}
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from zutsu_figure import _font, draw_lines, fit_text

W, H, BAND = 1600, 900, 84
ASSETS = Path(__file__).parent / "assets"
WHITE, TEXT, SUB = (255, 255, 255), (40, 40, 48), (110, 110, 120)
# main=濃い面, acc=差し色, bg=地, char=キャラクター（s=院長・m=プロフィール画像の人）
THEMES = {
    "truth": {"main": (24, 84, 74), "acc": (240, 184, 82), "bg": (250, 247, 240), "char": "s", "name": "整体院トゥルース 院長｜髙橋雅英"},
    "nagaoka": {"main": (28, 82, 116), "acc": (244, 172, 104), "bg": (246, 249, 250), "char": "s", "name": "肩こり頭痛専門｜整体院トゥルース"},
    "zutsu": {"main": (31, 52, 92), "acc": (232, 170, 66), "bg": (250, 246, 238), "char": "s", "name": "頭痛改善専門｜整体院トゥルース"},
    "diet": {"main": (176, 78, 30), "acc": (92, 132, 50), "bg": (254, 247, 236), "char": "s", "name": "ダイエット専門｜整体院トゥルース"},
    "masa": {"main": (46, 44, 54), "acc": (242, 156, 52), "bg": (252, 248, 242), "char": "m", "name": "お店のインスタ集客｜髙橋雅英"},
}
TITLE_MAX, HEAD_MAX, BODY_MAX, ACTION_MAX = 20, 15, 62, 38


def title_rows(title: str) -> list[str]:
    return [r.strip() for r in str(title or "").replace("／", "/").split("/") if r.strip()]


def validate(deck) -> list[str]:
    if not isinstance(deck, dict):
        return ["スライドの中身が無い"]
    errs, pts = [], deck.get("points")
    for key, lim in (("title", TITLE_MAX), ("action", ACTION_MAX)):
        v = str(deck.get(key) or "").strip()
        if key == "title":
            v = "".join(title_rows(v))
            if len(title_rows(deck.get(key))) > 3 or any(len(r) > 10 for r in title_rows(deck.get(key))):
                errs.append("title は / で区切って1行9字まで・3行まで")
        if not v or len(v) > lim:
            errs.append(f"{key} は1〜{lim}字({len(v)}字)")
    if not isinstance(pts, list) or not 2 <= len(pts) <= 3 or not all(isinstance(p, dict) for p in pts):
        return errs + ["points は2〜3個"]
    for i, p in enumerate(pts, 1):
        for key, lo, lim in (("head", 2, HEAD_MAX), ("body", 15, BODY_MAX)):
            v = str(p.get(key) or "").strip()
            if not lo <= len(v) <= lim:
                errs.append(f"ポイント{i}の{key} は{lo}〜{lim}字({len(v)}字)")
    return errs


def deck_text(deck: dict) -> str:
    """検品用に、スライドの文字を1本にする"""
    return "\n".join(["".join(title_rows(deck.get("title")))] + [f"{p.get('head')}\n{p.get('body')}" for p in deck.get("points") or []]
                     + [str(deck.get("action") or "")])


def _base(t: dict, page: int, total: int):
    img = Image.new("RGB", (W, H), t["bg"])
    d = ImageDraw.Draw(img)
    d.rectangle([0, H - BAND, W, H], fill=t["main"])
    d.rectangle([0, H - BAND, W, H - BAND + 5], fill=t["acc"])
    d.text((56, H - BAND // 2 + 2), t["name"], font=_font(36), fill=WHITE, anchor="lm")
    d.text((W - 56, H - BAND // 2 + 2), f"{page} / {total}", font=_font(36), fill=WHITE, anchor="rm")
    return img, d


def _on_acc(t: dict):
    """差し色の上に置く字の色（明るい差し色には濃い字・濃い差し色には白）"""
    return t["main"] if sum(t["acc"]) > 380 else WHITE


def _char(img, t: dict, pose: str, cx: int, height: int) -> None:
    """キャラクターの上半身を、下の帯に立たせる"""
    c = Image.open(ASSETS / "char" / f"{t['char']}_{pose}.png").convert("RGBA")
    c = c.crop((0, 0, c.width, int(c.height * 0.62)))
    c = c.resize((round(c.width * height / c.height), height), Image.LANCZOS)
    img.paste(c, (cx - c.width // 2, H - BAND - height), c)


def cover(deck, t, total, picture: Path | None, focus: float, pose: str = "present"):
    img, d = _base(t, 1, total)
    split = 860
    d.rectangle([0, 0, split, H - BAND - 1], fill=t["main"])
    if picture:
        img.paste(ImageOps.fit(Image.open(picture).convert("RGB"), (W - split, H - BAND), Image.LANCZOS, centering=(focus, .5)), (split, 0))
    else:
        _char(img, t, pose, (split + W) // 2, 730)
    d.rectangle([split, 0, split + 8, H - BAND - 1], fill=t["acc"])
    rows = title_rows(deck["title"])
    if len(rows) > 1:   # 意味の切れ目で区切ってある見出しは、その行のまま一番大きく置く
        size = next((z for z in range(124, 71, -4) if max(d.textlength(r, font=_font(z)) for r in rows) <= split - 124), 72)
        font, lines, lh = _font(size), rows, int(size * 1.34)
    else:
        font, lines, lh = fit_text(d, rows[0], split - 130, 470, range(112, 79, -4), 4, 1.32)
    cy = (H - BAND) // 2 + 46
    top = cy - lh * len(lines) // 2
    chip = f"{len(deck['points'])}つのポイントで解説"
    cw = int(d.textlength(chip, font=_font(40))) + 56
    d.rounded_rectangle([64, top - 104, 64 + cw, top - 32], radius=36, fill=t["acc"])
    d.text((64 + cw // 2, top - 68), chip, font=_font(40), fill=_on_acc(t), anchor="mm")
    draw_lines(d, 64, cy, lines, font, lh, WHITE)
    return img


def point(deck, t, i: int, total: int):
    img, d = _base(t, i + 2, total)
    p = deck["points"][i]
    d.rectangle([0, 0, W, 226], fill=t["main"])
    d.ellipse([56, 45, 192, 181], fill=t["acc"])
    d.text((124, 113), str(i + 1), font=_font(84), fill=_on_acc(t), anchor="mm")
    font, lines, lh = fit_text(d, p["head"].strip(), W - 300, 190, range(92, 63, -4), 2, 1.12)
    draw_lines(d, 232, 113, lines, font, lh, WHITE)
    x1 = 1190
    d.rounded_rectangle([56, 270, x1, H - BAND - 44], radius=36, fill=WHITE, outline=(228, 222, 212), width=3)
    font, lines, lh = fit_text(d, p["body"].strip(), x1 - 56 - 110, 440, range(72, 51, -2), 6, 1.42)
    draw_lines(d, 112, (270 + H - BAND - 44) // 2, lines, font, lh, TEXT)
    _char(img, t, ("think", "idea", "point")[i], 1395, 520)
    return img


def summary(deck, t, total: int):
    img, d = _base(t, total, total)
    x1 = 1170
    d.rounded_rectangle([56, 44, 56 + 360, 126], radius=40, fill=t["main"])
    d.text((236, 86), "今日やること", font=_font(46), fill=WHITE, anchor="mm")
    font, lines, lh = fit_text(d, deck["action"].strip(), x1 - 56, 290, range(84, 57, -2), 3, 1.32)
    draw_lines(d, 56, 292, lines, font, lh, t["main"])
    d.rectangle([56, 456, x1, 460], fill=t["acc"])
    n = len(deck["points"])
    step = 300 // n
    for i, p in enumerate(deck["points"]):
        cy = 480 + step // 2 + i * step
        d.ellipse([60, cy - 30, 120, cy + 30], fill=t["acc"])
        d.line([(75, cy + 1), (87, cy + 13), (107, cy - 12)], fill=WHITE, width=8)
        f, ls, l = fit_text(d, p["head"].strip(), x1 - 150, step, range(56, 43, -2), 1)
        draw_lines(d, 146, cy, ls, f, l, TEXT)
    _char(img, t, "ok", 1385, 640)
    return img


def render(deck: dict, account: str, out_dir: Path, stem: str, picture: Path | None = None, focus: float = 0.5,
           pose: str = "present") -> list[Path]:
    t, total = THEMES[account], len(deck["points"]) + 2
    pages = [cover(deck, t, total, picture, focus, pose)] + [point(deck, t, i, total) for i in range(len(deck["points"]))] + [summary(deck, t, total)]
    out_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for i, im in enumerate(pages, 1):
        out.append(out_dir / f"{stem}_{i}.jpg")
        im.save(out[-1], "JPEG", quality=88, optimize=True)
    return out


def photo_page(photo: Path, out: Path) -> Path:
    """写真1枚の投稿用。横1600x900に切り抜くだけ（加工はしない）"""
    out.parent.mkdir(parents=True, exist_ok=True)
    ImageOps.fit(Image.open(photo).convert("RGB"), (W, H), Image.LANCZOS, centering=(.5, .3)).save(out, "JPEG", quality=90, optimize=True)
    return out

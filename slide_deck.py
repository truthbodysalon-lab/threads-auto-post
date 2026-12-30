#!/usr/bin/env python3
"""画像つき投稿の共通部品（色・名前・キャラクター・写真1枚の切り抜き）。解説画像の本体は reel_deck.py"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from zutsu_figure import _font

# 解説画像は横1600x1200（4:3）。Threadsは3枚以上の投稿の横長画像を4:3の枠に切って見せるため、16:9だと左右が12.5%ずつ欠けた
# （2026-12-31 masa指摘「スライド画像サイズが合ってない」・実際の画面で枠245x184を測定）。1枚だけの写真は切られないので16:9のまま
W, H, BAND = 1600, 1200, 96
PHOTO_SIZE = (1600, 900)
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

def _base(t: dict, page: int, total: int):
    img = Image.new("RGB", (W, H), t["bg"])
    d = ImageDraw.Draw(img)
    d.rectangle([0, H - BAND, W, H], fill=t["main"])
    d.rectangle([0, H - BAND, W, H - BAND + 5], fill=t["acc"])
    d.text((56, H - BAND // 2 + 2), t["name"], font=_font(42), fill=WHITE, anchor="lm")
    d.text((W - 56, H - BAND // 2 + 2), f"{page} / {total}", font=_font(42), fill=WHITE, anchor="rm")
    return img, d


def _char(img, t: dict, pose: str, cx: int, height: int) -> None:
    """キャラクターの上半身を、下の帯に立たせる"""
    c = Image.open(ASSETS / "char" / f"{t['char']}_{pose}.png").convert("RGBA")
    c = c.crop((0, 0, c.width, int(c.height * 0.62)))
    c = c.resize((round(c.width * height / c.height), height), Image.LANCZOS)
    img.paste(c, (cx - c.width // 2, H - BAND - height), c)


def photo_page(photo: Path, out: Path, y: float = .3) -> Path:
    """写真1枚の投稿用。横1600x900に切り抜くだけ（加工はしない）。y=縦の位置（0=上・1=下。施術の写真は手元が切れないよう下寄り）"""
    out.parent.mkdir(parents=True, exist_ok=True)
    ImageOps.fit(Image.open(photo).convert("RGB"), PHOTO_SIZE, Image.LANCZOS, centering=(.5, y)).save(out, "JPEG", quality=90, optimize=True)
    return out

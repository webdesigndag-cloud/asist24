"""Иконки для Android: legacy (растровые) и foreground для adaptive icon."""

from pathlib import Path

from PIL import Image, ImageDraw

BASE = Path(__file__).resolve().parent
SRC_ICON = BASE.parent / "assistant" / "static" / "icon-512.png"

DENSITIES = {
    "mdpi": (48, 108),
    "hdpi": (72, 162),
    "xhdpi": (96, 216),
    "xxhdpi": (144, 324),
    "xxxhdpi": (192, 432),
}

WHITE = (240, 246, 255)
CHECK = (47, 208, 138)
DARK = (8, 26, 18)
SS = 4


def foreground(size: int) -> Image.Image:
    """Прозрачный фон, конверт с галочкой в безопасной зоне (~66%)."""
    s = size * SS
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    zone = 0.66
    w = s * zone
    left = (s - w) / 2
    right = left + w
    top = s * 0.33
    bottom = s * 0.67

    draw.rounded_rectangle([left, top, right, bottom], radius=s * 0.02, fill=WHITE)

    line = max(2, int(s * 0.018))
    mid = (left + right) / 2
    draw.line([(left + line / 2, top + line / 2),
               (mid, (top + bottom) * 0.56),
               (right - line / 2, top + line / 2)],
              fill=(20, 34, 62), width=line, joint="curve")

    cx, cy = s * 0.735, s * 0.705
    r = s * 0.105
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=CHECK,
                 outline=(11, 18, 32), width=max(1, int(s * 0.008)))
    lw = max(2, int(s * 0.03))
    draw.line([(cx - r * 0.45, cy + r * 0.02),
               (cx - r * 0.10, cy + r * 0.38),
               (cx + r * 0.50, cy - r * 0.38)],
              fill=DARK, width=lw, joint="curve")

    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    base = Image.open(SRC_ICON).convert("RGBA")
    for density, (legacy, fg) in DENSITIES.items():
        out = BASE / "res" / f"mipmap-{density}"
        out.mkdir(parents=True, exist_ok=True)
        base.resize((legacy, legacy), Image.LANCZOS).save(out / "ic_launcher.png")
        foreground(fg).save(out / "ic_launcher_fg.png")
        print(f"{density}: {legacy}px / {fg}px")


if __name__ == "__main__":
    main()

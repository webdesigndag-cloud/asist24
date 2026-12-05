"""Генерация иконок PWA: конверт + галочка на синем градиенте."""

from PIL import Image, ImageDraw

BG_TOP = (35, 62, 122)
BG_BOTTOM = (12, 20, 38)
WHITE = (240, 246, 255)
CHECK = (47, 208, 138)
SCALE = 4


def rounded_mask(size, radius):
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return mask


def gradient(size):
    img = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / max(1, size - 1)
        img.putpixel((0, y), tuple(
            int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3)))
    return img.resize((size, size))


def make_icon(size, maskable=False):
    s = size * SCALE
    img = gradient(s)
    draw = ImageDraw.Draw(img)

    inset = int(s * 0.19)
    if maskable:
        inset = int(s * 0.26)

    # конверт
    left, right = inset, s - inset
    top, bottom = int(s * 0.30), int(s * 0.70)
    radius = int(s * 0.035)
    draw.rounded_rectangle([left, top, right, bottom], radius=radius, fill=WHITE)

    # клапан конверта
    line = max(2, int(s * 0.032))
    mid = (left + right) // 2
    draw.line([(left + line // 2, top + line // 2),
               (mid, int((top + bottom) * 0.56)),
               (right - line // 2, top + line // 2)],
              fill=BG_TOP, width=line, joint="curve")

    # зелёная галочка
    cx, cy = int(s * 0.74), int(s * 0.745)
    r = int(s * 0.155)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=CHECK, outline=(11, 18, 32), width=max(2, int(s * 0.012)))
    lw = max(3, int(s * 0.045))
    draw.line([(cx - r * 0.45, cy + r * 0.02),
               (cx - r * 0.10, cy + r * 0.38),
               (cx + r * 0.50, cy - r * 0.38)],
              fill=(8, 26, 18), width=lw, joint="curve")

    img = img.resize((size, size), Image.LANCZOS)

    if maskable:
        canvas = gradient(size)
        inner = img.resize((int(size * 0.82), int(size * 0.82)), Image.LANCZOS)
        offset = (size - inner.width) // 2
        canvas.paste(inner, (offset, offset), rounded_mask(inner.width, int(size * 0.12)))
        return canvas

    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(img, (0, 0), rounded_mask(size, int(size * 0.22)))
    return out


if __name__ == "__main__":
    make_icon(192).save("static/icon-192.png")
    make_icon(512).save("static/icon-512.png")
    make_icon(512, maskable=True).save("static/icon-maskable-512.png")
    make_icon(180).save("static/apple-touch-icon.png")
    print("icons written")

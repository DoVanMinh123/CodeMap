"""Draw codemap.ico and codemap.icns (macOS) (the web page's logo: three nodes joined, on a violet-to-cyan rounded
square). Needs Pillow.

  python app/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024  # drawn large, scaled down for every icon size


def draw() -> Image.Image:
    grad = Image.new("RGBA", (S, S))
    a, b = (143, 114, 255), (47, 212, 238)          # --accent, --accent2
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * S - 2)
            px[x, y] = tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.24), fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    u = S / 24                                      # the SVG's 24-unit grid
    w = int(2.2 * u)
    p1, p2, p3 = (7 * u, 7 * u), (17 * u, 7 * u), (12 * u, 17 * u)
    d.line([(7.5 * u, 8.5 * u), (12 * u, 16.5 * u), (16.5 * u, 8.5 * u)], fill="white", width=w, joint="curve")
    d.line([(9 * u, 7 * u), (15 * u, 7 * u)], fill="white", width=w)
    r = 2.7 * u
    for cx, cy in (p1, p2, p3):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill="white")
    return img


def main():
    out = Path(__file__).with_name("codemap.ico")
    logo = draw()
    logo.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(out)
    mac = Image.new("RGBA", (S, S), (0, 0, 0, 0))       # macOS icons keep a margin: 824 of 1024
    mac.paste(logo.resize((824, 824), Image.LANCZOS), (100, 100))
    mac.save(out.with_suffix(".icns"))
    print(out.with_suffix(".icns"))


if __name__ == "__main__":
    main()

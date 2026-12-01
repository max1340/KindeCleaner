"""Generate multi-resolution Windows 11 style app.ico for KindleCleaner."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw


def draw_icon(size: int) -> Image.Image:
    """Render a crisp minimalist rounded book icon at high resolution and downsample."""
    scale = 4
    w = size * scale
    img = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Outer rounded square background in calm graphite-slate (#3F4448)
    pad = int(w * 0.06)
    radius = int(w * 0.22)
    draw.rounded_rectangle(
        [pad, pad, w - pad, w - pad],
        radius=radius,
        fill=(63, 68, 72, 255),
    )

    # Subtle inner border highlight
    inner_pad = int(w * 0.08)
    draw.rounded_rectangle(
        [inner_pad, inner_pad, w - inner_pad, w - inner_pad],
        radius=int(w * 0.20),
        outline=(180, 180, 174, 70),
        width=max(2, scale),
    )

    # Stylized book body in warm ivory (#FAF9F5)
    bx0 = int(w * 0.23)
    by0 = int(w * 0.20)
    bx1 = int(w * 0.77)
    by1 = int(w * 0.80)
    book_r = int(w * 0.06)

    # Soft shadow under book
    shadow_off = max(2, int(w * 0.02))
    draw.rounded_rectangle(
        [bx0 + shadow_off, by0 + shadow_off, bx1 + shadow_off, by1 + shadow_off],
        radius=book_r,
        fill=(34, 36, 38, 130),
    )

    # Book cover
    draw.rounded_rectangle(
        [bx0, by0, bx1, by1],
        radius=book_r,
        fill=(250, 249, 245, 255),
    )

    # Spine bar on left of book in soft warm stone
    spine_w = int((bx1 - bx0) * 0.16)
    draw.rounded_rectangle(
        [bx0, by0, bx0 + spine_w + book_r, by1],
        radius=book_r,
        fill=(226, 226, 220, 255),
    )
    draw.rectangle(
        [bx0 + spine_w, by0, bx0 + spine_w + book_r, by1],
        fill=(250, 249, 245, 255),
    )
    draw.line(
        [(bx0 + spine_w, by0 + int(w * 0.03)), (bx0 + spine_w, by1 - int(w * 0.03))],
        fill=(140, 140, 134, 170),
        width=max(2, int(w * 0.02)),
    )

    # Subtle page lines representing clean typography
    lx0 = bx0 + spine_w + int(w * 0.08)
    lx1 = bx1 - int(w * 0.09)
    line_w = max(2, int(w * 0.03))
    for idx, frac in enumerate((0.36, 0.48, 0.60)):
        ly = int(w * frac)
        end_x = lx1 if idx != 2 else lx0 + int((lx1 - lx0) * 0.65)
        draw.rounded_rectangle(
            [lx0, ly, end_x, ly + line_w],
            radius=max(1, line_w // 2),
            fill=(102, 102, 97, 210),
        )

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    out_path = Path(__file__).resolve().parent / "app.ico"
    sizes = [16, 24, 32, 48, 64, 128, 256]
    # Draw base at 256 and let Pillow write multi-resolution icon, or supply explicit images
    images = [draw_icon(s) for s in sizes]
    images[-1].save(
        out_path,
        format="ICO",
        sizes=[(s, s) for s in sizes],
        append_images=images[:-1],
    )
    print(f"Generated {out_path}")


if __name__ == "__main__":
    main()

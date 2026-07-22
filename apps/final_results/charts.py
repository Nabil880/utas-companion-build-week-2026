from __future__ import annotations

import io
from decimal import Decimal
from typing import Iterable

from PIL import Image, ImageDraw, ImageFont

_CHART_FONT_CANDIDATES: tuple[str, ...] = (
    "arial.ttf",
    "Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
)


def _load_chart_font(size: int):
    """TrueType font for chart text; Linux Docker lacks arial.ttf by default."""
    for path in _CHART_FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _pct_to_float(v: str) -> float:
    s = (v or "").strip().replace("%", "")
    try:
        return float(s)
    except Exception:
        return 0.0


def _font_line_height(font, sample: str = "Ag") -> int:
    bbox = font.getbbox(sample)
    return max(1, bbox[3] - bbox[1])


def _px_for_display_mm(*, mm: float, image_height_px: int, display_height_mm: float) -> int:
    """Map a target printed text height (mm) to PNG pixels for the chart canvas."""
    return max(10, int(round((mm / display_height_mm) * image_height_px)))


def render_grade_distribution_bar_chart_png(
    *,
    rows: list[dict],
    title: str,
    y_label: str = "% of students",
    width: int = 1100,
    height: int = 520,
    font_scale: float = 1.0,
    display_height_mm: float | None = None,
) -> bytes:
    """
    Minimal dependency bar chart renderer (Pillow only).
    Expects rows with keys: grade, percent (e.g. '12%').

    When ``display_height_mm`` is set (official SMR DOCX), font sizes are chosen for
    that printed height so Word cannot shrink labels by height-clamping a wide image.
    """
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)

    if display_height_mm:
        title_px = _px_for_display_mm(mm=7.0, image_height_px=height, display_height_mm=display_height_mm)
        label_px = _px_for_display_mm(mm=5.0, image_height_px=height, display_height_mm=display_height_mm)
        small_px = _px_for_display_mm(mm=4.5, image_height_px=height, display_height_mm=display_height_mm)
    else:
        ref = min(width, height)
        title_px = max(32, int(ref * 0.075 * font_scale))
        label_px = max(24, int(ref * 0.048 * font_scale))
        small_px = max(20, int(ref * 0.040 * font_scale))

    font_title = _load_chart_font(title_px)
    font_y_label = _load_chart_font(small_px)
    font_small = _load_chart_font(small_px)

    title_h = _font_line_height(font_title)
    y_label_h = _font_line_height(font_y_label)
    if display_height_mm:
        pad = _px_for_display_mm(mm=3.0, image_height_px=height, display_height_mm=display_height_mm)
        bottom = _px_for_display_mm(mm=14.0, image_height_px=height, display_height_mm=display_height_mm)
        left = _px_for_display_mm(mm=12.0, image_height_px=height, display_height_mm=display_height_mm)
        right = _px_for_display_mm(mm=3.0, image_height_px=height, display_height_mm=display_height_mm)
    else:
        ref = min(width, height)
        pad = max(16, int(ref * 0.02))
        bottom = max(56, int(ref * 0.12 * font_scale))
        left = max(72, int(ref * 0.10 * font_scale))
        right = max(24, int(ref * 0.03))
    top = pad + title_h + 8 + y_label_h + 14

    plot_w = width - left - right
    plot_h = height - top - bottom

    draw.text((pad, pad), title, fill=(17, 24, 39), font=font_title)
    draw.text((pad, pad + title_h + 8), y_label, fill=(75, 85, 99), font=font_y_label)

    values = [_pct_to_float(str(r.get("percent") or "0%")) for r in rows]
    max_v = max(values) if values else 0.0
    max_v = max(10.0, (int(max_v / 10) + 1) * 10.0)  # nice headroom

    small_h = _font_line_height(font_small)

    # grid + y axis labels
    for tick in range(0, int(max_v) + 1, 10):
        y = top + int(plot_h - (tick / max_v) * plot_h)
        draw.line([(left, y), (left + plot_w, y)], fill=(229, 231, 235), width=1)
        draw.text((8, y - small_h // 2), f"{tick}%", fill=(75, 85, 99), font=font_small)

    draw.line([(left, top), (left, top + plot_h)], fill=(17, 24, 39), width=2)
    draw.line([(left, top + plot_h), (left + plot_w, top + plot_h)], fill=(17, 24, 39), width=2)

    n = max(1, len(rows))
    gap = max(4, int(plot_w * 0.015 / n))
    bar_w = max(16, int((plot_w - gap * (n + 1)) / n))

    grade_px = min(label_px, max(18, int(bar_w * 0.9)))
    font_grade = _load_chart_font(grade_px)
    grade_h = _font_line_height(font_grade)

    for i, r in enumerate(rows):
        grade = str(r.get("grade") or "")
        v = _pct_to_float(str(r.get("percent") or "0%"))
        x0 = left + gap + i * (bar_w + gap)
        x1 = x0 + bar_w
        bar_h = int((v / max_v) * plot_h) if max_v else 0
        y1 = top + plot_h
        y0 = y1 - bar_h
        draw.rectangle([x0, y0, x1, y1], fill=(59, 130, 246), outline=(37, 99, 235))
        pct_text = f"{int(round(v))}%"
        pct_bbox = draw.textbbox((0, 0), pct_text, font=font_small)
        pct_w = pct_bbox[2] - pct_bbox[0]
        draw.text(
            (x0 + max(0, (bar_w - pct_w) // 2), y0 - small_h - 4),
            pct_text,
            fill=(17, 24, 39),
            font=font_small,
        )
        grade_bbox = draw.textbbox((0, 0), grade, font=font_grade)
        grade_w = grade_bbox[2] - grade_bbox[0]
        draw.text(
            (x0 + max(0, (bar_w - grade_w) // 2), y1 + 6),
            grade,
            fill=(17, 24, 39),
            font=font_grade,
        )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def stack_pngs_vertically(png_bytes: Iterable[bytes], *, gap: int = 18) -> bytes:
    imgs = [Image.open(io.BytesIO(b)).convert("RGB") for b in png_bytes if b]
    if not imgs:
        return b""
    w = max(i.width for i in imgs)
    h = sum(i.height for i in imgs) + gap * (len(imgs) - 1)
    out = Image.new("RGB", (w, h), "white")
    y = 0
    for im in imgs:
        out.paste(im, (0, y))
        y += im.height + gap
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def stack_pngs_horizontally(png_bytes: Iterable[bytes], *, gap: int = 18) -> bytes:
    """Place chart PNGs side by side (used for paired grade-distribution charts in DOCX)."""
    imgs = [Image.open(io.BytesIO(b)).convert("RGB") for b in png_bytes if b]
    if not imgs:
        return b""
    w = sum(i.width for i in imgs) + gap * (len(imgs) - 1)
    h = max(i.height for i in imgs)
    out = Image.new("RGB", (w, h), "white")
    x = 0
    for im in imgs:
        out.paste(im, (x, 0))
        x += im.width + gap
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def render_component_averages_bar_chart_png(
    *,
    rows: list[dict],
    title: str = "Component averages",
    subtitle: str = "Component average marks across entered theory and lab components.",
    width: int = 1100,
    row_height: int | None = None,
    font_scale: float = 1.0,
) -> bytes:
    """
    Horizontal bar chart for Student Marks Insights component averages (DOCX/on-page parity).

    Expects rows with keys: label, value_display, max_display, included_count, percent.
    """
    if not rows:
        return b""

    font_title = _load_chart_font(int(38 * font_scale))
    font_sub = _load_chart_font(int(24 * font_scale))
    font_label = _load_chart_font(int(28 * font_scale))
    font_small = _load_chart_font(int(24 * font_scale))

    pad = 24
    title_line = _font_line_height(font_title)
    sub_line = _font_line_height(font_sub)
    label_line = _font_line_height(font_label)
    stats_line = _font_line_height(font_small)
    track_h = max(12, int(16 * font_scale))
    gap_stats_bar = 6
    row_gap = 12

    row_block_h = label_line + 4 + stats_line + gap_stats_bar + track_h
    if row_height is not None:
        row_block_h = max(row_block_h, row_height)

    title_block = pad + title_line + 6 + sub_line + 16
    height = title_block + len(rows) * row_block_h + (len(rows) - 1) * row_gap + pad
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)

    draw.text((pad, pad), title, fill=(17, 24, 39), font=font_title)
    draw.text((pad, pad + title_line + 6), subtitle, fill=(75, 85, 99), font=font_sub)

    bar_left = pad
    bar_right = width - pad
    bar_width_px = bar_right - bar_left
    y = title_block

    for idx, row in enumerate(rows):
        label = str(row.get("label") or "")
        value_display = str(row.get("value_display") or "—")
        max_display = str(row.get("max_display") or "—")
        included = int(row.get("included_count") or 0)
        try:
            percent = int(str(row.get("percent") or "0"))
        except (TypeError, ValueError):
            percent = 0

        draw.text((bar_left, y), label, fill=(17, 24, 39), font=font_label)
        stats = f"Avg {value_display} / {max_display} · n={included}"
        stats_y = y + label_line + 4
        draw.text((bar_left, stats_y), stats, fill=(75, 85, 99), font=font_small)

        track_y = stats_y + stats_line + gap_stats_bar
        draw.rectangle(
            [(bar_left, track_y), (bar_right, track_y + track_h)],
            fill=(229, 231, 235),
            outline=(229, 231, 235),
        )
        fill_w = int((percent / 100) * bar_width_px) if bar_width_px else 0
        if fill_w > 0:
            draw.rectangle(
                [(bar_left, track_y), (bar_left + fill_w, track_y + track_h)],
                fill=(59, 130, 246),
            )

        y += row_block_h + (row_gap if idx < len(rows) - 1 else 0)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()

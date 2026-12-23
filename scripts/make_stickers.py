import argparse
import math
import os
import sys
from collections import deque

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

try:
    from rembg import remove

    REMBG_AVAILABLE = True
except ImportError:
    REMBG_AVAILABLE = False


def determine_layout(img_width, img_height):
    ratio = img_width / img_height
    if 0.9 < ratio < 1.1:
        return 3, 3
    if 0.6 < ratio < 0.75:
        return 3, 2
    if 1.3 < ratio < 1.6:
        return 2, 3
    if 0.7 < ratio < 0.8:
        return 4, 3
    if 1.25 < ratio < 1.4:
        return 3, 4

    print(f"Warning: Cannot auto-detect layout for ratio {ratio:.2f}. Defaulting to 3x3.")
    return 3, 3


def parse_layout(layout_str, width, height):
    if not layout_str:
        return determine_layout(width, height)
    try:
        rows, cols = map(int, layout_str.lower().split("x"))
    except ValueError:
        print("Error: Layout must be in format ROWSxCOLS (e.g., 3x3 or 4x3)")
        sys.exit(1)
    if rows <= 0 or cols <= 0:
        print("Error: Layout rows and cols must be positive")
        sys.exit(1)
    return rows, cols


def foreground_mask(arr):
    """Detect non-background pixels for dark-board sticker sheets.

    This is intentionally conservative: find visible colored/bright pixels first,
    then fill enclosed dark holes so black hair inside a white sticker outline is kept.
    """
    lum = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
    sat = arr.max(axis=2) - arr.min(axis=2)

    # Dark hair and black text outlines can be darker than the board background.
    # Estimate that background from the image border, then keep pixels that differ
    # enough from it even when they are not bright or saturated.
    border = np.concatenate([arr[0, :, :], arr[-1, :, :], arr[:, 0, :], arr[:, -1, :]], axis=0)
    bg = np.median(border.astype(np.float32), axis=0)
    color_delta = np.linalg.norm(arr.astype(np.float32) - bg, axis=2)

    if bg[1] > bg[0] * 1.25 and bg[1] > bg[2] * 1.25:
        return color_delta > 42

    return (lum > 56) | (arr.max(axis=2) > 90) | ((sat > 30) & (lum > 40)) | (color_delta > 34)


def fill_holes(mask):
    h, w = mask.shape
    inv = ~mask
    seen = np.zeros((h, w), dtype=bool)
    q = deque()

    def add(x, y):
        if 0 <= x < w and 0 <= y < h and inv[y, x] and not seen[y, x]:
            seen[y, x] = True
            q.append((x, y))

    for x in range(w):
        add(x, 0)
        add(x, h - 1)
    for y in range(h):
        add(0, y)
        add(w - 1, y)

    while q:
        x, y = q.popleft()
        add(x + 1, y)
        add(x - 1, y)
        add(x, y + 1)
        add(x, y - 1)

    return mask | (inv & ~seen)


def remove_tiny_components(mask, min_area=18):
    h, w = mask.shape
    seen = np.zeros((h, w), dtype=bool)
    keep = np.zeros((h, w), dtype=bool)
    q = deque()
    neighbors = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]

    for sy in range(h):
        for sx in np.flatnonzero(mask[sy] & ~seen[sy]):
            if seen[sy, sx]:
                continue
            pts = []
            seen[sy, sx] = True
            q.append((int(sx), int(sy)))
            while q:
                x, y = q.popleft()
                pts.append((x, y))
                for dx, dy in neighbors:
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and 0 <= ny < h and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((nx, ny))
            if len(pts) >= min_area:
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                keep[ys, xs] = True
    return keep


def component_slot_masks(img, rows, cols):
    """Assign connected foreground objects to nearest sticker slot.

    Average grid cutting fails when a design sheet is visually arranged as a grid
    but objects spill across nominal row/column boundaries. This keeps each
    connected visual component whole and assigns it by centroid.
    """
    arr = np.array(img.convert("RGB"))
    h, w = arr.shape[:2]
    fg = foreground_mask(arr)
    visited = np.zeros((h, w), dtype=bool)
    slots = [np.zeros((h, w), dtype=bool) for _ in range(rows * cols)]
    centers = [((c + 0.5) * w / cols, (r + 0.5) * h / rows) for r in range(rows) for c in range(cols)]
    neighbors = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]

    for sy in range(h):
        for sx in np.flatnonzero(fg[sy] & ~visited[sy]):
            if visited[sy, sx]:
                continue
            q = deque([(int(sx), int(sy))])
            visited[sy, sx] = True
            pts = []
            while q:
                x, y = q.popleft()
                pts.append((x, y))
                for dx, dy in neighbors:
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and 0 <= ny < h and fg[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        q.append((nx, ny))
            if len(pts) < 10:
                continue
            xs = np.array([p[0] for p in pts])
            ys = np.array([p[1] for p in pts])
            cx = float(xs.mean())
            cy = float(ys.mean())
            slot = int(
                np.argmin([((cx - xc) / (w / cols)) ** 2 + ((cy - yc) / (h / rows)) ** 2 for xc, yc in centers])
            )
            slots[slot][ys, xs] = True

    final = []
    for mask in slots:
        closed = np.array(Image.fromarray((mask * 255).astype("uint8"), "L").filter(ImageFilter.MaxFilter(3))) > 0
        filled = fill_holes(closed)
        contracted = np.array(Image.fromarray((filled * 255).astype("uint8"), "L").filter(ImageFilter.MinFilter(3))) > 0
        final.append(remove_tiny_components(contracted, 18))
    return final


def crop_with_alpha(img, mask, padding, canvas_size=240, content_size=224):
    width, height = img.size
    ys, xs = np.where(mask)
    if len(xs) == 0:
        crop = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
        return crop

    x0 = max(0, int(xs.min()) - padding)
    y0 = max(0, int(ys.min()) - padding)
    x1 = min(width, int(xs.max()) + 1 + padding)
    y1 = min(height, int(ys.max()) + 1 + padding)

    crop = img.crop((x0, y0, x1, y1))
    crop_mask = mask[y0:y1, x0:x1]
    alpha = Image.fromarray((crop_mask * 255).astype("uint8"), "L").filter(ImageFilter.GaussianBlur(0.25))
    crop.putalpha(alpha)

    cw, ch = crop.size
    scale = min(content_size / cw, content_size / ch)
    nw = max(1, round(cw * scale))
    nh = max(1, round(ch * scale))
    resized = crop.resize((nw, nh), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    canvas.alpha_composite(resized, ((canvas_size - nw) // 2, (canvas_size - nh) // 2))
    return canvas


def make_checker_preview(stickers, rows, cols, output_path):
    sheet = Image.new("RGB", (cols * 240, rows * 240), "white")
    for i, sticker in enumerate(stickers):
        bg = Image.new("RGBA", (240, 240), (230, 230, 230, 255))
        draw = ImageDraw.Draw(bg)
        for y in range(0, 240, 20):
            for x in range(0, 240, 20):
                if (x // 20 + y // 20) % 2 == 0:
                    draw.rectangle([x, y, x + 19, y + 19], fill=(200, 200, 200, 255))
        bg.alpha_composite(sticker.convert("RGBA"))
        sheet.paste(bg.convert("RGB"), ((i % cols) * 240, (i // cols) * 240))
    sheet.save(output_path, quality=92)


def trim_transparent(img):
    bbox = img.getbbox()
    return img.crop(bbox) if bbox else img


def parse_banner_items(items_str, total):
    if not items_str:
        candidates = [1, max(1, total // 2), total]
    else:
        try:
            candidates = [int(item.strip()) for item in items_str.split(",") if item.strip()]
        except ValueError:
            print("Warning: --banner-items must be comma-separated indexes, e.g. 1,5,10. Using defaults.")
            candidates = [1, max(1, total // 2), total]

    result = []
    for idx in candidates:
        if 1 <= idx <= total and idx not in result:
            result.append(idx)
    return result[:4] or [1]


def paste_banner_sticker(canvas, sticker, center, target_height, angle=0):
    sticker = trim_transparent(sticker.convert("RGBA"))
    if sticker.width == 0 or sticker.height == 0:
        return

    scale = target_height / sticker.height
    new_size = (max(1, round(sticker.width * scale)), max(1, round(sticker.height * scale)))
    sticker = sticker.resize(new_size, Image.Resampling.LANCZOS)
    if angle:
        sticker = sticker.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)

    alpha = sticker.getchannel("A")
    # Restrained official-example style: a white rim plus thin dark keyline, not a busy drop shadow.
    white_rim = alpha.filter(ImageFilter.MaxFilter(13))
    dark_keyline = alpha.filter(ImageFilter.MaxFilter(19))
    outline_arr = np.zeros((sticker.height, sticker.width, 4), dtype=np.uint8)
    white_arr = np.array(white_rim)
    dark_arr = np.array(dark_keyline)
    alpha_arr = np.array(alpha)
    outline_arr[(dark_arr > 8) & (white_arr < 245)] = [24, 24, 22, 220]
    outline_arr[(white_arr > 8) & (alpha_arr < 8)] = [248, 248, 242, 255]
    outline = Image.fromarray(outline_arr, "RGBA")

    x = int(center[0] - sticker.width / 2)
    y = int(center[1] - sticker.height / 2)
    soft = Image.new("RGBA", sticker.size, (0, 0, 0, 28))
    soft.putalpha(alpha.filter(ImageFilter.GaussianBlur(5)))
    canvas.alpha_composite(soft, (x + 5, y + 7))
    canvas.alpha_composite(outline, (x, y))
    canvas.alpha_composite(sticker, (x, y))


def make_chat_icon_candidate(stickers, output_dir, item_index=None):
    """Create the single WeChat chat-page icon candidate.

    This is not the per-sticker icon folder. The chat-page icon appears very
    small on phone, so it must be an uncluttered face/upper-body crop with no
    text or decorative stickers.
    """
    total = len(stickers)
    idx = item_index if item_index and 1 <= item_index <= total else total
    subject = keep_largest_alpha_components(stickers[idx - 1].convert("RGBA"), max_components=1, min_area=120)
    bbox = subject.getbbox()
    if not bbox:
        icon = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
    else:
        x0, y0, x1, y1 = bbox
        w = x1 - x0
        h = y1 - y0
        cx = (x0 + x1) / 2 + w * 0.03
        crop_w = w * 0.58
        crop_h = h * 0.56
        cy = y0 + h * 0.31
        x0 = max(0, int(cx - crop_w / 2))
        x1 = min(subject.width, int(cx + crop_w / 2))
        y0 = max(0, int(cy - crop_h / 2))
        y1 = min(subject.height, int(cy + crop_h / 2))
        crop = trim_transparent(subject.crop((x0, y0, x1, y1)))
        scale = min(47 / crop.width, 47 / crop.height)
        resized = crop.resize(
            (max(1, round(crop.width * scale)), max(1, round(crop.height * scale))),
            Image.Resampling.LANCZOS,
        )
        alpha = resized.getchannel("A")
        rim = alpha.filter(ImageFilter.MaxFilter(3))
        outline_arr = np.zeros((resized.height, resized.width, 4), dtype=np.uint8)
        outline_arr[(np.array(rim) > 8) & (np.array(alpha) < 8)] = [255, 255, 255, 255]
        icon = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
        ox = (50 - resized.width) // 2
        oy = (50 - resized.height) // 2
        icon.alpha_composite(Image.fromarray(outline_arr, "RGBA"), (ox, oy))
        icon.alpha_composite(resized, (ox, oy))

    path = os.path.join(output_dir, "chat_icon_candidate.png")
    icon.save(path, "PNG")
    return path


def clean_banner_subject(sticker):
    sticker = keep_largest_alpha_components(sticker.convert("RGBA"), max_components=1, min_area=300)
    if not REMBG_AVAILABLE:
        return sticker
    try:
        cleaned = remove(
            sticker.convert("RGBA"),
            alpha_matting=True,
            alpha_matting_foreground_threshold=240,
            alpha_matting_background_threshold=10,
            alpha_matting_erode_size=10,
        )
        return keep_largest_alpha_components(cleaned.convert("RGBA"), max_components=1, min_area=300)
    except Exception as e:
        print(f"Warning: Failed to clean banner subject with rembg: {e}")
        return sticker


def keep_largest_alpha_components(img, max_components=1, min_area=300):
    arr = np.array(img.convert("RGBA"))
    alpha_mask = arr[:, :, 3] > 8
    h, w = alpha_mask.shape
    seen = np.zeros((h, w), dtype=bool)
    components = []
    q = deque()
    neighbors = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]

    for sy in range(h):
        for sx in np.flatnonzero(alpha_mask[sy] & ~seen[sy]):
            if seen[sy, sx]:
                continue
            pts = []
            seen[sy, sx] = True
            q.append((int(sx), int(sy)))
            while q:
                x, y = q.popleft()
                pts.append((x, y))
                for dx, dy in neighbors:
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and 0 <= ny < h and alpha_mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((nx, ny))
            if len(pts) >= min_area:
                components.append(pts)

    components.sort(key=len, reverse=True)
    keep = np.zeros((h, w), dtype=bool)
    for pts in components[:max_components]:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        keep[ys, xs] = True
    arr[:, :, 3] = np.where(keep, arr[:, :, 3], 0).astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


def make_detail_banner(stickers, output_dir, items_str=None, clean_subjects=True):
    """Create a required WeChat detail-page banner.

    This is a deterministic compliance baseline. Agents should still visually
    review it because fully automatic text detection is unreliable.
    """
    width, height = 750, 400
    banner = Image.new("RGB", (width, height), (207, 207, 203))
    arr = np.array(banner).astype(np.float32)
    rng = np.random.default_rng(21)
    arr += rng.normal(0, 1.6, arr.shape)
    banner = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")
    canvas = banner.convert("RGBA")
    draw = ImageDraw.Draw(canvas)

    draw.rounded_rectangle((80, 86, 670, 318), radius=30, fill=(221, 216, 202, 105))
    for y, x0, x1, line_width in [
        (126, 430, 705, 4),
        (152, 470, 725, 5),
        (184, 410, 690, 4),
        (222, 448, 716, 5),
        (258, 390, 664, 4),
        (118, 62, 190, 3),
        (148, 38, 220, 3),
        (214, 42, 205, 3),
    ]:
        draw.line((x0, y, x1, y), fill=(28, 28, 26, 220), width=line_width)

    # One small story prop is enough; avoid stock-like background decoration.
    draw.polygon([(346, 205), (420, 178), (455, 248), (380, 278)], fill=(191, 139, 77), outline=(22, 22, 20))
    draw.line((384, 191, 420, 260), fill=(22, 22, 20), width=3)
    draw.line((365, 236, 438, 207), fill=(22, 22, 20), width=3)

    selected = parse_banner_items(items_str, len(stickers))
    if len(selected) == 1:
        centers = [(375, 226)]
        heights = [230]
        angles = [0]
    elif len(selected) == 2:
        centers = [(285, 230), (480, 238)]
        heights = [220, 210]
        angles = [-2, 2]
    elif len(selected) == 3:
        centers = [(185, 238), (365, 220), (545, 240)]
        heights = [205, 230, 210]
        angles = [-4, 0, -2]
    else:
        centers = [(145, 240), (305, 222), (475, 238), (625, 242)]
        heights = [190, 220, 200, 185]
        angles = [-4, 0, -2, 3]

    for idx, center, sticker_height, angle in zip(selected, centers, heights, angles):
        sticker = stickers[idx - 1]
        if clean_subjects:
            sticker = clean_banner_subject(sticker)
        paste_banner_sticker(canvas, sticker, center, sticker_height, angle)

    final = canvas.convert("RGB")
    png_path = os.path.join(output_dir, "detail_banner.png")
    jpg_path = os.path.join(output_dir, "detail_banner.jpg")
    final.save(png_path, "PNG")
    final.save(jpg_path, "JPEG", quality=95, subsampling=1)
    return png_path, jpg_path


def parse_item_list(items_str, total, defaults):
    raw = items_str or ",".join(str(item) for item in defaults)
    try:
        items = [int(item.strip()) for item in raw.split(",") if item.strip()]
    except ValueError:
        print(f"Warning: Invalid item list '{raw}'. Using defaults.")
        items = defaults

    result = []
    for idx in items:
        if 1 <= idx <= total and idx not in result:
            result.append(idx)
    return result or [total]


def make_soft_stage(width, height, seed=1):
    top = (229, 226, 216)
    mid = (210, 216, 204)
    bottom = (232, 205, 174)
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)
    for y in range(height):
        t = y / max(1, height - 1)
        if t < 0.62:
            k = t / 0.62
            color = tuple(int(top[i] + (mid[i] - top[i]) * k) for i in range(3))
        else:
            k = (t - 0.62) / 0.38
            color = tuple(int(mid[i] + (bottom[i] - mid[i]) * k) for i in range(3))
        draw.line((0, y, width, y), fill=color)

    arr = np.array(img).astype(np.float32)
    rng = np.random.default_rng(seed)
    arr += rng.normal(0, 1.5, arr.shape)
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").filter(ImageFilter.SMOOTH)
    canvas = img.convert("RGBA")
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((55, 60, width - 55, height - 62), radius=36, fill=(246, 239, 220, 125))
    draw.rounded_rectangle((86, 92, width - 86, height - 94), radius=28, outline=(255, 255, 246, 82), width=2)
    draw.ellipse((-120, int(height * 0.58), 330, height + 170), fill=(138, 190, 158, 120))
    draw.ellipse((width - 310, int(height * 0.55), width + 130, height + 150), fill=(116, 174, 158, 105))
    return canvas


def paste_composed_sticker(canvas, sticker, center, target_height, angle=0):
    sticker = trim_transparent(sticker.convert("RGBA"))
    if not sticker.getbbox():
        return

    rgb = sticker.convert("RGB")
    rgb = ImageEnhance.Contrast(rgb).enhance(1.04)
    rgb = ImageEnhance.Color(rgb).enhance(1.02)
    sticker = Image.merge("RGBA", (*rgb.split(), sticker.getchannel("A")))
    scale = target_height / sticker.height
    sticker = sticker.resize(
        (max(1, round(sticker.width * scale)), max(1, round(sticker.height * scale))),
        Image.Resampling.LANCZOS,
    )
    if angle:
        sticker = sticker.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)

    alpha = sticker.getchannel("A")
    rim = alpha.filter(ImageFilter.MaxFilter(15))
    edge = alpha.filter(ImageFilter.MaxFilter(21))
    outline_arr = np.zeros((sticker.height, sticker.width, 4), dtype=np.uint8)
    alpha_arr = np.array(alpha)
    rim_arr = np.array(rim)
    edge_arr = np.array(edge)
    outline_arr[(edge_arr > 8) & (rim_arr < 245)] = [26, 26, 24, 210]
    outline_arr[(rim_arr > 8) & (alpha_arr < 8)] = [250, 250, 244, 255]
    outline = Image.fromarray(outline_arr, "RGBA")

    x = int(center[0] - sticker.width / 2)
    y = int(center[1] - sticker.height / 2)
    shadow = Image.new("RGBA", sticker.size, (0, 0, 0, 34))
    shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(5)))
    canvas.alpha_composite(shadow, (x + 5, y + 8))
    canvas.alpha_composite(outline, (x, y))
    canvas.alpha_composite(sticker, (x, y))


def add_story_lines(canvas, width, height, density="medium"):
    draw = ImageDraw.Draw(canvas)
    lines = [
        (0.12, 0.24, 0.34, 0.24, 3),
        (0.66, 0.22, 0.92, 0.22, 4),
        (0.70, 0.30, 0.95, 0.30, 4),
        (0.10, 0.70, 0.28, 0.70, 3),
        (0.68, 0.74, 0.90, 0.74, 4),
    ]
    if density == "low":
        lines = lines[:3]
    for x0, y0, x1, y1, line_width in lines:
        draw.line((x0 * width, y0 * height, x1 * width, y1 * height), fill=(31, 31, 29, 190), width=line_width)


def make_appreciation_images(stickers, output_dir, guide_items=None, thanks_items=None):
    """Create WeChat appreciation guide and thanks images.

    Specs:
    - appreciation_guide.jpg: 750x560 JPG
    - appreciation_thanks.jpg: 750x750 JPG
    """
    total = len(stickers)
    guide_idxs = parse_item_list(guide_items, total, [max(1, total - 11), max(1, total - 2), max(1, total - 1)])
    thanks_idxs = parse_item_list(thanks_items, total, [total, max(1, total - 12), max(1, total - 7)])

    guide = make_soft_stage(750, 560, seed=31)
    add_story_lines(guide, 750, 560, "medium")
    guide_draw = ImageDraw.Draw(guide)
    for x, y, r, color in [(620, 118, 12, (255, 224, 96, 210)), (138, 130, 9, (255, 224, 96, 210))]:
        points = []
        for i in range(10):
            angle = -math.pi / 2 + i * math.pi / 5
            radius = r if i % 2 == 0 else r * 0.45
            points.append((x + math.cos(angle) * radius, y + math.sin(angle) * radius))
        guide_draw.polygon(points, fill=color, outline=(255, 255, 246, 230))

    guide_layout = [((175, 328), 255, -4), ((388, 300), 295, 0), ((592, 332), 255, 4)]
    for idx, (center, height, angle) in zip(guide_idxs[:3], guide_layout):
        paste_composed_sticker(guide, stickers[idx - 1], center, height, angle)

    thanks = make_soft_stage(750, 750, seed=41)
    add_story_lines(thanks, 750, 750, "low")
    thanks_draw = ImageDraw.Draw(thanks)
    thanks_draw.rounded_rectangle((125, 520, 625, 650), radius=34, fill=(235, 178, 128, 72))
    thanks_layout = [((375, 368), 365, 0), ((168, 480), 205, -7), ((602, 478), 205, 7)]
    for idx, (center, height, angle) in zip(thanks_idxs[:3], thanks_layout):
        paste_composed_sticker(thanks, stickers[idx - 1], center, height, angle)

    guide_path = os.path.join(output_dir, "appreciation_guide.jpg")
    thanks_path = os.path.join(output_dir, "appreciation_thanks.jpg")
    guide.convert("RGB").save(guide_path, "JPEG", quality=94, subsampling=1)
    thanks.convert("RGB").save(thanks_path, "JPEG", quality=94, subsampling=1)
    return guide_path, thanks_path


def parse_labels(labels_str, total):
    if not labels_str:
        return ["[请输入表情含义]"] * total
    labels = [item.strip() for item in labels_str.split(",")]
    if len(labels) != total:
        print(f"Warning: labels count {len(labels)} != sticker count {total}; missing labels will use placeholder.")
    return [(labels[i] if i < len(labels) and labels[i] else "[请输入表情含义]") for i in range(total)]


def write_album_info(output_dir):
    info_content = """=== 微信表情专辑信息模板 ===
【表情名称】 (必填, 不超8个汉字, 无标点): 
【表情介绍】 (必填, 不超80个汉字): 
【一句话简介】 (必填, 不超11个汉字, 无标点): 

=== 图片素材要求 ===
1. [头像/封面图] (240x240, PNG, 透明背景): 已自动生成候选图 cover_candidate.png (取自第1张)
2. [聊天页图标] (50x50, PNG, 透明背景): 已自动生成候选图 chat_icon_candidate.png (取自第1张)
3. [详情页横幅] (750x400, JPG/PNG, 非透明背景): 建议保存为 detail_banner.png 或 detail_banner.jpg
4. [赞赏引导图] (750x560, JPG): appreciation_guide.jpg
5. [赞赏致谢图] (750x750, JPG): appreciation_thanks.jpg

=== 详情页横幅经验 ===
- 避免文字信息，避免透明背景，避免白底。
- 高级感来自动作叙事和克制，不来自堆可爱素材。
- 官方示例的有效逻辑：低饱和背景、少量角色、明确动作线、强故事点、少量高记忆度道具。
- 若使用真人/宝宝照片，尽量减少背景图标和装饰，让人物情绪差异承担表达。
- 聊天页图标很小，必须去掉文字和装饰，只保留清晰头脸/上半身。
- 赞赏图可以保留与表情相关的文字和动作，但不要加入金币、二维码、按钮等无关内容。
"""
    with open(os.path.join(output_dir, "info.txt"), "w", encoding="utf-8") as f:
        f.write(info_content)


def process_image(
    image_path,
    layout_str,
    output_dir,
    remove_bg=False,
    smart_crop=False,
    padding=10,
    labels_str=None,
    preview=True,
    make_banner=True,
    banner_items=None,
    chat_icon_item=None,
    make_appreciation=True,
    appreciation_guide_items=None,
    appreciation_thanks_items=None,
):
    if not os.path.exists(image_path):
        print(f"Error: File not found: {image_path}")
        sys.exit(1)

    try:
        img = Image.open(image_path).convert("RGBA")
    except Exception as e:
        print(f"Error opening image: {e}")
        sys.exit(1)

    width, height = img.size
    rows, cols = parse_layout(layout_str, width, height)
    total = rows * cols
    labels = parse_labels(labels_str, total)

    print(f"Image Size: {width}x{height}")
    print(f"Layout: {rows} rows x {cols} cols (Total {total})")
    if smart_crop:
        print("Smart crop enabled: connected components will be assigned to sticker slots.")
    if remove_bg:
        if not REMBG_AVAILABLE:
            print("Error: 'rembg' module not found. Please install it: pip install rembg")
            sys.exit(1)
        print("AI background removal enabled. Use with caution: it may remove text/decorations.")

    main_dir = os.path.join(output_dir, "main")
    icon_dir = os.path.join(output_dir, "icon")
    os.makedirs(main_dir, exist_ok=True)
    os.makedirs(icon_dir, exist_ok=True)

    stickers = []
    if smart_crop:
        masks = component_slot_masks(img, rows, cols)
        for idx, mask in enumerate(masks, start=1):
            sticker = crop_with_alpha(img.copy(), mask, padding=padding)
            if remove_bg:
                sticker = remove(sticker, alpha_matting=True)
            stickers.append(sticker)
            print(f"Processed {idx}/{total}...")
    else:
        cell_width = width / cols
        cell_height = height / rows
        for r in range(rows):
            for c in range(cols):
                idx = r * cols + c + 1
                box = (c * cell_width, r * cell_height, (c + 1) * cell_width, (r + 1) * cell_height)
                cell = img.crop(box)
                if remove_bg:
                    try:
                        cell = remove(
                            cell,
                            alpha_matting=True,
                            alpha_matting_foreground_threshold=240,
                            alpha_matting_background_threshold=10,
                            alpha_matting_erode_size=10,
                        )
                    except Exception as e:
                        print(f"Warning: Failed to remove bg for item {idx}: {e}")
                sticker = cell.resize((240, 240), Image.Resampling.LANCZOS)
                stickers.append(sticker)
                if idx % 3 == 0 or idx == total:
                    print(f"Processed {idx}/{total}...")

    for idx, sticker in enumerate(stickers, start=1):
        sticker.save(os.path.join(main_dir, f"{idx:02d}.png"), "PNG")
        icon = sticker.resize((50, 50), Image.Resampling.LANCZOS)
        icon.save(os.path.join(icon_dir, f"{idx:02d}.png"), "PNG")
        if idx == 1:
            sticker.save(os.path.join(output_dir, "cover_candidate.png"), "PNG")
    chat_icon_path = make_chat_icon_candidate(stickers, output_dir, chat_icon_item)

    with open(os.path.join(output_dir, "meta.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(f"{idx:02d}.png\t{label}" for idx, label in enumerate(labels, start=1)))

    write_album_info(output_dir)
    if preview:
        make_checker_preview(stickers, rows, cols, os.path.join(output_dir, "preview_checkerboard.jpg"))
    banner_paths = None
    if make_banner:
        banner_paths = make_detail_banner(stickers, output_dir, banner_items)
    appreciation_paths = None
    if make_appreciation:
        appreciation_paths = make_appreciation_images(
            stickers,
            output_dir,
            guide_items=appreciation_guide_items,
            thanks_items=appreciation_thanks_items,
        )

    print(f"Success! Generated {total} items.")
    print(f"  - Main Stickers (240x240): {main_dir}")
    print(f"  - Chat Icons (50x50):      {icon_dir}")
    print(f"  - Chat Icon Candidate:     {chat_icon_path}")
    print(f"  - Meta Info (Meanings):    {os.path.join(output_dir, 'meta.txt')}")
    print(f"  - Album Info Template:     {os.path.join(output_dir, 'info.txt')}")
    if preview:
        print(f"  - Preview:                 {os.path.join(output_dir, 'preview_checkerboard.jpg')}")
    if banner_paths:
        print(f"  - Detail Banner PNG:       {banner_paths[0]}")
        print(f"  - Detail Banner JPG:       {banner_paths[1]}")
    if appreciation_paths:
        print(f"  - Appreciation Guide:      {appreciation_paths[0]}")
        print(f"  - Appreciation Thanks:     {appreciation_paths[1]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="WeChat Sticker Slicer")
    parser.add_argument("image", help="Path to the source grid image")
    parser.add_argument("--layout", help="Grid layout, e.g., '3x3' or '4x3'. If ignored, auto-detects.")
    parser.add_argument("--output", default="sticker_output", help="Output directory path")
    parser.add_argument("--remove-bg", action="store_true", help="Automatically remove background using rembg")
    parser.add_argument(
        "--smart-crop",
        action="store_true",
        help="Use component-aware crop for uneven visual grids and dark-background sticker sheets",
    )
    parser.add_argument("--padding", type=int, default=10, help="Padding in source pixels for --smart-crop")
    parser.add_argument("--labels", help="Comma-separated labels for meta.txt, in output order")
    parser.add_argument("--no-preview", action="store_true", help="Skip preview_checkerboard.jpg generation")
    parser.add_argument("--no-banner", action="store_true", help="Skip detail_banner.png/jpg generation")
    parser.add_argument("--banner-items", help="Comma-separated sticker indexes to use in detail banner, e.g. 1,5,10")
    parser.add_argument("--chat-icon-item", type=int, help="Sticker index to use for chat_icon_candidate.png; defaults to last")
    parser.add_argument("--no-appreciation", action="store_true", help="Skip appreciation_guide.jpg and appreciation_thanks.jpg")
    parser.add_argument("--appreciation-guide-items", help="Comma-separated sticker indexes for appreciation_guide.jpg")
    parser.add_argument("--appreciation-thanks-items", help="Comma-separated sticker indexes for appreciation_thanks.jpg")

    args = parser.parse_args()
    process_image(
        args.image,
        args.layout,
        args.output,
        remove_bg=args.remove_bg,
        smart_crop=args.smart_crop,
        padding=args.padding,
        labels_str=args.labels,
        preview=not args.no_preview,
        make_banner=not args.no_banner,
        banner_items=args.banner_items,
        chat_icon_item=args.chat_icon_item,
        make_appreciation=not args.no_appreciation,
        appreciation_guide_items=args.appreciation_guide_items,
        appreciation_thanks_items=args.appreciation_thanks_items,
    )

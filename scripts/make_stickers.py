import argparse
import os
import sys
from collections import deque

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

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
    return (lum > 56) | (arr.max(axis=2) > 90) | ((sat > 30) & (lum > 40))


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

=== 详情页横幅经验 ===
- 避免文字信息，避免透明背景，避免白底。
- 高级感来自动作叙事和克制，不来自堆可爱素材。
- 官方示例的有效逻辑：低饱和背景、少量角色、明确动作线、强故事点、少量高记忆度道具。
- 若使用真人/宝宝照片，尽量减少背景图标和装饰，让人物情绪差异承担表达。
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
            icon.save(os.path.join(output_dir, "chat_icon_candidate.png"), "PNG")

    with open(os.path.join(output_dir, "meta.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(f"{idx:02d}.png\t{label}" for idx, label in enumerate(labels, start=1)))

    write_album_info(output_dir)
    if preview:
        make_checker_preview(stickers, rows, cols, os.path.join(output_dir, "preview_checkerboard.jpg"))
    banner_paths = None
    if make_banner:
        banner_paths = make_detail_banner(stickers, output_dir, banner_items)

    print(f"Success! Generated {total} items.")
    print(f"  - Main Stickers (240x240): {main_dir}")
    print(f"  - Chat Icons (50x50):      {icon_dir}")
    print(f"  - Meta Info (Meanings):    {os.path.join(output_dir, 'meta.txt')}")
    print(f"  - Album Info Template:     {os.path.join(output_dir, 'info.txt')}")
    if preview:
        print(f"  - Preview:                 {os.path.join(output_dir, 'preview_checkerboard.jpg')}")
    if banner_paths:
        print(f"  - Detail Banner PNG:       {banner_paths[0]}")
        print(f"  - Detail Banner JPG:       {banner_paths[1]}")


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
    )

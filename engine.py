"""
GPS Stamp Date Changer Pro - Recognition & High-Fidelity Editing Engine
Preserves 100% of the original photo scene, coordinates, address, map preview,
and updates only the visible weekday and calendar date in the GPS overlay.
"""

import os
import re
import difflib
import cv2
import numpy as np
from datetime import datetime, timedelta
from typing import Tuple, Dict, Any, Optional
from PIL import Image, ImageFont, ImageDraw, ImageFile

ImageFile.LOAD_TRUNCATED_IMAGES = True

DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
DAY_ABBRS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
ABBR_TO_FULL = dict(zip([d.lower() for d in DAY_ABBRS], DAYS))
FONT_DIR = "C:/Windows/Fonts" if os.path.exists("C:/Windows/Fonts") else "/usr/share/fonts"

# Try importing RapidOCR
try:
    from rapidocr_onnxruntime import RapidOCR
    RAPID_OCR = RapidOCR()
    HAS_RAPID_OCR = True
except Exception:
    RAPID_OCR = None
    HAS_RAPID_OCR = False

# Try importing pytesseract
try:
    import pytesseract
    # Check common Windows paths for Tesseract binary if not on PATH
    for t_path in [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe")
    ]:
        if os.path.exists(t_path):
            pytesseract.pytesseract.tesseract_cmd = t_path
            break
    HAS_PYTESSERACT = True
except Exception:
    HAS_PYTESSERACT = False


def _fuzzy_match_weekday(prefix: str) -> Tuple[Optional[str], str]:
    """
    Matches exact or OCR-corrupted weekday names before the date token
    (e.g. 'Suncay' -> ('Sunday', 'full'), '5at' -> ('Saturday', 'abbr')).
    """
    cleaned = re.sub(r'[^a-zA-Z0-9]', '', prefix).lower()
    if not cleaned:
        return None, 'none'

    trans = str.maketrans({'5': 's', '0': 'o', '1': 'l', '3': 'e', '6': 'g', '8': 'b'})
    norm = cleaned.translate(trans)

    if len(norm) >= 4:
        best_day, best_ratio = None, 0.0
        for d in DAYS:
            ratio = difflib.SequenceMatcher(None, norm, d.lower()).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_day = d
        if best_ratio >= 0.58:
            return best_day, 'full'
        # Structural guard: 5+ letters before DD/MM/YYYY in GPS stamp is always a full weekday
        if len(norm) >= 5:
            return 'Monday', 'full'

    if len(norm) == 3:
        best_abbr, best_ratio = None, 0.0
        for abbr in DAY_ABBRS:
            ratio = difflib.SequenceMatcher(None, norm, abbr.lower()).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_abbr = abbr
        if best_ratio >= 0.65 and best_abbr:
            return ABBR_TO_FULL[best_abbr.lower()], 'abbr'

    return None, 'none'


def parse_stamp_text(raw_text: str) -> Dict[str, Any]:
    """
    Parses weekday style (full vs 3-letter abbreviation vs none), date separator,
    time (preserving original hour zero-padding and AM/PM vs 24h), and timezone
    (only if actually present in the original stamp).
    """
    m_date = re.search(r'(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})', raw_text)
    ext_date = m_date.group(1) if m_date else None
    date_sep = '-' if (ext_date and '-' in ext_date) else '/'
    prefix = raw_text[:m_date.start()] if m_date else ""
    remainder = (raw_text[:m_date.start()] + ' ' + raw_text[m_date.end():]) if m_date else raw_text

    detected_day = None
    weekday_format = 'none'
    for day in DAYS:
        if re.search(r'\b' + day + r'\b', remainder, re.IGNORECASE):
            detected_day = day
            weekday_format = 'full'
            break
    if not detected_day:
        for abbr in DAY_ABBRS:
            if re.search(r'\b' + abbr + r'(?=[\s,.\d]|$)', remainder, re.IGNORECASE):
                detected_day = ABBR_TO_FULL[abbr.lower()]
                weekday_format = 'abbr'
                break
    if not detected_day and prefix:
        detected_day, weekday_format = _fuzzy_match_weekday(prefix)

    m_time = re.search(r'(?<!\d)(\d{1,2})[:.](\d{2})(?::(\d{2}))?\s*(AM|PM)?', remainder, re.IGNORECASE)
    if m_time:
        hh_raw = m_time.group(1)
        mm = m_time.group(2)
        ss = m_time.group(3)
        ampm = m_time.group(4).upper() if m_time.group(4) else ''
        if not ampm:
            m_ap = re.search(r'(?:^|[\s\d])(AM|PM)\b', remainder, re.IGNORECASE)
            if m_ap:
                ampm = m_ap.group(1).upper()
        time_str = f"{hh_raw}:{mm}" + (f":{ss}" if ss else "") + (f" {ampm}" if ampm else "")
    else:
        time_str = "12:00 PM"

    tz_str = ""
    tz_prefix_pat = r'(?:^|[^a-zA-Z]|(?<=AM)|(?<=PM))'
    m_tz_full = re.search(tz_prefix_pat + r'(GMT|UTC)\s*([+-]\s*\d{1,2}:\d{2})', remainder, re.IGNORECASE)
    if m_tz_full:
        offset = m_tz_full.group(2).replace(' ', '')
        tz_str = f"{m_tz_full.group(1).upper()} {offset}"
    else:
        m_off = re.search(r'([+-]\s*\d{1,2}:\d{2})', remainder)
        if m_off:
            offset = m_off.group(1).replace(' ', '')
            tz_str = f"GMT {offset}"
        else:
            m_tz_word = re.search(tz_prefix_pat + r'(GMT|UTC)(?=$|[^a-zA-Z])', remainder, re.IGNORECASE)
            if m_tz_word:
                tz_str = m_tz_word.group(1).upper()

    return {
        "extracted_date": ext_date.replace('-', '/') if ext_date else None,
        "date_sep": date_sep,
        "detected_day": detected_day,
        "weekday_format": weekday_format,
        "time_str": time_str,
        "tz_str": tz_str,
    }


def clean_time_and_tz(raw_text: str) -> Tuple[str, str]:
    """Extracts and normalizes existing time and timezone preserving original layout."""
    parsed = parse_stamp_text(raw_text)
    return parsed["time_str"], parsed["tz_str"]


def load_font(font_name: str, size: int) -> ImageFont.FreeTypeFont:
    """Loads a TrueType font with graceful fallback to system sans-serif fonts."""
    local_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(local_dir, "Roboto-Regular.ttf"),
        os.path.join(FONT_DIR, f"{font_name}.ttf"),
        os.path.join(FONT_DIR, f"{font_name}b.ttf"),
        os.path.join(FONT_DIR, "arial.ttf"),
        os.path.join(FONT_DIR, "segoeui.ttf"),
        os.path.join(FONT_DIR, "tahoma.ttf"),
        os.path.join(FONT_DIR, "calibri.ttf"),
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def extract_time_from_text_or_filename(text: Any) -> Tuple[int, int, int]:
    """Extracts hour, minute, second from timestamp string, filename or ISO datetime."""
    if not text:
        return 12, 0, 0
    
    text_str = str(text).strip()
    
    # 1. Check HH:MM:SS AM/PM or HH:MM AM/PM
    m_ampm = re.search(r'(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)', text_str, re.IGNORECASE)
    if m_ampm:
        h = int(m_ampm.group(1))
        m = int(m_ampm.group(2))
        s = int(m_ampm.group(3)) if m_ampm.group(3) else 0
        ampm = m_ampm.group(4).upper()
        if ampm == 'PM' and h < 12:
            h += 12
        elif ampm == 'AM' and h == 12:
            h = 0
        return h, m, s

    # 2. Check 24-hr format HH:MM:SS or HH:MM
    m_24 = re.search(r'(?:^|\s)(\d{2}):(\d{2})(?::(\d{2}))?(?:\s|$)', text_str)
    if m_24:
        h = int(m_24.group(1))
        m = int(m_24.group(2))
        s = int(m_24.group(3)) if m_24.group(3) else 0
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m, s

    # 3. Check filename pattern like 2026-09-24_15-40-10
    m_fn = re.search(r'[-_](\d{2})[-:](\d{2})[-:](\d{2})', text_str)
    if m_fn:
        return int(m_fn.group(1)), int(m_fn.group(2)), int(m_fn.group(3))

    return 12, 0, 0


def _estimate_local_bg_gray(roi_gray: np.ndarray, approx_h: int) -> np.ndarray:
    """1D horizontal morphological opening removes thin text strokes without vertical line bleed."""
    k_w = max(13, int(approx_h * 1.1)) | 1
    kernel = np.ones((1, k_w), dtype=np.uint8)
    return cv2.morphologyEx(roi_gray, cv2.MORPH_OPEN, kernel)


def _detect_safe_max_x(img_bgr: np.ndarray, ox1: int, oy1: int, oy2: int, ox2: int) -> int:
    """Finds the right-side safe text boundary before any QR code, map inset, or card edge."""
    h, w = img_bgr.shape[:2]
    band = cv2.cvtColor(img_bgr[oy1:oy2, :], cv2.COLOR_BGR2GRAY)
    if ox2 > int(w * 0.78):
        if band.size > 0 and ox2 + 2 < w - 5:
            card_bg = np.percentile(band[:, ox1:ox2], 25)
            col_bg = np.percentile(band[:, ox2 + 2:], 25, axis=0)
            edge_hits = np.where(col_bg > card_bg + 35)[0]
            if len(edge_hits) > 0:
                card_end = ox2 + 2 + int(edge_hits[0])
                return max(ox2 + 2, card_end - 4)
        return int(w * 0.96)

    y_top = max(0, oy1 - max(10, (oy2 - oy1)))
    y_bot = min(h, oy2 + 4)
    start_x = max(ox2 + 20, int(w * 0.65))
    if start_x < w - 10 and band.size > 0:
        col_p90 = np.percentile(band[:, start_x:], 90, axis=0)
        col_std = np.std(band[:, start_x:], axis=0)
        hit = ((col_p90 > 150) | (col_std > 40)).astype(np.int32)
        if len(hit) >= 5:
            conv = np.convolve(hit, np.ones(5, dtype=np.int32), mode='valid')
            hits = np.where(conv >= 4)[0]
            if len(hits) > 0:
                first_obs = start_x + int(hits[0])
                return max(ox2 + 15, first_obs - 10)

    # Fallback check across taller card band for map inset on right
    if ox1 < int(w * 0.20) and ox2 < int(w * 0.65):
        tall_band = cv2.cvtColor(img_bgr[y_top:y_bot, :], cv2.COLOR_BGR2GRAY)
        start_x2 = max(ox2 + 20, int(w * 0.68))
        if start_x2 < w - 10 and tall_band.size > 0:
            col_std2 = np.std(tall_band[:, start_x2:], axis=0)
            col_p90_2 = np.percentile(tall_band[:, start_x2:], 90, axis=0)
            hit2 = ((col_p90_2 > 140) | (col_std2 > 35)).astype(np.int32)
            if len(hit2) >= 5:
                conv2 = np.convolve(hit2, np.ones(5, dtype=np.int32), mode='valid')
                hits2 = np.where(conv2 >= 4)[0]
                if len(hits2) > 0:
                    return max(ox2 + 15, start_x2 + int(hits2[0]) - 10)
        return max(ox2 + 15, int(w * 0.71))

    return int(w * 0.96)


def _locate_clean_text_band(img_bgr: np.ndarray, ox1: int, oy1: int, ox2: int, oy2: int) -> Dict[str, Any]:
    """
    Measures exact glyph bounds [g_left, g_top, g_right, g_bot], clean non-overlapping
    vertical bounds [clean_y1, clean_y2] (avoiding adjacent Lat/Note lines), and text opacity.
    """
    h, w = img_bgr.shape[:2]
    box_h = max(8, oy2 - oy1)
    pad_y_down = max(6, int(box_h * 0.35))
    sy1 = max(0, oy1 - 4)
    sy2 = min(h, oy2 + pad_y_down)
    sx1 = max(0, ox1 - 2)
    sx2 = min(w, ox2 + 4)

    roi_bgr = img_bgr[sy1:sy2, sx1:sx2]
    roi_gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
    bg_gray = _estimate_local_bg_gray(roi_gray, box_h)
    fg_diff = roi_gray.astype(np.int16) - bg_gray.astype(np.int16)

    # Row-wise signal restricted horizontally to the OCR box
    rel_x1 = max(0, ox1 - sx1)
    rel_x2 = min(fg_diff.shape[1], ox2 - sx1)
    row_sig = np.percentile(fg_diff[:, rel_x1:rel_x2], 98, axis=1) if rel_x2 > rel_x1 else np.max(fg_diff, axis=1)

    rel_oy1 = max(0, oy1 - sy1)
    rel_oy2 = min(len(row_sig) - 1, oy2 - sy1)
    core_mask = row_sig[rel_oy1:rel_oy2 + 1] > 28
    core_rows = np.where(core_mask)[0] + rel_oy1

    if len(core_rows) > 0:
        g_top_rel = int(core_rows[0])
        g_bot_rel = int(core_rows[-1])
        # Tighten g_top/g_bot to include anti-aliased top/bot row if clearly part of stroke
        if g_top_rel > 0 and row_sig[g_top_rel - 1] > 20 and (g_top_rel == 1 or row_sig[g_top_rel - 1] <= row_sig[g_top_rel]):
            if g_top_rel - 1 >= rel_oy1 - 1:
                g_top_rel -= 1
        if g_bot_rel + 1 < len(row_sig) and row_sig[g_bot_rel + 1] > 20 and row_sig[g_bot_rel + 1] <= row_sig[g_bot_rel]:
            if g_bot_rel + 1 <= rel_oy2 + 1:
                g_bot_rel += 1
    else:
        g_top_rel = rel_oy1
        g_bot_rel = rel_oy2

    # Clean vertical isolation: stop before any adjacent text line above or below
    clean_y1_rel = g_top_rel
    for r in range(g_top_rel - 1, max(-1, g_top_rel - 5), -1):
        if row_sig[r] > row_sig[r + 1] + 10 and row_sig[r] > 25:
            break
        clean_y1_rel = r
        if row_sig[r] <= 18 and (g_top_rel - r) >= 2:
            break

    clean_y2_rel = g_bot_rel + 1
    max_pad_down = max(4, int(box_h * 0.25))
    for r in range(g_bot_rel + 1, min(len(row_sig), g_bot_rel + max_pad_down + 1)):
        if row_sig[r] > row_sig[r - 1] + 10 and row_sig[r] > 25:
            break
        clean_y2_rel = r + 1

    # Horizontal glyph bounds inside [g_top_rel : g_bot_rel + 1]
    band_diff = fg_diff[g_top_rel:g_bot_rel + 1, :]
    col_sig = np.max(band_diff, axis=0) if band_diff.size > 0 else np.array([])
    fg_cols = np.where(col_sig > 28)[0]
    g_left = sx1 + int(fg_cols[0]) if len(fg_cols) > 0 else ox1
    g_right = sx1 + int(fg_cols[-1]) if len(fg_cols) > 0 else ox2

    # Estimate foreground white opacity alpha
    fg_sub_diff = fg_diff[g_top_rel:g_bot_rel + 1, max(0, g_left - sx1):min(fg_diff.shape[1], g_right - sx1 + 1)]
    fg_sub_bgr = roi_bgr[g_top_rel:g_bot_rel + 1, max(0, g_left - sx1):min(fg_diff.shape[1], g_right - sx1 + 1)]
    glyph_h = max(8, g_bot_rel - g_top_rel + 1)
    stroke_pts = fg_sub_diff > max(28, int(np.max(fg_sub_diff) * 0.45)) if fg_sub_diff.size > 0 else np.array([])
    alpha = 1.0
    if fg_sub_bgr.size > 0 and np.any(stroke_pts):
        bg_med = np.percentile(fg_sub_bgr, 25, axis=(0, 1))
        fg_p90 = np.percentile(fg_sub_bgr[stroke_pts], 90, axis=0)
        denom = np.maximum(1.0, 255.0 - bg_med)
        alpha_ch = (fg_p90 - bg_med) / denom
        min_alpha = 0.80 if glyph_h <= 12 else 0.74
        alpha = float(np.clip(np.median(alpha_ch), min_alpha, 1.0))

    return {
        "g_left": g_left,
        "g_top": sy1 + g_top_rel,
        "g_right": g_right,
        "g_bot": sy1 + g_bot_rel,
        "glyph_w": max(10, g_right - g_left + 1),
        "glyph_h": glyph_h,
        "clean_y1": sy1 + clean_y1_rel,
        "clean_y2": sy1 + clean_y2_rel,
        "alpha": alpha,
    }


def _fit_font_size(font_name: str, reference_text: str, target_w: int, target_gh: int, fallback_sz: int) -> int:
    """Fits font size to match both original glyph height and original text width."""
    if not reference_text or target_w <= 0 or target_gh <= 0:
        return fallback_sz
    best_sz = fallback_sz
    best_err = float('inf')
    lo = max(8, int(target_gh * 0.7))
    hi = min(64, max(12, int(target_gh * 1.45)))
    for sz in range(lo, hi + 1):
        f = load_font(font_name, sz)
        bb = f.getbbox(reference_text)
        rw = bb[2] - bb[0]
        rh = bb[3] - bb[1]
        err = abs(rw - target_w) + 3.5 * abs(rh - target_gh)
        if err < best_err:
            best_err = err
            best_sz = sz
    return best_sz


def _find_date_ocr_item(ocr_results: Any) -> Any:
    """Finds the OCR line containing the GPS stamp date, supporting OCR typos in weekday names."""
    if not ocr_results:
        return None
    for item in ocr_results:
        txt = item[1].replace(' ', '')
        low = txt.lower()
        if low.startswith(('lat', 'long', 'note', 'gps')):
            continue
        m_d = re.search(r'\d{1,2}[/-]\d{1,2}[/-]\d{2,4}', txt)
        if not m_d:
            continue
        has_time_or_tz = bool(re.search(r'(?:\d{1,2}[:.]\d{2}|AM|PM|GMT|UTC)', txt, re.IGNORECASE))
        prefix_letters = len(re.sub(r'[^a-zA-Z]', '', txt[:m_d.start()]))
        if has_time_or_tz or prefix_letters >= 3:
            return item
    return None


def detect_map_camera_elements(img_bgr: np.ndarray) -> Dict[str, Any]:
    """
    Analyzes the photograph to locate:
    - GPS overlay card bounding box
    - Map preview position (left, right, or none)
    - Latitude/Longitude anchor location
    - Existing timestamp line position and extracted strings
    - Font size and font family estimation
    - Card opacity and background color
    """
    h, w = img_bgr.shape[:2]
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)

    # High-precision OCR detection using RapidOCR if available
    if HAS_RAPID_OCR and RAPID_OCR is not None:
        try:
            offset_y = int(h * 0.55)
            roi_bgr = img_bgr[offset_y:, :]
            ocr_results, _ = RAPID_OCR(roi_bgr)
            date_line_item = _find_date_ocr_item(ocr_results)
            scale_factor = 1.0

            # Low-res / blurry fallback: 2x Lanczos upscale + light sharpening if 1x missed the date line
            if date_line_item is None and roi_bgr.size > 0:
                upscaled = cv2.resize(roi_bgr, (0, 0), fx=2.0, fy=2.0, interpolation=cv2.INTER_LANCZOS4)
                blur = cv2.GaussianBlur(upscaled, (0, 0), 1.0)
                sharp = cv2.addWeighted(upscaled, 1.4, blur, -0.4, 0)
                ocr_results_2x, _ = RAPID_OCR(sharp)
                cand_2x = _find_date_ocr_item(ocr_results_2x)
                if cand_2x is not None:
                    ocr_results = ocr_results_2x
                    date_line_item = cand_2x
                    scale_factor = 0.5

            if ocr_results:
                if date_line_item:
                    raw_text = date_line_item[1]
                    box = date_line_item[0]
                    conf = float(date_line_item[2])
                    x1 = int(min(pt[0] for pt in box) * scale_factor)
                    y1 = int(min(pt[1] for pt in box) * scale_factor + offset_y)
                    x2 = int(max(pt[0] for pt in box) * scale_factor)
                    y2 = int(max(pt[1] for pt in box) * scale_factor + offset_y)
                    box_h = y2 - y1

                    # Merge split boxes on the same row (e.g. split GMT box) if any
                    cy = (y1 + y2) / 2.0
                    same_row_extras = []
                    for other in ocr_results:
                        if other is date_line_item:
                            continue
                        ob = other[0]
                        ox1 = int(min(pt[0] for pt in ob) * scale_factor)
                        oy1 = int(min(pt[1] for pt in ob) * scale_factor + offset_y)
                        ox2 = int(max(pt[0] for pt in ob) * scale_factor)
                        oy2 = int(max(pt[1] for pt in ob) * scale_factor + offset_y)
                        ocy = (oy1 + oy2) / 2.0
                        otxt = other[1].strip()
                        if abs(ocy - cy) <= box_h * 0.45 and ox1 > x2 - 5 and ox1 < x2 + int(w * 0.35):
                            if re.search(r'(AM|PM|GMT|UTC|\d{1,2}:\d{2})', otxt, re.IGNORECASE) and 'google' not in otxt.lower():
                                same_row_extras.append((ox1, oy1, ox2, oy2, otxt))
                    if same_row_extras:
                        same_row_extras.sort(key=lambda t: t[0])
                        for ox1, oy1, ox2, oy2, otxt in same_row_extras:
                            raw_text = f"{raw_text} {otxt}"
                            x2 = max(x2, ox2)
                            y1 = min(y1, oy1)
                            y2 = max(y2, oy2)
                        box_h = y2 - y1

                    parsed = parse_stamp_text(raw_text)
                    time_str = parsed["time_str"]
                    tz_str = parsed["tz_str"]
                    detected_day = parsed["detected_day"]
                    weekday_format = parsed["weekday_format"]
                    ext_date = parsed["extracted_date"]
                    date_sep = parsed["date_sep"]

                    band_info = _locate_clean_text_band(img_bgr, x1, y1, x2, y2)
                    x_safe_max = _detect_safe_max_x(img_bgr, x1, y1, y2, x2)

                    # Reconstruct formatted reference string for accurate font-size fitting
                    ref_parts = []
                    if detected_day:
                        day_label = detected_day[:3] if weekday_format == "abbr" else detected_day
                        ref_parts.append(f"{day_label},")
                    if ext_date:
                        ref_parts.append(ext_date.replace('/', date_sep))
                    ref_parts.append(time_str)
                    if tz_str:
                        ref_parts.append(tz_str)
                    ref_text = " ".join(ref_parts)

                    fallback_sz = max(10, int(box_h * 0.90))
                    font_sz = _fit_font_size("arial", ref_text, band_info["glyph_w"], band_info["glyph_h"], fallback_sz)

                    return {
                        "has_stamp": True,
                        "confidence": conf,
                        "layout_type": "day_single_line" if detected_day else "single_line",
                        "font_size": font_sz,
                        "font_name": "arial",
                        "lat_loc": (band_info["g_left"], band_info["g_top"]),
                        "date_y": band_info["g_top"],
                        "x_safe_max": x_safe_max,
                        "gmt_loc": None,
                        "detected_day": detected_day,
                        "weekday_format": weekday_format,
                        "date_sep": date_sep,
                        "extracted_time": time_str,
                        "extracted_tz": tz_str,
                        "extracted_date": ext_date,
                        "ocr_box": (x1, y1, x2, y2),
                        "box_h": box_h,
                        "band_info": band_info,
                    }
        except Exception:
            pass

    # GPS stamp fallback template matching (located in bottom 45% of photo)
    bottom_y_start = int(h * 0.55)
    bottom_roi = gray[bottom_y_start:h, :]
    
    # 1. Detect Lat anchor
    min_sz = max(10, int(w * 0.014))
    max_sz = max(24, int(w * 0.038))
    step_sz = max(1, int(w * 0.002))

    best_lat_score = -1.0
    best_lat_loc = None
    best_font_sz = int(w * 0.024)
    best_font_name = "segoeui"

    for font_name in ['segoeui', 'arial']:
        for sz in range(min_sz, max_sz, step_sz):
            f = load_font(font_name, sz)
            tpl_im = Image.new('L', (int(sz * 2.5), int(sz * 1.5)), 0)
            d = ImageDraw.Draw(tpl_im)
            d.text((2, 2), 'Lat', fill=255, font=f)
            arr = np.array(tpl_im)
            pts = np.where(arr > 0)
            if len(pts[0]) == 0: continue
            tight = arr[pts[0].min():pts[0].max()+1, pts[1].min():pts[1].max()+1]
            if bottom_roi.shape[0] < tight.shape[0] or bottom_roi.shape[1] < tight.shape[1]: continue
            
            res = cv2.matchTemplate(bottom_roi, tight, cv2.TM_CCOEFF_NORMED)
            min_v, max_v, min_l, max_l = cv2.minMaxLoc(res)
            if max_v > best_lat_score:
                best_lat_score = float(max_v)
                best_lat_loc = (max_l[0], bottom_y_start + max_l[1])
                best_font_sz = sz
                best_font_name = font_name

    has_valid_stamp = (best_lat_score >= 0.42 and best_lat_loc is not None)

    if not has_valid_stamp:
        # Fallback heuristic anchor: standard bottom-left position
        lat_x = int(w * 0.05)
        lat_y = int(h * 0.88)
        font_sz = int(w * 0.024)
        font_name = "segoeui"
        confidence = float(max(0.0, best_lat_score))
    else:
        lat_x, lat_y = best_lat_loc
        font_sz = best_font_sz
        font_name = best_font_name
        confidence = float(best_lat_score)

    # 2. Detect map inset boundary
    # In standard GPS Map Camera, map is situated on right (e.g. from x ~ 0.70*w to 0.98*w)
    # Safe text region ends at x_safe_max
    map_side = "right"
    x_safe_max = int(w * 0.71) # Never draw past this into the map inset!
    if lat_x > int(w * 0.35):
        # Map on left, text on right
        map_side = "left"
        x_safe_max = int(w * 0.98)

    # 3. Check for GMT anchor
    gmt_y_start = max(0, lat_y - int(font_sz * 0.5))
    gmt_y_end = min(h, lat_y + int(font_sz * 4.0))
    gmt_roi = gray[gmt_y_start:gmt_y_end, :]
    
    best_gmt_score = -1.0
    best_gmt_loc = None
    if gmt_roi.shape[0] > font_sz and gmt_roi.shape[1] > font_sz * 3:
        for s in (font_sz - 2, font_sz, font_sz + 2):
            f = load_font(font_name, s)
            tpl_im = Image.new('L', (int(s * 3.5), int(s * 1.5)), 0)
            d = ImageDraw.Draw(tpl_im)
            d.text((2, 2), 'GMT', fill=255, font=f)
            arr = np.array(tpl_im)
            pts = np.where(arr > 0)
            if len(pts[0]) == 0: continue
            tight = arr[pts[0].min():pts[0].max()+1, pts[1].min():pts[1].max()+1]
            if gmt_roi.shape[0] < tight.shape[0] or gmt_roi.shape[1] < tight.shape[1]: continue
            res = cv2.matchTemplate(gmt_roi, tight, cv2.TM_CCOEFF_NORMED)
            _, max_v, _, max_l = cv2.minMaxLoc(res)
            if max_v > best_gmt_score:
                best_gmt_score = float(max_v)
                best_gmt_loc = (max_l[0], gmt_y_start + max_l[1])

    # 4. Check for Day Name anchor below Lat
    detected_day = None
    day_y_start = lat_y + int(font_sz * 0.6)
    day_y_end = min(h, lat_y + int(font_sz * 3.5))
    day_x_start = max(0, lat_x - int(font_sz * 0.5))
    day_x_end = min(w, lat_x + int(font_sz * 10))
    
    day_roi = gray[day_y_start:day_y_end, day_x_start:day_x_end]
    best_day_score = -1.0
    if day_roi.shape[0] > font_sz and day_roi.shape[1] > font_sz * 2:
        for day in DAYS:
            f = load_font(font_name, font_sz)
            tpl_im = Image.new('L', (int(font_sz * len(day) * 0.7), int(font_sz * 1.5)), 0)
            d = ImageDraw.Draw(tpl_im)
            d.text((2, 2), day, fill=255, font=f)
            arr = np.array(tpl_im)
            pts = np.where(arr > 0)
            if len(pts[0]) == 0: continue
            tight = arr[pts[0].min():pts[0].max()+1, pts[1].min():pts[1].max()+1]
            if day_roi.shape[0] < tight.shape[0] or day_roi.shape[1] < tight.shape[1]: continue
            res = cv2.matchTemplate(day_roi, tight, cv2.TM_CCOEFF_NORMED)
            _, max_v, _, _ = cv2.minMaxLoc(res)
            if max_v > best_day_score:
                best_day_score = float(max_v)
                if max_v > 0.42:
                    detected_day = day

    # Layout type classification
    if detected_day:
        layout_type = "day_single_line"
    elif best_gmt_score > 0.52 and best_gmt_loc and best_gmt_loc[0] > (lat_x + font_sz * 12):
        layout_type = "split_gmt"
    elif has_valid_stamp:
        layout_type = "single_line"
    else:
        layout_type = "no_stamp"

    # Date line baseline coordinate
    if best_gmt_loc and best_gmt_loc[1] > lat_y:
        date_y = best_gmt_loc[1]
    else:
        date_y = lat_y + int(font_sz * 1.25)

    # 5. Extract existing time and timezone via OCR or pattern search
    extracted_time_str = "12:00 PM"
    extracted_tz_str = "GMT +05:30"
    extracted_date_str = None

    # OCR extraction if pytesseract is available
    if HAS_PYTESSERACT:
        try:
            ocr_y1 = max(0, date_y - int(font_sz * 0.5))
            ocr_y2 = min(h, date_y + int(font_sz * 2.2))
            ocr_x1 = max(0, lat_x - int(font_sz * 0.5))
            ocr_x2 = min(w, x_safe_max + int(font_sz * 2))
            
            ocr_crop = gray[ocr_y1:ocr_y2, ocr_x1:ocr_x2]
            if ocr_crop.size > 0:
                # Contrast enhancement for clean OCR
                ocr_scaled = cv2.resize(ocr_crop, (0, 0), fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
                _, ocr_thresh = cv2.threshold(ocr_scaled, 180, 255, cv2.THRESH_BINARY)
                ocr_text = pytesseract.image_to_string(ocr_thresh, config='--psm 6')
                
                # Search time
                m_t = re.search(r'(\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?)', ocr_text, re.IGNORECASE)
                if m_t:
                    extracted_time_str = m_t.group(1).strip()

                # Search timezone
                m_tz = re.search(r'(GMT\s*[+-]?\s*\d{1,2}:\d{2})', ocr_text, re.IGNORECASE)
                if m_tz:
                    extracted_tz_str = m_tz.group(1).strip()

                # Search existing date
                m_d = re.search(r'(\d{2}[/-]\d{2}[/-]\d{4})', ocr_text)
                if m_d:
                    extracted_date_str = m_d.group(1).replace('-', '/')
        except Exception:
            pass

    return {
        "has_stamp": has_valid_stamp,
        "confidence": confidence,
        "layout_type": layout_type,
        "font_size": font_sz,
        "font_name": font_name,
        "lat_loc": (lat_x, lat_y),
        "date_y": date_y,
        "x_safe_max": x_safe_max,
        "gmt_loc": best_gmt_loc,
        "detected_day": detected_day,
        "extracted_time": extracted_time_str,
        "extracted_tz": extracted_tz_str,
        "extracted_date": extracted_date_str,
    }


def clean_and_replace_stamp_text(
    img_bgr: np.ndarray,
    target_dt: datetime,
    elements: Dict[str, Any],
    time_override: Optional[str] = None,
    tz_override: Optional[str] = None,
    font_size_override: Optional[int] = None,
    clean_level: str = "standard"
) -> Tuple[np.ndarray, str]:
    """
    Inpaints ONLY the date/day text area, matching background card alpha/color,
    and renders the updated weekday and date without touching map inset, coordinates or branding.
    """
    h, w = img_bgr.shape[:2]
    lat_x, lat_y = elements["lat_loc"]
    date_y = elements["date_y"]
    x_safe_max = elements["x_safe_max"]
    sz = font_size_override if (font_size_override and font_size_override >= 8) else elements["font_size"]
    font_name = elements["font_name"]
    layout_type = elements["layout_type"]

    weekday_format = elements.get("weekday_format", "full")
    day_name = target_dt.strftime('%a') if weekday_format == "abbr" else target_dt.strftime('%A')
    date_sep = elements.get("date_sep", "/")
    date_str = target_dt.strftime(f'%d{date_sep}%m{date_sep}%Y')
    
    # Preserve original time or apply override
    time_str = time_override if time_override else elements.get("extracted_time", target_dt.strftime('%I:%M %p'))
    tz_str = tz_override if tz_override is not None else elements.get("extracted_tz", "")
    tz_suffix = f" {tz_str}" if tz_str else ""

    # Construct replacement string according to layout
    if layout_type == "day_single_line" or elements.get("detected_day"):
        full_text = f"{day_name}, {date_str} {time_str}{tz_suffix}"
    elif layout_type == "split_gmt":
        full_text = f"{date_str} {time_str}"
    else:
        full_text = f"{date_str} {time_str}{tz_suffix}"

    # Calculate precise font size so replacement never exceeds safe width (protecting map inset / QR code)
    font = load_font(font_name, sz)
    max_allowed_w = max(40, x_safe_max - lat_x)
    
    # Measure width and adjust font size smoothly if weekday name is long (e.g. Wednesday)
    curr_sz = sz
    bbox = font.getbbox(full_text)
    text_w = bbox[2] - bbox[0]
    while curr_sz > 8:
        font = load_font(font_name, curr_sz)
        bbox = font.getbbox(full_text)
        text_w = bbox[2] - bbox[0]
        if text_w <= max_allowed_w:
            break
        curr_sz -= 1

    # Inpaint Bounding Box Isolation:
    # We inpaint only the narrow rectangle of the date line
    if "band_info" in elements and "ocr_box" in elements:
        bi = elements["band_info"]
        y1 = bi["clean_y1"]
        y2 = bi["clean_y2"]
        x1 = max(0, bi["g_left"] - 2)
        x2 = min(w, max(bi["g_right"], bi["g_left"] + text_w) + 6)
        draw_x = bi["g_left"] - bbox[0]
        draw_y = bi["g_top"] - bbox[1]
        alpha = bi.get("alpha", 1.0)
    elif "ocr_box" in elements:
        ox1, oy1, ox2, oy2 = elements["ocr_box"]
        y1 = max(0, oy1 - 2)
        y2 = min(h, oy2 + 3)
        x1 = max(0, ox1 - 2)
        x2 = min(w, max(ox2, ox1 + text_w) + 8)
        draw_x = ox1
        draw_y = oy1 - 1
        alpha = 1.0
    else:
        y1 = max(0, date_y - int(curr_sz * 0.35))
        y2 = min(h, date_y + int(curr_sz * 1.55))
        x1 = max(0, lat_x - int(curr_sz * 0.25))
        x2 = min(w, min(x_safe_max + 10, lat_x + int(max(text_w, curr_sz * 20) + curr_sz * 2)))
        draw_x = lat_x
        draw_y = date_y
        alpha = 1.0

    # Adaptive local-background text stroke mask creation
    strip = img_bgr[y1:y2, x1:x2]
    if strip.size > 0:
        strip_gray = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
        local_bg = _estimate_local_bg_gray(strip_gray, max(8, y2 - y1))
        diff = strip_gray.astype(np.int16) - local_bg.astype(np.int16)
        diff_thresh = 18 if clean_level == "deep_clean" else 24
        strip_thresh = np.where(diff > diff_thresh, 255, 0).astype(np.uint8)
        k_sz = max(3, int(curr_sz * 0.10))
        kernel = np.ones((k_sz, k_sz), np.uint8)
        dilated = cv2.dilate(strip_thresh, kernel, iterations=1)

        mask = np.zeros((h, w), dtype=np.uint8)
        mask[y1:y2, x1:x2] = dilated
        inpainted = cv2.inpaint(img_bgr, mask, inpaintRadius=max(2, int(curr_sz * 0.06)), flags=cv2.INPAINT_TELEA)
    else:
        inpainted = img_bgr.copy()

    # Redraw Typography with anti-aliasing and matched foreground opacity on PIL
    img_rgb = cv2.cvtColor(inpainted, cv2.COLOR_BGR2RGB)
    pil_im = Image.fromarray(img_rgb)

    if alpha < 0.94:
        alpha_u8 = int(round(alpha * 255))
        txt_layer = Image.new("RGBA", pil_im.size, (0, 0, 0, 0))
        txt_draw = ImageDraw.Draw(txt_layer)
        if layout_type == "split_gmt":
            txt_draw.text((draw_x, draw_y), full_text, fill=(255, 255, 255, alpha_u8), font=font)
            gmt_x = elements["gmt_loc"][0] if elements["gmt_loc"] else int(w * 0.68)
            if tz_str:
                txt_draw.text((gmt_x, draw_y), tz_str, fill=(255, 255, 255, alpha_u8), font=font)
        else:
            txt_draw.text((draw_x, draw_y), full_text, fill=(255, 255, 255, alpha_u8), font=font)
        pil_im = Image.alpha_composite(pil_im.convert("RGBA"), txt_layer).convert("RGB")
    else:
        draw = ImageDraw.Draw(pil_im)
        if layout_type == "split_gmt":
            draw.text((draw_x, draw_y), full_text, fill=(255, 255, 255), font=font)
            gmt_x = elements["gmt_loc"][0] if elements["gmt_loc"] else int(w * 0.68)
            if tz_str:
                draw.text((gmt_x, draw_y), tz_str, fill=(255, 255, 255), font=font)
        else:
            draw.text((draw_x, draw_y), full_text, fill=(255, 255, 255), font=font)

    result_bgr = cv2.cvtColor(np.array(pil_im), cv2.COLOR_RGB2BGR)

    # Guarantee 100% bitwise pixel preservation of everything outside [y1:y2, x1:x2]
    final_bgr = img_bgr.copy()
    final_bgr[y1:y2, x1:x2] = result_bgr[y1:y2, x1:x2]

    detail_msg = f"Replaced with '{full_text}' ({font_name}, sz={curr_sz})"
    return final_bgr, detail_msg


def save_image(out_path: str, img_bgr: np.ndarray):
    dirname = os.path.dirname(out_path)
    if dirname:
        os.makedirs(dirname, exist_ok=True)
    ext = os.path.splitext(out_path)[1].lower()
    if ext == '.png':
        cv2.imwrite(out_path, img_bgr, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    else:
        cv2.imwrite(out_path, img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 98])


def process_gps_image(
    input_image_path_or_array,
    output_image_path: Optional[str],
    target_datetime: datetime,
    time_override: Optional[str] = None,
    tz_override: Optional[str] = None,
    layout_override: str = "auto",
    font_size_override: Optional[int] = None,
    font_family_override: str = "auto",
    clean_level: str = "standard"
) -> Dict[str, Any]:
    """
    Main entry point for processing a GPS-stamped photograph.
    Loads image, detects GPS stamp elements, replaces date & weekday,
    preserves original scene and all other overlay elements.
    """
    if isinstance(input_image_path_or_array, str):
        if not os.path.exists(input_image_path_or_array):
            return {
                "success": False,
                "error": f"Image file not found: {input_image_path_or_array}",
                "status": "failed",
                "detected_layout": "unknown",
                "confidence": 0.0
            }
        img_bgr = cv2.imread(input_image_path_or_array)
        if img_bgr is None:
            try:
                with Image.open(input_image_path_or_array) as pil_im:
                    img_bgr = cv2.cvtColor(np.array(pil_im.convert('RGB')), cv2.COLOR_RGB2BGR)
            except Exception as e:
                return {
                    "success": False,
                    "error": f"Failed to decode image: {str(e)}",
                    "status": "failed",
                    "detected_layout": "unknown",
                    "confidence": 0.0
                }
    else:
        img_bgr = input_image_path_or_array

    # Detect elements
    elements = detect_map_camera_elements(img_bgr)

    if layout_override != "auto":
        elements["layout_type"] = layout_override

    if font_family_override != "auto":
        elements["font_name"] = font_family_override

    # If no stamp detected or confidence is extremely low (<0.40)
    if not elements["has_stamp"] and layout_override == "auto":
        if output_image_path:
            save_image(output_image_path, img_bgr)
            
        return {
            "success": False,
            "status": "needs_review",
            "message": "No recognizable GPS Map Camera overlay detected. Preserved original image.",
            "detected_layout": "no_stamp",
            "confidence": elements["confidence"],
            "elements": elements
        }

    # Clean and replace
    try:
        edited_bgr, detail_msg = clean_and_replace_stamp_text(
            img_bgr=img_bgr,
            target_dt=target_datetime,
            elements=elements,
            time_override=time_override,
            tz_override=tz_override,
            font_size_override=font_size_override,
            clean_level=clean_level
        )

        if output_image_path:
            save_image(output_image_path, edited_bgr)

        return {
            "success": True,
            "status": "completed",
            "message": detail_msg,
            "detected_layout": elements["layout_type"],
            "confidence": elements["confidence"],
            "original_time": elements.get("extracted_time"),
            "original_tz": elements.get("extracted_tz"),
            "assigned_date": target_datetime.strftime("%d/%m/%Y"),
            "assigned_weekday": target_datetime.strftime("%A"),
            "elements": elements,
            "output_path": output_image_path
        }
    except Exception as e:
        return {
            "success": False,
            "status": "failed",
            "error": f"Editing error: {str(e)}",
            "detected_layout": elements.get("layout_type", "unknown"),
            "confidence": elements.get("confidence", 0.0)
        }

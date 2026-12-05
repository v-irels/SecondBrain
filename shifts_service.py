"""Local schedule OCR, shift calculations, and schedule text parsing."""

from datetime import date, datetime, time, timedelta
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import statistics


class ScheduleOCRError(RuntimeError):
    """Raised when local schedule OCR cannot be completed."""


_TIME_PATTERN = re.compile(
    r"(?<![\d:])(?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)"
    r"|(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)",
    re.IGNORECASE,
)
_NUMERIC_DATE_PATTERN = re.compile(
    r"(?<!\d)(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?!\d)"
)
_WEEKDAYS = (
    (("monday", "mon"), 0),
    (("tuesday", "tues", "tue"), 1),
    (("wednesday", "wed"), 2),
    (("thursday", "thurs", "thu"), 3),
    (("friday", "fri"), 4),
    (("saturday", "sat"), 5),
    (("sunday", "sun"), 6),
)


def week_bounds(day: date) -> tuple[date, date]:
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def shift_duration_hours(start_time: str, end_time: str) -> float:
    start = time.fromisoformat(start_time)
    end = time.fromisoformat(end_time)
    if start == end:
        raise ValueError("A shift must have different start and end times.")

    start_dt = datetime.combine(date(2000, 1, 1), start)
    end_dt = datetime.combine(date(2000, 1, 1), end)
    if end_dt < start_dt:
        end_dt += timedelta(days=1)
    return (end_dt - start_dt).total_seconds() / 3600


def _find_tesseract() -> Path | None:
    found = shutil.which("tesseract")
    if found:
        return Path(found)

    candidates = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(env_name)
        if root:
            candidates.append(Path(root) / "Tesseract-OCR" / "tesseract.exe")
    return next((path for path in candidates if path.is_file()), None)


def _normalized_ocr_word(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _data_text(data: dict) -> str:
    lines = {}
    for index, value in enumerate(data.get("text", [])):
        text = str(value).strip()
        if not text:
            continue
        key = tuple(
            data.get(field, [0] * len(data["text"]))[index]
            for field in ("block_num", "par_num", "line_num")
        )
        lines.setdefault(key, []).append(text)
    return "\n".join(" ".join(words) for words in lines.values())


def _schedule_row_text(image, user_name: str, data: dict, pytesseract) -> str:
    """Reads weekday cells from the matching employee row in a weekly grid."""
    name_words = [
        _normalized_ocr_word(part)
        for part in re.findall(r"\w+", user_name.casefold())
    ]
    words = []
    for index, value in enumerate(data.get("text", [])):
        text = str(value).strip()
        if not text:
            continue
        try:
            word = {
                "text": text,
                "normalized": _normalized_ocr_word(text),
                "left": int(data["left"][index]),
                "top": int(data["top"][index]),
                "width": int(data["width"][index]),
                "height": int(data["height"][index]),
            }
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        words.append(word)

    match = None
    for index in range(len(words) - len(name_words) + 1):
        matched_words = words[index:index + len(name_words)]
        if [word["normalized"] for word in matched_words] == name_words:
            match = words[index:index + len(name_words)]
            break
    if not match:
        return ""
    row_y = statistics.mean(word["top"] + word["height"] / 2 for word in match)
    name_right = max(word["left"] + word["width"] for word in match)

    weekdays = (
        ("Monday", "mon"),
        ("Tuesday", "tue"),
        ("Wednesday", "wed"),
        ("Thursday", "thu"),
        ("Friday", "fri"),
        ("Saturday", "sat"),
        ("Sunday", "sun"),
    )
    day_centers = []
    for _label, prefix in weekdays:
        headers = [
            word
            for word in words
            if word["top"] < row_y
            and word["normalized"].startswith(prefix)
            and word["left"] + word["width"] / 2 > name_right
        ]
        if not headers:
            return ""
        header = max(headers, key=lambda word: word["top"])
        day_centers.append(header["left"] + header["width"] / 2)

    if any(right <= left for left, right in zip(day_centers, day_centers[1:])):
        return ""
    gaps = [right - left for left, right in zip(day_centers, day_centers[1:])]
    typical_gap = statistics.median(gaps)
    edges = [day_centers[0] - typical_gap / 2]
    edges.extend(
        (left + right) / 2 for left, right in zip(day_centers, day_centers[1:])
    )
    edges.append(day_centers[-1] + typical_gap / 2)

    grayscale = image.convert("L")
    pixels = grayscale.load()
    x_start = max(0, int(edges[0]))
    x_end = min(image.width, int(edges[-1]))
    sample_x = range(x_start, x_end, max(1, (x_end - x_start) // 500))
    line_hits = []
    scan_start = max(0, int(row_y - max(word["height"] for word in match) * 4.5))
    scan_end = min(
        image.height,
        int(row_y + max(word["height"] for word in match) * 4.5),
    )
    for y in range(scan_start, scan_end):
        darkness = sum(pixels[x, y] < 105 for x in sample_x)
        if darkness >= len(sample_x) * 0.55:
            line_hits.append(y)
    line_groups = []
    for y in line_hits:
        if not line_groups or y > line_groups[-1][-1] + 1:
            line_groups.append([y])
        else:
            line_groups[-1].append(y)
    boundaries = [statistics.mean(group) for group in line_groups]
    above = [boundary for boundary in boundaries if boundary < row_y]
    below = [boundary for boundary in boundaries if boundary > row_y]
    word_height = statistics.mean(word["height"] for word in match)
    row_top = max(above) if above else row_y - word_height
    row_bottom = min(below) if below else row_y + word_height
    if row_bottom <= row_top:
        return ""

    detected = []
    for index, (day, _prefix) in enumerate(weekdays):
        left = max(0, int(edges[index] + 4))
        right = min(image.width, int(edges[index + 1] - 4))
        top = max(0, int(row_top + 4))
        bottom = min(image.height, int(row_bottom - 4))
        if right <= left or bottom <= top:
            continue
        cell = grayscale.crop((left, top, right, bottom))
        cell = cell.resize(
            (cell.width * 3, cell.height * 3),
            resample=1,
        )
        cell_text = pytesseract.image_to_string(cell, config="--psm 7")
        time_values = [
            parsed
            for value in _TIME_PATTERN.findall(cell_text)
            if (parsed := _parse_time(value)) is not None
        ]
        if len(time_values) >= 2:
            detected.append(
                f"{user_name.strip()} - {day} - {time_values[0]} to {time_values[-1]}"
            )
    return "\n".join(detected)


def schedule_week_start(text: str) -> date | None:
    """Returns the first date from a printed weekly-schedule date range."""
    match = re.search(
        r"weekly\s+schedule.{0,80}?"
        r"(\d{1,2}/\d{1,2}/\d{2,4})\s*[-–]\s*"
        r"\d{1,2}/\d{1,2}/\d{2,4}",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%m/%d/%Y").date()
    except ValueError:
        try:
            return datetime.strptime(match.group(1), "%m/%d/%y").date()
        except ValueError:
            return None


def read_schedule_image(image_data: bytes, user_name: str = "") -> str:
    try:
        from PIL import (
            Image,
            ImageEnhance,
            ImageFilter,
            ImageOps,
            UnidentifiedImageError,
        )
        import pytesseract
    except ImportError as error:
        raise ScheduleOCRError(
            "Image OCR packages are missing. Run "
            "'python -m pip install -r requirements.txt' and try again."
        ) from error

    executable = _find_tesseract()
    if executable is None:
        raise ScheduleOCRError(
            "Tesseract OCR is not installed or is not on PATH. Install it from "
            "https://github.com/UB-Mannheim/tesseract/wiki, then restart "
            "SecondBrain. Schedule images are processed locally."
        )
    pytesseract.pytesseract.tesseract_cmd = str(executable)

    try:
        with Image.open(BytesIO(image_data)) as source:
            image = ImageOps.exif_transpose(source).convert("L")
            image = ImageOps.autocontrast(image)
            if image.width < 2200:
                scale = min(2200 / image.width, 2)
                image = image.resize(
                    (round(image.width * scale), round(image.height * scale)),
                    Image.Resampling.LANCZOS,
                )
            image = ImageEnhance.Contrast(image).enhance(1.25)
            image = image.filter(
                ImageFilter.UnsharpMask(radius=1, percent=140, threshold=3)
            )
            data = pytesseract.image_to_data(
                image,
                config="--psm 6",
                output_type=pytesseract.Output.DICT,
            )
            raw_text = _data_text(data)
            structured = (
                _schedule_row_text(image, user_name, data, pytesseract)
                if user_name.strip()
                else ""
            )
            if user_name.strip() and not structured:
                alternate_data = pytesseract.image_to_data(
                    image,
                    config="--psm 11",
                    output_type=pytesseract.Output.DICT,
                )
                structured = _schedule_row_text(
                    image,
                    user_name,
                    alternate_data,
                    pytesseract,
                )
                if structured:
                    raw_text = f"{raw_text}\n{_data_text(alternate_data)}"
            if structured:
                return (
                    f"Detected shifts for {user_name.strip()}:\n{structured}\n\n"
                    f"Other recognized text:\n{raw_text}"
                )
            return raw_text
    except UnidentifiedImageError as error:
        raise ScheduleOCRError("The selected file is not a readable image.") from error
    except pytesseract.TesseractNotFoundError as error:
        raise ScheduleOCRError(
            "Tesseract could not be started. Confirm it is installed, then restart "
            "SecondBrain."
        ) from error
    except pytesseract.TesseractError as error:
        raise ScheduleOCRError(f"Local OCR failed: {error}") from error
    except OSError as error:
        raise ScheduleOCRError(
            f"The selected image could not be opened: {error}"
        ) from error


def _parse_time(value: str) -> str | None:
    normalized = re.sub(
        r"(?<=\d)(AM|PM)\b",
        r" \1",
        value.upper().replace(".", ""),
    )
    normalized = re.sub(r"\s+", " ", normalized).strip()
    for pattern in ("%I:%M %p", "%I %p", "%H:%M"):
        try:
            return datetime.strptime(normalized, pattern).strftime("%H:%M")
        except ValueError:
            continue
    return None


def _date_from_line(line: str, week_start: date) -> date | None:
    numeric_date = _NUMERIC_DATE_PATTERN.search(line)
    if numeric_date:
        month, day, year = numeric_date.groups()
        resolved_year = int(year) if year else week_start.year
        if resolved_year < 100:
            resolved_year += 2000
        try:
            return date(resolved_year, int(month), int(day))
        except ValueError:
            return None

    lowered = line.casefold()
    for names, weekday_index in _WEEKDAYS:
        if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", lowered) for name in names):
            return week_start + timedelta(days=weekday_index)
    return None


def parse_schedule_candidates(
    text: str, user_name: str, week_start: date
) -> list[dict[str, str]]:
    """Finds reviewable shifts on OCR lines containing the configured user name."""
    name = user_name.strip()
    if not name:
        return []

    name_pattern = re.compile(
        rf"(?<!\w){re.escape(name)}(?!\w)",
        re.IGNORECASE,
    )
    week_start, week_end = week_bounds(week_start)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    candidates = []
    seen = set()

    for index, line in enumerate(lines):
        if not name_pattern.search(line):
            continue
        combined = line
        if len(_TIME_PATTERN.findall(line)) < 2 and index + 1 < len(lines):
            combined = f"{line} {lines[index + 1]}"

        time_source = _NUMERIC_DATE_PATTERN.sub(" ", combined)
        time_values = [
            parsed
            for value in _TIME_PATTERN.findall(time_source)
            if (parsed := _parse_time(value)) is not None
        ]
        if len(time_values) < 2:
            continue

        shift_date = _date_from_line(combined, week_start)
        if shift_date is None or not week_start <= shift_date <= week_end:
            continue
        start_time, end_time = time_values[0], time_values[-1]
        try:
            shift_duration_hours(start_time, end_time)
        except ValueError:
            continue

        key = (shift_date.isoformat(), start_time, end_time)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(
            {
                "shift_date": key[0],
                "start_time": start_time,
                "end_time": end_time,
            }
        )
    return candidates

import unittest
from io import BytesIO
from datetime import date
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from shifts_service import (
    ScheduleOCRError,
    parse_schedule_candidates,
    read_schedule_image,
    schedule_week_start,
    shift_duration_hours,
    week_bounds,
)


class ShiftServiceTests(unittest.TestCase):
    def test_week_starts_on_monday(self):
        self.assertEqual(
            week_bounds(date(2026, 3, 11)),
            (date(2026, 3, 9), date(2026, 3, 15)),
        )

    def test_overnight_shift_duration_crosses_midnight(self):
        self.assertEqual(shift_duration_hours("22:30", "06:00"), 7.5)

    def test_schedule_parser_requires_name_and_weekday_and_parses_times(self):
        text = "\n".join(
            (
                "Jordan - Monday - 9:00 AM to 5:30 PM",
                "Casey - Tuesday - 8:00 AM to 4:00 PM",
                "Alex - Wednesday - 9:00 AM to 5:00 PM",
                "Jordan - Sunday - 10:00 PM to 2:00 AM",
            )
        )
        candidates = parse_schedule_candidates(
            text,
            "Jordan",
            date(2026, 3, 9),
        )

        self.assertEqual(
            candidates,
            [
                {
                    "shift_date": "2026-03-09",
                    "start_time": "09:00",
                    "end_time": "17:30",
                },
                {
                    "shift_date": "2026-03-15",
                    "start_time": "22:00",
                    "end_time": "02:00",
                },
            ],
        )

    def test_schedule_grid_candidates_and_printed_week_range(self):
        text = "\n".join(
            (
                "Store Example Weekly Schedule 11/30/2026 - 12/6/2026",
                "Detected shifts for Jordan:",
                "Jordan - Monday - 9:00AM to 4:00PM",
                "Jordan - Thursday - 10:00 AM to 6:00 PM",
                "Jordan - Friday - 3:00 PM to 9:00 PM",
                "Jordan - Saturday - 12:00 PM to 9:00 PM",
            )
        )

        week_start = schedule_week_start(text)
        candidates = parse_schedule_candidates(text, "Jordan", week_start)

        self.assertEqual(week_start, date(2026, 11, 30))
        self.assertEqual(
            candidates,
            [
                {
                    "shift_date": "2026-11-30",
                    "start_time": "09:00",
                    "end_time": "16:00",
                },
                {
                    "shift_date": "2026-12-03",
                    "start_time": "10:00",
                    "end_time": "18:00",
                },
                {
                    "shift_date": "2026-12-04",
                    "start_time": "15:00",
                    "end_time": "21:00",
                },
                {
                    "shift_date": "2026-12-05",
                    "start_time": "12:00",
                    "end_time": "21:00",
                },
            ],
        )

    def test_missing_local_ocr_engine_reports_setup_instructions(self):
        with patch("shifts_service._find_tesseract", return_value=None):
            with self.assertRaisesRegex(ScheduleOCRError, "not installed"):
                read_schedule_image(b"image bytes")

    def test_grid_ocr_extracts_times_from_the_named_employee_row(self):
        image = Image.new("RGB", (1000, 250), "white")
        draw = ImageDraw.Draw(image)
        draw.line((150, 100, 850, 100), fill="black", width=2)
        draw.line((150, 150, 850, 150), fill="black", width=2)
        payload = BytesIO()
        image.save(payload, format="PNG")

        words = [
            ("Monday", 370, 120, 60, 24),
            ("Tuesday", 570, 120, 60, 24),
            ("Wednesday", 770, 120, 60, 24),
            ("Thursday", 970, 120, 60, 24),
            ("Friday", 1170, 120, 60, 24),
            ("Saturday", 1370, 120, 60, 24),
            ("Sunday", 1570, 120, 60, 24),
            ("Jordan", 40, 220, 70, 20),
        ]
        data = {
            "text": [word[0] for word in words],
            "left": [word[1] for word in words],
            "top": [word[2] for word in words],
            "width": [word[3] for word in words],
            "height": [word[4] for word in words],
            "block_num": [1] * len(words),
            "par_num": [1] * len(words),
            "line_num": [1] * len(words),
        }
        primary_data = {
            key: values[:-1] if isinstance(values, list) else values
            for key, values in data.items()
        }
        cell_texts = [
            "9:00 AM - 4:00 PM",
            "",
            "",
            "10:00 AM - 6:00 PM",
            "3:00 PM - 9:00 PM",
            "12:00 PM - 9:00 PM",
            "",
        ]
        with (
            patch("shifts_service._find_tesseract", return_value=Path("tesseract.exe")),
            patch("pytesseract.image_to_data", side_effect=[primary_data, data]),
            patch("pytesseract.image_to_string", side_effect=cell_texts),
        ):
            result = read_schedule_image(payload.getvalue(), "Jordan")

        self.assertIn("Jordan - Monday - 09:00 to 16:00", result)
        self.assertIn("Jordan - Thursday - 10:00 to 18:00", result)
        self.assertIn("Jordan - Friday - 15:00 to 21:00", result)
        self.assertIn("Jordan - Saturday - 12:00 to 21:00", result)
        self.assertNotIn("Jordan - Tuesday", result)


if __name__ == "__main__":
    unittest.main()

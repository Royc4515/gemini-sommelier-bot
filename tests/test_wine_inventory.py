"""
tests/test_wine_inventory.py

The inventory block built from the cellar list (spec 011 part C). Offline:
CellarBackend.read_wines is patched.
"""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from wine_inventory import (  # noqa: E402
    EMPTY_INVENTORY, INVENTORY_UNAVAILABLE, WineInventory, format_inventory,
)


def _wine(row, winery, name, vintage="", grapes="", purpose="", opening="",
          status="Closed"):
    values = [""] * 14
    values[0], values[1], values[3], values[4] = winery, name, vintage, grapes
    values[10], values[12] = purpose, opening
    return {"row": row, "values": values, "status": status}


WINES = [
    _wine(2, "פלם", "Classico", 2021, "Cabernet", "שמירה", "Hold until 2026"),
    _wine(3, "רזיאל", "Raziel", "2022", "Syrah", "שתייה", "Ready to Drink 🍷", "Open"),
    _wine(4, "קסטל", "Grand Vin", "2015", "Merlot", "שמירה", "Hold", "Finished"),
    _wine(5, "", "Missing Winery", "2020"),
    _wine(6, "פלם", "", "2019"),
]


class FormatInventoryTests(unittest.TestCase):
    def test_keeps_todays_fields_and_labels(self):
        text = format_inventory(WINES)
        self.assertIn("1. פלם - Classico", text)
        self.assertIn("Vintage: 2021 | Grapes: Cabernet", text)   # a number vintage too
        self.assertIn("Status: Open | Purpose: שתייה", text)
        self.assertIn("המלצת פתיחה: Ready to Drink 🍷", text)
        self.assertIn("2. רזיאל - Raziel", text)

    def test_finished_and_blank_rows_are_left_out(self):
        text = format_inventory(WINES)
        self.assertNotIn("Grand Vin", text)
        self.assertNotIn("Missing Winery", text)
        self.assertNotIn("3.", text)            # only the two real bottles are numbered

    def test_blank_cells_and_short_rows_read_as_na(self):
        text = format_inventory([{"row": 2, "values": ["פלם", "Classico"], "status": ""}])
        self.assertIn("Vintage: N/A | Grapes: N/A", text)
        self.assertIn("Status: N/A | Purpose: N/A", text)

    def test_empty_cellar_says_so(self):
        self.assertEqual(format_inventory([]), EMPTY_INVENTORY)
        self.assertEqual(format_inventory([WINES[2]]), EMPTY_INVENTORY)  # all Finished

    def test_unreadable_cellar_is_not_called_empty(self):
        text = format_inventory(None)
        self.assertEqual(text, INVENTORY_UNAVAILABLE)
        self.assertNotIn("ריק", text)

    def test_no_em_dash_reaches_the_model(self):
        self.assertNotIn("—", format_inventory(WINES))
        self.assertNotIn("—", INVENTORY_UNAVAILABLE)


class WineInventoryTests(unittest.TestCase):
    def test_reads_through_cellar_backend(self):
        with patch("cellar.CellarBackend.read_wines", return_value=WINES) as read:
            text = WineInventory().get_formatted_inventory()
        read.assert_called_once()
        self.assertIn("פלם - Classico", text)

    def test_needs_no_csv_url(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WINE_CSV_URL", None)
            with patch("cellar.CellarBackend.read_wines", return_value=None):
                self.assertEqual(WineInventory().get_formatted_inventory(),
                                 INVENTORY_UNAVAILABLE)


if __name__ == "__main__":
    unittest.main()

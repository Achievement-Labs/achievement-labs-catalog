import json
import unittest
from pathlib import Path


TITLES = Path(__file__).resolve().parents[1] / "titles"


class ReportedRecipeCounts(unittest.TestCase):
    def test_idarb_cumulative_actions(self):
        title_id = "1019936697"
        data = json.loads((TITLES / title_id / "Data.json").read_text(encoding="utf-8"))
        achievements = data[title_id]["Achievements"]
        expected = {"2": 1, "3": 1, "4": 1, "5": 25, "6": 10, "7": 20,
                    "8": 10, "9": 10, "10": 20, "11": 10, "12": 20, "13": 1}
        self.assertEqual(set(achievements), set(expected))
        for achievement_id, count in expected.items():
            with self.subTest(achievement_id=achievement_id):
                self.assertEqual(list(achievements[achievement_id]),
                                 [f"Request{i}" for i in range(1, count + 1)])


if __name__ == "__main__":
    unittest.main()

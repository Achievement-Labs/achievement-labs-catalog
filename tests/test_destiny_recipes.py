import json
import unittest
from pathlib import Path


DATA = Path(__file__).resolve().parents[1] / "titles" / "247546985" / "Data.json"


class DestinyRecipes(unittest.TestCase):
    def test_restored_counter_and_score_achievement_ids(self):
        achievements = json.loads(DATA.read_text(encoding="utf-8"))["247546985"]["Achievements"]
        self.assertEqual(len(achievements), 60)
        for achievement_id, event_number, count in [("5", 4, 25), ("12", 10, 1)]:
            with self.subTest(achievement_id=achievement_id):
                requests = achievements[achievement_id]
                self.assertEqual(list(requests), [f"Request{i}" for i in range(1, count + 1)])
                event_name = f"UnlockAchievement{event_number:04d}"
                for request in requests.values():
                    self.assertEqual(request["Replacement1"]["Replacement"], event_name)
                    self.assertEqual(request["Replacement"]["Replacement"],
                                     f"Microsoft.XboxLive.T247546985.{event_name}")


if __name__ == "__main__":
    unittest.main()

import json
import unittest
from pathlib import Path


DATA = Path(__file__).resolve().parents[1] / "titles" / "699731308" / "Data.json"

# The game reports achievements by its own number, which is the Steam API number
# (Achievement_N). Pairs confirmed by user reports: sending the Xbox ID's own number
# unlocked the Xbox achievement whose Steam number it was.
REPORTED = {"39": 22, "40": 23, "52": 36, "54": 39, "65": 50}


def sent_id(request):
    return json.loads(request["DataReplacement"]["Replacement"])["baseData"]["properties"]["Id"]


class BioShockInfiniteIds(unittest.TestCase):
    def setUp(self):
        self.achievements = json.loads(DATA.read_text(encoding="utf-8"))["699731308"]["Achievements"]

    def test_reported_pairs_send_steam_numbers(self):
        for xbox_id, game_id in REPORTED.items():
            with self.subTest(xbox_id=xbox_id):
                request = self.achievements[xbox_id]["Request1"]
                self.assertEqual(sent_id(request), game_id)
                measurements = json.loads(request["DataReplacement"]["Replacement"])["baseData"]["measurements"]
                self.assertEqual(measurements["Id"], game_id)

    def test_base_game_ids_are_a_permutation(self):
        sent = [sent_id(self.achievements[str(x)]["Request1"]) for x in range(16, 96)]
        self.assertEqual(sorted(sent), list(range(1, 81)))


if __name__ == "__main__":
    unittest.main()

import json
import unittest
from pathlib import Path


TITLES = Path(__file__).resolve().parents[1] / "titles"
# Series X|S uses IDs 1-77 (live-tested). The Xbox One edition (972249091) has its own
# numbering, 1-80 without 50, 60 and 78, and must keep it.
TITLE_IDS = ("1778348973",)

# Live-tested: each event unlocks the Xbox ID it is keyed under.
TESTED = {"1": "ACH01", "50": "ACH51", "60": "ACHH11", "68": "ACHR9",
          "73": "ACHGO4", "74": "ACHGO5", "75": "ACHGO6"}


def event(requests):
    return requests["Request1"]["EventReplacement"]["Replacement"].rsplit(".", 1)[-1].removesuffix("_Event")


class GtaOnlineSeriesIds(unittest.TestCase):
    def each(self):
        for title_id in TITLE_IDS:
            with self.subTest(title_id=title_id):
                yield json.loads((TITLES / title_id / "Data.json").read_text(encoding="utf-8"))[title_id]["Achievements"]

    def test_ids_are_one_to_seventy_seven(self):
        for achievements in self.each():
            self.assertEqual(sorted(map(int, achievements)), list(range(1, 78)))

    def test_live_tested_events(self):
        for achievements in self.each():
            for xbox_id, name in TESTED.items():
                self.assertEqual(event(achievements[xbox_id]), name, xbox_id)

    def test_go_block_is_seventy_to_seventy_seven(self):
        for achievements in self.each():
            for n in range(1, 9):
                self.assertEqual(event(achievements[str(69 + n)]), f"ACHGO{n}")

    def test_xbox_one_keeps_its_own_numbering(self):
        achievements = json.loads((TITLES / "972249091" / "Data.json").read_text(encoding="utf-8"))["972249091"]["Achievements"]
        self.assertEqual(sorted(map(int, achievements)), [i for i in range(1, 81) if i not in (50, 60, 78)])
        self.assertEqual(event(achievements["51"]), "ACH51")
        self.assertEqual(event(achievements["79"]), "ACHGO7")


if __name__ == "__main__":
    unittest.main()

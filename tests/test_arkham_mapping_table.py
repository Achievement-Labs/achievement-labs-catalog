import json
import unittest
from pathlib import Path


DATA = Path(__file__).resolve().parents[1] / "titles" / "1479758055" / "Data.json"


class ArkhamMappingTable(unittest.TestCase):
    def test_all_achievement_definitions_have_distinct_internal_ids(self):
        title = json.loads(DATA.read_text(encoding="utf-8"))["1479758055"]
        mappings = title["Achievements"]
        xbox_ids = set(range(1, 118)) - {10, 13, 83, 84}
        self.assertEqual(set(map(int, mappings)), xbox_ids)
        internal_ids = [entry["Request1"]["Replacement"]["Replacement"]
                        for entry in mappings.values()]
        self.assertEqual(set(internal_ids), set(range(1, 114)))
        self.assertEqual(len(internal_ids), len(set(internal_ids)))

    def test_restored_dlc_table(self):
        mappings = json.loads(DATA.read_text(encoding="utf-8"))["1479758055"]["Achievements"]
        restored = {97: 94, 104: 95, 107: 96, 108: 98, 109: 99,
                    111: 80, 112: 82, 113: 83, 114: 85, 115: 87,
                    116: 89, 117: 91}
        for xbox_id, internal_id in restored.items():
            with self.subTest(xbox_id=xbox_id):
                self.assertEqual(mappings[str(xbox_id)]["Request1"]["Replacement"]["Replacement"],
                                 internal_id)


if __name__ == "__main__":
    unittest.main()

"""Stat-only titles: Stats editor data (Stats.json + template) without event unlock mappings."""
import json
import tempfile
import unittest
from pathlib import Path

from fixtures import STAT_TEMPLATE, add_stat_only, write_catalog, write_json
from test_build import git, record
import build
import build_mobile
import validate


class StatOnlyValidateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.titles = Path(self.tmp.name) / 'titles'
        write_catalog(self.titles)

    def tearDown(self):
        self.tmp.cleanup()

    def errors(self):
        return '\n'.join(validate.validate(self.titles))

    def test_valid_stat_only_title(self):
        add_stat_only(self.titles)
        self.assertEqual(self.errors(), '')

    def test_missing_stats_rejected(self):
        add_stat_only(self.titles, with_stats=False)
        self.assertIn('9/Stats.json: missing', self.errors())

    def test_missing_template_rejected(self):
        add_stat_only(self.titles, template=None)
        self.assertIn('9/9.json: missing', self.errors())

    def test_data_json_rejected(self):
        add_stat_only(self.titles)
        write_json(self.titles / '9' / 'Data.json', {'9': {}, 'SupportedTitleIDs': ['9']})
        self.assertIn('unexpected files for a stat-only title', self.errors())

    def test_stat_only_must_not_be_supported(self):
        add_stat_only(self.titles)
        index = json.loads((self.titles / 'index.json').read_text())
        index['SupportedTitleIDs'] = ['7', '9']
        write_json(self.titles / 'index.json', index)
        self.assertIn('SupportedTitleIDs and event title keys differ', self.errors())

    def test_stat_only_summary_keys(self):
        add_stat_only(self.titles)
        index = json.loads((self.titles / 'index.json').read_text())
        index['9']['FullySupported'] = True
        write_json(self.titles / 'index.json', index)
        self.assertIn('stat-only summary holds exactly', self.errors())
        index['9'] = {'TitleId': 9, 'TitleName': 'Nine', 'StatOnly': False}
        write_json(self.titles / 'index.json', index)
        self.assertIn('StatOnly must be true', self.errors())

    def test_stats_ordering(self):
        add_stat_only(self.titles)
        write_json(self.titles / '9' / 'Stats.json', {'SupportedTitleIDs': ['9'], '9': {'Stats': {}}})
        self.assertIn('9/Stats.json: must be exactly', self.errors())


class StatOnlyBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.titles = self.root / 'titles'
        git(self.root, 'init', '-q')
        write_catalog(self.titles)
        add_stat_only(self.titles)
        record(self.root, 'one')
        self.out = self.root / 'dist'
        self.manifest = build.build_v1(self.titles, self.out, *build.git_state(self.root, self.titles))

    def tearDown(self):
        self.tmp.cleanup()

    def test_bundle_shape(self):
        entry = self.manifest['statsTitles']['9']
        self.assertEqual(set(entry), {'revision', 'name', 'sha256', 'size', 'path'})
        self.assertEqual(entry['name'], 'Nine')
        bundle = json.loads((self.out / 'v1' / entry['path']).read_bytes())
        self.assertEqual(list(bundle), ['titleId', 'revision', 'data', 'template', 'stats'])
        self.assertEqual(bundle['titleId'], '9')
        self.assertEqual(bundle['revision'], entry['revision'])
        self.assertIsNone(bundle['data'])
        self.assertEqual(bundle['template'], STAT_TEMPLATE)
        self.assertEqual(bundle['stats'], {'Stats': {'Kills': {'Type': 'Integer'}}})

    def test_excluded_from_event_titles(self):
        written = json.loads((self.out / 'v1' / 'manifest.json').read_bytes())
        self.assertEqual(list(written['titles']), ['7'])
        self.assertEqual(list(written['statsTitles']), ['9'])

    def test_excluded_from_mobile(self):
        feed, _ = build_mobile.build_feed(self.titles, 'tag', 'digest', 'now')
        self.assertEqual(list(feed['titles']), ['7'])
        assignment = self.root / 'assignment.json'
        feed, pack, _ = build_mobile.build(self.titles, self.out, self.manifest, frozenset(), assignment)
        self.assertNotIn('9', feed['titles'])
        self.assertNotIn('9', pack['titles'])
        self.assertEqual([t for part in json.loads(assignment.read_text())['parts'] for t in part], ['7'])

    def test_manifest_unchanged_without_stat_only(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        git(root, 'init', '-q')
        write_catalog(root / 'titles')
        record(root, 'one')
        manifest = build.build_v1(root / 'titles', root / 'dist', *build.git_state(root, root / 'titles'))
        self.assertNotIn('statsTitles', manifest)


if __name__ == '__main__':
    unittest.main()

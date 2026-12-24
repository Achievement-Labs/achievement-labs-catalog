"""Build the published catalog into dist/.

python tools/build.py [--titles DIR] [--out DIR] [--no-mobile] [--check]

--check (used by CI and publish) fails instead of updating mobile/pack-assignment.json.

Writes dist/v1/manifest.json plus content-addressed dist/v1/titles/<id>.<sha12>.json
bundles, then (unless --no-mobile) the mobile feed under dist/mobile/ via build_mobile.py.
Stat-only titles (index "StatOnly": true) are listed under the manifest's separate "statsTitles"
map, never under "titles", so event clients do not discover them. Their bundle is
{"titleId","revision","data":null,"template":<string>,"stats":<object>}.
The output depends only on the checked-out commit, so two builds are byte-identical.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalog import ROOT, TITLES, dumps_canonical, dumps_compact, event_title_ids, load_index, load_stats, load_title, stat_only_ids

SCHEMA = 1


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


def git_state(root, titles):
    """Catalog revision, HEAD sha, HEAD commit time and per-title revisions.

    Revision is `git rev-list --count --first-parent HEAD` (monotonic on main). A title's revision is the
    revision of the last commit that touched titles/<id>/. CI must check out full history.
    """
    revision = int(git(root, 'rev-list', '--count', '--first-parent', 'HEAD'))
    commit = git(root, 'rev-parse', 'HEAD')
    stamp = int(git(root, 'log', '-1', '--format=%ct', 'HEAD'))
    generated = datetime.fromtimestamp(stamp, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    relative = titles.resolve().relative_to(Path(git(root, 'rev-parse', '--show-toplevel')).resolve()).as_posix()
    last = {}
    # First-parent history, with merges diffed against their first parent: a merge to main is
    # credited with the titles it brought in, on the same scale as the manifest revision.
    log = git(root, 'log', '--first-parent', '--diff-merges=first-parent', '--format=@%H', '--name-only', 'HEAD', '--', relative)
    sha = None
    for line in log.splitlines():
        if line.startswith('@'):
            sha = line[1:]
        elif line.startswith(relative + '/'):
            parts = line[len(relative) + 1:].split('/')
            if len(parts) > 1:
                last.setdefault(parts[0], sha)
    counts = {sha: int(git(root, 'rev-list', '--count', '--first-parent', sha)) for sha in set(last.values())}
    return revision, commit, generated, {tid: counts[sha] for tid, sha in last.items()}


def write_bundle(v1, tid, rev, block, template, stats):
    bundle = dumps_compact({'titleId': tid, 'revision': rev, 'data': block, 'template': template, 'stats': stats}) + b'\n'
    digest = hashlib.sha256(bundle).hexdigest()
    path = f'titles/{tid}.{digest[:12]}.json'
    (v1 / path).write_bytes(bundle)
    return {'sha256': digest, 'size': len(bundle), 'path': path}


# SignedEventCatalog.cs rejects the WHOLE manifest if any entry's size is above 64 MiB, so a title whose
# bundle is larger ships disabled (no bundle) instead. Older desktop apps then keep accepting new revisions.
DESKTOP_BUNDLE_LIMIT = 64 * 1024 * 1024


UNDER_CONSTRUCTION = Path(__file__).resolve().parent.parent / 'under-construction.json'


def load_under_construction(index, path=UNDER_CONSTRUCTION):
    """Titles shown with the "Under Construction" warning (manifest flag underConstruction; older apps ignore it)."""
    if not path.exists():
        return set()
    value = json.loads(path.read_text(encoding='utf-8'))
    ids = value.get('titleIds') if isinstance(value, dict) else None
    if value.get('schema') != 1 or not isinstance(ids, list) or not all(isinstance(i, str) and i.isdigit() for i in ids):
        raise ValueError('under-construction.json: expected {"schema":1,"label":...,"titleIds":["<id>", ...]}')
    if len(set(ids)) != len(ids):
        raise ValueError('under-construction.json: duplicate title IDs')
    unknown = sorted(set(ids) - set(event_title_ids(index)), key=int)
    if unknown:
        raise ValueError('under-construction.json: not event titles in the catalog: ' + ', '.join(unknown))
    return set(ids)


def build_v1(titles, out, revision, commit, generated, title_revisions):
    v1 = out / 'v1'
    if v1.exists():
        shutil.rmtree(v1)
    (v1 / 'titles').mkdir(parents=True)
    index = load_index(titles)
    under_construction = load_under_construction(index, Path(titles).parent / 'under-construction.json')
    entries = {}
    for tid in sorted(event_title_ids(index), key=int):
        block = load_title(titles, tid)
        rev = title_revisions.get(tid, revision)
        enabled = block.get('Enabled') is not False
        entry = {
            'revision': rev,
            'name': block.get('TitleName') or '',
            'enabled': enabled,
            'fullySupported': block.get('FullySupported') is True,
            'partiallySupported': block.get('PartiallySupported') is True,
            'achievements': len(block.get('Achievements') or {}),
        }
        if tid in under_construction:
            entry['underConstruction'] = True
        if enabled:
            template = (titles / tid / (tid + '.json')).read_bytes().decode('utf-8')
            entry.update(write_bundle(v1, tid, rev, block, template, load_stats(titles, tid)))
            if entry['size'] > DESKTOP_BUNDLE_LIMIT:
                (v1 / entry['path']).unlink()
                for key in ('sha256', 'size', 'path'):
                    del entry[key]
                entry['enabled'] = False
                print(f'warning: {tid} bundle is over the 64 MiB desktop limit; shipped disabled', file=sys.stderr)
        entries[tid] = entry
    stats_entries = {}
    for tid in sorted(stat_only_ids(index), key=int):
        rev = title_revisions.get(tid, revision)
        template = (titles / tid / (tid + '.json')).read_bytes().decode('utf-8')
        stats = load_stats(titles, tid)
        if not isinstance(stats, dict) or not template:
            raise ValueError(f'{tid}: stat-only title needs Stats.json and a template')
        stats_entries[tid] = dict({'revision': rev, 'name': index[tid].get('TitleName') or ''},
                                  **write_bundle(v1, tid, rev, None, template, stats))
    manifest = {'schema': SCHEMA, 'revision': revision, 'commit': commit, 'generatedUtc': generated, 'titles': entries}
    if stats_entries:
        # Only present when stat-only titles exist, so manifests of catalogs without them are unchanged.
        manifest['statsTitles'] = stats_entries
    (v1 / 'manifest.json').write_bytes(dumps_canonical(manifest))
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--titles', type=Path, default=TITLES)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist')
    parser.add_argument('--no-mobile', action='store_true')
    parser.add_argument('--check', action='store_true', help='fail if mobile/pack-assignment.json would change')
    args = parser.parse_args(argv)
    state = git_state(ROOT, args.titles)
    manifest = build_v1(args.titles, args.out, *state)
    enabled = sum(1 for t in manifest['titles'].values() if t['enabled'])
    print(f'v1: revision {manifest["revision"]}, {len(manifest["titles"])} titles ({enabled} enabled bundles), '
          f'{len(manifest.get("statsTitles", {}))} stat-only titles')
    if not args.no_mobile:
        import build_mobile
        build_mobile.build(args.titles, args.out, manifest, check=args.check)
    return 0


if __name__ == '__main__':
    sys.exit(main())

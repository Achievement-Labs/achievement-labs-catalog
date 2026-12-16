"""Build the mobile event feed (dist/mobile/) from titles/.

Port of the app repository's tools/mobile/publish_events.py (catalogue.json) and
tools/mobile/export_event_pack.py (EventPack.json). The output format is unchanged,
so mobile clients can read it from this repository's Pages site:

  dist/mobile/catalogue.json  {"schemaVersion":1,"upstreamRelease":...,"archiveSHA256":...,
                               "generatedAt":...,"titles":{"<id>":{"template":...,
                               "recipes":{"recipes":{"<aid>":[[{"target":...,"value":...}]]}}}}}
  dist/mobile/EventPack.json  the same shape, limited to recipes all three platforms accept.
                              This is part 1 of the offline pack; further parts are
                              EventPack-2.json, EventPack-3.json, ... in the same shape.
  dist/mobile/EventPackIndex.json  {"schema":1,"revision":N,"parts":[{"file":...,"sha256":...,
                              "size":...,"titles":<count>}, ...]} listing every part in order
                              (publish.yml signs it as EventPackIndex.json.sig).

Pack parts: mobile/pack-assignment.json (committed) records which part holds each title, so
adding titles never reshuffles existing parts. Assigned titles keep their part and order; titles
not yet assigned are appended in ascending numeric ID to the last part while it stays within
PART_LIMIT (30 MiB), otherwise a new part is opened. The builder writes newly assigned titles
back to the file; commit it. Titles that leave the pack are removed from it. Every part file
must also stay within the 32 MiB pack limit; the build fails rather than exceed it.

mobile/v2 (clients from Android 0.8.0 / iOS 0.14.0 ship no event data and read only this):
  dist/mobile/v2/index.json   {"schema":1,"revision":N,"generatedUtc":...,"titles":{"<id>":{"name":...,
                              "classification":"Supported"|"Partially supported"|"Testing","count":K,
                              "reason":null|"<why mobile cannot unlock it>", and when reason is null:
                              "revision":R,"path":"titles/<id>.<sha12>.json","sha256":...,"size":...}}}
                              publish.yml signs it as index.json.sig (same key and format as v1).
  dist/mobile/v2/titles/<id>.<sha12>.json  {"titleId","revision","template","recipes":{"recipes":{...}}},
                              fetched by a client only when that title is opened, checked against the
                              signed index's sha256 and size.
  Every event title is listed, so clients can explain why a title has no mobile actions. Mobile-only
  rules live in mobile/rules.json: "blocked" titles (with the reason shown to users) and reviewed
  "editions" whose catalog achievement IDs are remapped to Xbox IDs after each rendered event is
  checked against its reviewed signature. Per-title files stay within TITLE_LIMIT.

Differences from the legacy feed, which is built from release Events.zip assets:
  - the source is titles/ at the built commit, not a release archive;
  - upstreamRelease is "catalog-r<revision>" and archiveSHA256 is the SHA-256 of
    dist/v1/manifest.json, which identifies the exact catalog snapshot;
  - generatedAt is the commit time, so builds are reproducible;
  - like the legacy feed, catalogue.json carries only additions: titles listed in
    mobile/bundled-titles.json (the titles bundled in the app, which clients already have)
    are left out. EventPack.json carries every title that fits the pack limits.
  - the additions feed stays within the new clients' 64 MiB download limit; pack parts keep
    the 32 MiB offline import limit.

python tools/build_mobile.py [--out DIR] [--bundled PATH] [--check]   (needs dist/v1 from build.py)
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalog import ROOT, TITLES, dumps_compact, event_title_ids, is_stat_only, load_index, load_template, load_title, parse

SCID = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')
FEED_LIMIT = 64 * 1024 * 1024  # PublicSync.swift / Android public-feed download limit
PACK_LIMIT = 32 * 1024 * 1024  # Offline pack import limit on both mobile clients
PART_LIMIT = 30 * 1024 * 1024  # target size when assigning new titles to a pack part
BUNDLED = ROOT / 'mobile' / 'bundled-titles.json'
ASSIGNMENT = ROOT / 'mobile' / 'pack-assignment.json'
RULES = ROOT / 'mobile' / 'rules.json'
TITLE_LIMIT = 4 * 1024 * 1024  # per-title download limit on both mobile clients (mobile/v2)
TITLE_REQUESTS = 1000  # request limit per achievement in the clients' payload builders


def replacement_value(value):
    """mobile/v2 only: scalar Replacement values as the text they put in the payload (numbers as written, JSON for booleans)."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, (int, float)):
        return repr(value) if isinstance(value, float) else str(value)
    raise ValueError('Unsupported replacement')


def normalize(tid, block, template, max_requests=100, bodies=None, coerce=False, allow_repeat=False):
    """Same rules as publish_events.normalize: Replace-only recipes that render with this title's identity.

    max_requests: per-achievement request limit (100 for the legacy feed and packs, TITLE_REQUESTS for mobile/v2).
    bodies: optional dict filled with the rendered sample payload of each accepted request, by achievement ID.
    coerce: accept numeric and boolean Replacement values as text (mobile/v2). The legacy feed and packs keep
    string-only values, which released clients require.
    """
    if len(template.encode()) > 1024 * 1024:
        raise ValueError('Template limit')
    result = {}
    repeat_counts = {}
    achievements = block.get('Achievements', {})
    if not isinstance(achievements, dict) or len(achievements) > 10000:
        raise ValueError('Achievement limit')
    for aid, entry in achievements.items():
        if not re.fullmatch(r'[0-9]{1,10}', aid):
            continue
        try:
            first = next(iter(entry.values()))
            requests = [entry] if 'ReplacementType' in first else list(entry.values())
            if not 0 < len(requests) <= max_requests:
                raise ValueError('Request limit')
            normalized = []
            rendered = []
            counts = []
            for request in requests:
                body = template
                operations = []
                repeat = 1
                saw_repeat = False
                if not 0 < len(request) <= 100:
                    raise ValueError('Operation limit')
                for op in request.values():
                    if op.get('ReplacementType') == 'Repeat':
                        count = op.get('Count')
                        if (not allow_repeat or saw_repeat or set(op) != {'ReplacementType', 'Count'}
                                or isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 2000):
                            raise ValueError('Invalid Repeat operation')
                        repeat, saw_repeat = count, True
                        continue
                    target, value = op['Target'], op['Replacement']
                    if coerce:
                        value = replacement_value(value)
                    if op['ReplacementType'] != 'Replace' or not isinstance(target, str) or not target or target not in body or not isinstance(value, str):
                        raise ValueError('Unsupported replacement')
                    if len(body) + body.count(target) * (len(value) - len(target)) > 2 * 1024 * 1024:
                        raise ValueError('Expansion limit')
                    body = body.replace(target, value)
                    operations.append({'target': target, 'value': value})
                if not operations:
                    raise ValueError('Empty replacement request')
                for target, value in {'REPLACESEQ': '1', 'REPLACETIME': '2026-10-17T00:00:00.000Z', 'REPLACEXUID': '0',
                                      'REPLACESESSIONGUID': '00000000-0000-0000-0000-000000000001'}.items():
                    body = body.replace(target, value)
                if re.search(r'REPLACE[A-Z0-9_]+', body):
                    raise ValueError('Unresolved placeholder')
                base = parse(body.encode())['data']['baseData']
                if str(base['titleId']) != tid or not SCID.fullmatch(base['serviceConfigId']):
                    raise ValueError('Wrong identity')
                normalized.append(operations)
                rendered.append(body)
                counts.append(repeat)
            if sum(counts) > (2000 if allow_repeat else max_requests):
                raise ValueError('Send limit')
            result[aid] = normalized
            if any(count != 1 for count in counts):
                repeat_counts[aid] = counts
            if bodies is not None:
                bodies[aid] = rendered
        except (KeyError, TypeError, ValueError, StopIteration, AttributeError):
            continue
    if not result:
        raise ValueError('No supported recipes')
    normalized = {'template': template, 'recipes': {'recipes': result}}
    if allow_repeat:
        normalized['repeats'] = repeat_counts
    return normalized


def build_feed(titles, tag, digest, generated, reserved=frozenset()):
    index = load_index(titles)
    if list(index)[-1] != 'SupportedTitleIDs':
        raise ValueError('SupportedTitleIDs must remain last')
    result = {}
    skipped = 0
    for tid in dict.fromkeys(map(str, index['SupportedTitleIDs'])):
        if tid in reserved or is_stat_only(index.get(tid)):
            continue  # stat-only titles have no unlock recipes and are never mobile event titles
        try:
            if not re.fullmatch(r'[0-9]{1,10}', tid) or index[tid].get('Enabled') is False:
                raise ValueError('Disabled/invalid')
            result[tid] = normalize(tid, load_title(titles, tid), load_template(titles, tid))
        except (KeyError, TypeError, ValueError, UnicodeError, OSError):
            skipped += 1
    return {'schemaVersion': 1, 'upstreamRelease': tag, 'archiveSHA256': digest, 'generatedAt': generated, 'titles': result}, skipped


def event_pack(feed):
    """Same filter as export_event_pack.export: conservative limits accepted by all platforms."""
    pack = json.loads(json.dumps(feed))
    skipped = 0
    for title in list(pack['titles']):
        value = pack['titles'][title]
        recipes = value['recipes']['recipes']
        for achievement in list(recipes):
            requests = recipes[achievement]
            compatible = len(requests) <= 20 and sum(map(len, requests)) <= 100
            for operations in requests:
                body = value['template']
                for op in operations:
                    body = body.replace(op['target'], op['value'])
                for target, replacement in {'REPLACESEQ': '1', 'REPLACETIME': '2026-01-01T00:00:00Z', 'REPLACEXUID': '0',
                                            'REPLACESESSIONGUID': '00000000-0000-0000-0000-000000000001'}.items():
                    body = body.replace(target, replacement)
                payload = json.loads(body)
                base = payload.get('data', {}).get('baseData', {})
                compatible = compatible and payload.get('name', '').startswith('Microsoft.XboxLive.T' + title + '.') and bool(base.get('name'))
            if not compatible:
                del recipes[achievement]
        if not recipes:
            del pack['titles'][title]
            skipped += 1
    return pack, skipped


def encode(value, limit=PACK_LIMIT):
    data = json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    if len(data) > limit:
        raise ValueError(f'Feed is {len(data)} bytes, over the {limit}-byte limit')
    return data


def part_name(number):
    return 'EventPack.json' if number == 1 else f'EventPack-{number}.json'


def load_assignment(path):
    if not path.exists():
        return []
    value = parse(path.read_bytes())
    parts = value.get('parts') if isinstance(value, dict) else None
    if value.get('schema') != 1 or not isinstance(parts, list) or not all(isinstance(p, list) for p in parts):
        raise ValueError(f'{path.name}: expected {{"schema":1,"parts":[[...], ...]}}')
    seen = [t for part in parts for t in part]
    if not all(isinstance(t, str) and re.fullmatch(r'[0-9]{1,10}', t) for t in seen) or len(seen) != len(set(seen)):
        raise ValueError(f'{path.name}: title IDs must be unique numeric strings')
    return parts


def dump_assignment(parts):
    return (json.dumps({'schema': 1, 'parts': parts}, indent=2) + '\n').encode('utf-8')


def assign_parts(titles, previous, part_limit=PART_LIMIT):
    """Stable assignment of pack titles ({id: compact title bytes}, in feed order) to parts.

    Previously assigned titles keep their part and order (titles no longer in the pack are
    dropped); new titles go in ascending numeric ID into the last part while it stays within
    part_limit, else into a new part. Sizes count each title's `"id":value,` bytes.
    """
    parts = [[t for t in part if t in titles] for part in previous]
    while parts and not parts[-1]:
        parts.pop()
    assigned = {t for part in parts for t in part}
    def cost(t):
        return len(json.dumps(t)) + 2 + titles[t]
    used = sum(cost(t) for t in parts[-1]) if parts else 0
    for tid in sorted((t for t in titles if t not in assigned), key=int):
        if not parts or (parts[-1] and used + cost(tid) > part_limit):
            parts.append([])
            used = 0
        parts[-1].append(tid)
        used += cost(tid)
    return parts


def load_bundled(path=BUNDLED):
    if not path.exists():
        return frozenset()
    ids = parse(path.read_bytes())['bundledTitleIds']
    if not all(isinstance(t, str) and re.fullmatch(r'[0-9]{1,10}', t) for t in ids):
        raise ValueError('bundledTitleIds must be numeric strings')
    return frozenset(ids)


def build(titles, out, manifest, reserved=None, assignment=ASSIGNMENT, part_limit=PART_LIMIT, hard_limit=PACK_LIMIT,
          check=False, feed_limit=FEED_LIMIT):
    """Write catalogue.json, the pack parts and EventPackIndex.json; returns (feed, pack, index).

    `pack` is the whole offline pack (all parts merged). New part assignments are written back
    to `assignment` (mobile/pack-assignment.json), which must be committed. With check=True (CI and
    publish) the file is never written: a change raises ValueError instead.
    """
    reserved = load_bundled() if reserved is None else reserved
    digest = hashlib.sha256((out / 'v1' / 'manifest.json').read_bytes()).hexdigest()
    tag = 'catalog-r' + str(manifest['revision'])
    full, _ = build_feed(titles, tag, digest, manifest['generatedUtc'])
    feed = dict(full, titles={tid: value for tid, value in full['titles'].items() if tid not in reserved})
    skipped = sum(1 for tid in event_title_ids(load_index(titles)) if tid not in reserved) - len(feed['titles'])
    # As in export_event_pack.py, the pack is built from every title, not only additions.
    pack, pack_skipped = event_pack(full)
    sizes = {tid: len(json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))
             for tid, value in pack['titles'].items()}
    previous = load_assignment(assignment)
    parts = assign_parts(sizes, previous, part_limit)
    if parts != previous and check:
        raise ValueError(f'{assignment.name} is out of date (new or removed pack titles). Run '
                         f'"python tools/build.py" locally and commit mobile/pack-assignment.json.')
    if parts != previous:
        assignment.parent.mkdir(parents=True, exist_ok=True)
        assignment.write_bytes(dump_assignment(parts))
        print(f'mobile: updated {assignment.name}; commit it so pack parts stay stable')
    mobile = out / 'mobile'
    mobile.mkdir(parents=True, exist_ok=True)
    for stale in mobile.glob('EventPack-*.json'):
        stale.unlink()
    (mobile / 'catalogue.json').write_bytes(encode(feed, feed_limit))
    entries = []
    for number, part in enumerate(parts or [[]], 1):
        data = encode(dict(pack, titles={tid: pack['titles'][tid] for tid in part}), hard_limit)
        (mobile / part_name(number)).write_bytes(data)
        if len(data) > part_limit:
            print(f'mobile: warning: {part_name(number)} is {len(data)} bytes, above the {part_limit}-byte part target '
                  f'(its assigned titles are kept; new titles go to later parts)')
        entries.append({'file': part_name(number), 'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data),
                        'titles': len(part)})
    index = {'schema': 1, 'revision': manifest['revision'], 'parts': entries}
    (mobile / 'EventPackIndex.json').write_bytes((json.dumps(index, indent=2) + '\n').encode('utf-8'))
    build_titles(titles, out, manifest)
    build_titles(titles, out, manifest, version=3)
    print(f'mobile: catalogue.json {len(feed["titles"])} titles ({skipped} skipped); '
          f'EventPack {len(pack["titles"])} titles in {len(entries)} part(s) ({pack_skipped} dropped by pack limits): '
          + ', '.join(f'{e["file"]} {e["titles"]} titles {e["size"]} bytes' for e in entries))
    return feed, pack, index


CLASSIFICATIONS = (('FullySupported', 'Supported'), ('PartiallySupported', 'Partially supported'))
DISABLED = 'Event actions are disabled in the source catalogue.'
NO_RECIPES = 'No deterministic recipes passed the mobile payload checks.'
TOO_LARGE = 'This title\'s event data is too large for the mobile apps.'
EDITION_CHANGED = 'Edition event data changed; the reviewed mobile mapping needs an update.'


def load_rules(path=RULES):
    if not path.exists():
        return {'blocked': {}, 'editions': {}}
    rules = parse(path.read_bytes())
    blocked, editions = rules.get('blocked'), rules.get('editions')
    if rules.get('schema') != 1 or not isinstance(blocked, dict) or not isinstance(editions, dict):
        raise ValueError(f'{path.name}: expected {{"schema":1,"blocked":{{...}},"editions":{{...}}}}')
    for tid, reason in blocked.items():
        if not re.fullmatch(r'[0-9]{1,10}', tid) or not isinstance(reason, str) or not reason:
            raise ValueError(f'{path.name}: blocked entries map a numeric title ID to a reason')
    for tid, edition in editions.items():
        entries = edition.get('Entries') if isinstance(edition, dict) else None
        if not re.fullmatch(r'[0-9]{1,10}', tid) or not isinstance(entries, list) or not entries:
            raise ValueError(f'{path.name}: edition {tid} needs Entries')
        catalog_ids = {e['CatalogId'] for e in entries}
        xbox_ids = {e['XboxId'] for e in entries}
        if len(catalog_ids) != len(entries) or len(xbox_ids) != len(entries):
            raise ValueError(f'{path.name}: edition {tid} has duplicate reviewed IDs')
    return rules


def signature(body):
    """The reviewed identity of a rendered event (as in the app repo's mobile/tools/prepare_catalogue.py)."""
    event = json.loads(body)
    base = event['data']['baseData']
    return {'Event': event['name'], 'BaseName': base.get('name'), 'TitleId': str(base['titleId']),
            'Scid': base['serviceConfigId'], 'Properties': base.get('properties'), 'Measurements': base.get('measurements')}


def route_edition(tid, block, recipes, bodies, edition):
    """Key an edition's recipes by Xbox achievement ID once every rendered event matches its review."""
    entries = edition['Entries']
    actual = set(block.get('Achievements', {}))
    legacy = {e['CatalogId']: e for e in entries}
    corrected = {e['XboxId']: e for e in entries}
    if actual == set(legacy):
        routes = legacy
    elif actual == set(corrected):
        routes = corrected
    else:
        raise ValueError('Edition catalogue IDs changed; mapping needs review.')
    if set(recipes) != set(routes):
        raise ValueError(EDITION_CHANGED)
    result = {}
    for aid, requests in recipes.items():
        if [signature(body) for body in bodies[aid]] != routes[aid]['Expected']:
            raise ValueError('Edition event differs from reviewed mapping.')
        result[routes[aid]['XboxId']] = requests
    return result


def classification(summary):
    return next((label for key, label in CLASSIFICATIONS if summary.get(key) is True), 'Testing')


def build_titles(titles, out, manifest, rules=None, title_limit=TITLE_LIMIT, version=2):
    """Write a signed per-title mobile feed; v3 adds per-request repeat counts."""
    rules = load_rules() if rules is None else rules
    index = load_index(titles)
    supported = {str(t) for t in index['SupportedTitleIDs']}
    v2 = out / 'mobile' / f'v{version}'
    if v2.exists():
        for stale in sorted(v2.rglob('*'), reverse=True):
            stale.unlink() if stale.is_file() else stale.rmdir()
    (v2 / 'titles').mkdir(parents=True, exist_ok=True)
    entries = {}
    for tid in sorted(event_title_ids(index), key=int):
        summary = index[tid]
        entry = {'name': summary.get('TitleName') or manifest['titles'].get(tid, {}).get('name') or '', 'classification': classification(summary), 'count': 0, 'reason': None}
        entries[tid] = entry
        if tid in rules['blocked']:
            entry['reason'] = rules['blocked'][tid]
            continue
        if summary.get('Enabled') is False or tid not in supported:
            entry['reason'] = DISABLED
            continue
        block = load_title(titles, tid)
        bodies = {}
        try:
            normalized = normalize(tid, block, load_template(titles, tid), TITLE_REQUESTS, bodies,
                                   coerce=True, allow_repeat=version >= 3)
            recipes = normalized['recipes']['recipes']
            if tid in rules['editions']:
                if version >= 3 and normalized['repeats']:
                    raise ValueError('Edition repeat routing needs review')
                recipes = route_edition(tid, block, recipes, bodies, rules['editions'][tid])
        except (KeyError, TypeError, ValueError, UnicodeError, OSError) as error:
            entry['reason'] = str(error) if str(error).startswith(('Edition', 'This edition')) else NO_RECIPES
            continue
        revision = manifest['titles'].get(tid, {}).get('revision', manifest['revision'])
        title_file = {'titleId': tid, 'revision': revision, 'template': normalized['template'],
                      'recipes': {'recipes': recipes}}
        if version >= 3:
            title_file['recipes']['repeats'] = normalized['repeats']
        data = dumps_compact(title_file) + b'\n'
        if len(data) > title_limit:
            entry['reason'] = TOO_LARGE
            continue
        digest = hashlib.sha256(data).hexdigest()
        path = f'titles/{tid}.{digest[:12]}.json'
        (v2 / path).write_bytes(data)
        entry.update(count=len(recipes), revision=revision, path=path, sha256=digest, size=len(data))
    result = {'schema': version - 1, 'revision': manifest['revision'], 'generatedUtc': manifest['generatedUtc'], 'titles': entries}
    (v2 / 'index.json').write_bytes((json.dumps(result, indent=1, ensure_ascii=False) + '\n').encode('utf-8'))
    ready = sum(1 for e in entries.values() if e['reason'] is None)
    print(f'mobile/v{version}: {ready} of {len(entries)} titles with mobile recipes '
          f'({sum(e["count"] for e in entries.values())} achievements); '
          f'{sum(e.get("size", 0) for e in entries.values())} bytes of title files')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--titles', type=Path, default=TITLES)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist')
    parser.add_argument('--bundled', type=Path, default=BUNDLED, help='JSON {"bundledTitleIds":[...]} left out of catalogue.json')
    parser.add_argument('--assignment', type=Path, default=ASSIGNMENT, help='committed pack part assignment')
    parser.add_argument('--check', action='store_true', help='fail instead of updating the assignment file (CI)')
    args = parser.parse_args(argv)
    manifest = parse((args.out / 'v1' / 'manifest.json').read_bytes())
    reserved = load_bundled(args.bundled)
    build(args.titles, args.out, manifest, reserved, args.assignment, check=args.check)
    return 0


if __name__ == '__main__':
    sys.exit(main())

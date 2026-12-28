"""Score the existing AIR HTTP-client evidence against independent human labels.

Never runs code from the sampled projects. Input labels must be finalized by
the two reviewers before scoring. Write aggregate numbers, not held-out misses.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from make_sample import git, repository_path, repositories

HERE = Path(__file__).resolve().parent


def site(row):
    return row['file'], row['line'], row['column']


def flatten(rows, field):
    entries = {}
    for record in rows:
        for label in record[field]:
            key = record['repo'], record['file'], label['line'], label['column']
            if key in entries:
                raise ValueError(f'duplicate {field} label: {key}')
            entries[key] = label
    return entries


def load_labels(path, manifest):
    rows = json.loads(path.read_text(encoding='utf-8'))
    expected = {(x['repo'], x['revision'], x['role'], x['file']) for x in manifest}
    observed = {(x['repo'], x['revision'], x['role'], x['file']) for x in rows}
    if expected != observed or len(rows) != len(expected) or not all(x['reviewed'] for x in rows):
        raise ValueError(f'{path}: each manifest file must be independently reviewed exactly once')
    return rows


def disagreements(first, second):
    fields = ('library', 'method', 'url_kind', 'path', 'base')
    def classifications(rows):
        result = {}
        for category in ('sites', 'lookalikes', 'out_of_scope', 'ambiguous'):
            for key, label in flatten(rows, category).items():
                if key in result:
                    raise ValueError(f'contradictory label categories: {key}')
                result[key] = (category, *(label.get(k) for k in fields)) if category == 'sites' else (category,)
        return result
    a, b = classifications(first), classifications(second)
    keys = a.keys() | b.keys()
    differences = sum(a.get(k) != b.get(k) for k in keys)
    return {'disagreements': differences, 'sites_in_union': len(keys),
            'rate': ratio(differences, len(keys))}


def ratio(n, d):
    return n / d if d else None


def score(rows, evidence):
    truth = flatten(rows, 'sites')
    negatives = flatten(rows, 'lookalikes')
    ignored = set(flatten(rows, 'out_of_scope')) | set(flatten(rows, 'ambiguous'))
    if set(truth) & (set(negatives) | ignored) or set(negatives) & ignored:
        raise ValueError('contradictory label categories')
    files = {(x['repo'], x['file']) for x in rows}
    predicted = {}
    for repo, block in evidence.items():
        for call in block['calls']:
            key = (repo, *site(call))
            if key in ignored or key[:2] not in files:
                continue
            record = {'method': call.get('method'), 'path': call['path'],
                              'url_kind': ('dynamic' if any(mark in (call.get('note') or '') for mark in
                                                     ('dynamic URL prefix', 'base URL not statically resolved'))
                                           else 'template' if '{param}' in call['path'] else 'literal')}
            if key not in predicted:
                predicted[key] = record
            elif predicted[key] != record:
                predicted[key] = {'method': None, 'path': None, 'url_kind': 'dynamic'}
        for call in block['coverage']['unresolved_calls']:
            key = (repo, *site(call))
            if key not in ignored and key[:2] in files:
                predicted.setdefault(key, {'method': call.get('method'), 'path': None, 'url_kind': 'dynamic'})
    matched = truth.keys() & predicted.keys()
    known_methods = {k for k in matched if truth[k]['method'] != 'dynamic'}
    known_urls = {k for k in matched if truth[k]['path'] is not None}
    method_correct = sum(truth[k]['method'] == predicted[k]['method'] for k in known_methods)
    url_correct = sum(truth[k]['path'] == predicted[k]['path'] for k in known_urls)
    dynamic = sum(x['url_kind'] == 'dynamic' for x in predicted.values())
    dynamic_truth = {k for k in matched if truth[k]['url_kind'] == 'dynamic'}
    fp = len(negatives.keys() & predicted.keys())
    return {
        'reviewed_files': len(files), 'labelled_calls': len(truth), 'predicted_calls': len(predicted),
        'matched_sites': len(matched), 'precision': ratio(len(matched), len(predicted)),
        'recall': ratio(len(matched), len(truth)), 'method_correct': method_correct,
        'method_eligible': len(known_methods), 'method_accuracy': ratio(method_correct, len(known_methods)),
        'url_correct': url_correct, 'url_eligible': len(known_urls),
        'url_accuracy': ratio(url_correct, len(known_urls)),
        'dynamic_predictions': dynamic, 'dynamic_share': ratio(dynamic, len(predicted)),
        'dynamic_label_accuracy': ratio(sum(predicted[k]['url_kind'] == 'dynamic' for k in dynamic_truth), len(dynamic_truth)),
        'lookalikes': len(negatives), 'lookalike_fp': fp, 'lookalike_fpr': ratio(fp, len(negatives)),
        'ignored_sites': len(ignored),
    }


def extract(source, repo):
    env = dict(os.environ, PYTHONPATH=str(source.resolve()))
    code = 'import json,sys; from pathlib import Path; from aletheore.http_client_calls import map_http_clients; print(json.dumps(map_http_clients(Path(sys.argv[1]), {"checked": False, "endpoints": []})))'
    return json.loads(subprocess.check_output([sys.executable, '-c', code, str(repo)], env=env, text=True))


def fingerprint(source):
    digest = hashlib.sha256()
    for path in sorted(source.rglob('*.py')):
        digest.update(str(path.relative_to(source)).encode() + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--first', type=Path, required=True)
    parser.add_argument('--second', type=Path, required=True)
    parser.add_argument('--truth', type=Path, required=True)
    parser.add_argument('--baseline-src', type=Path, required=True)
    parser.add_argument('--candidate-src', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--role', choices=['dev', 'held', 'all'], default='all')
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit('Refusing to overwrite a recorded benchmark. Preserve the first held-out result.')
    manifest = json.loads(args.manifest.read_text())
    if len(manifest) < 100 or len({x['repo'] for x in manifest}) < 5:
        raise SystemExit('Need at least 100 sampled files from five pinned repositories.')
    roles = {'dev', 'held'} if args.role == 'all' else {args.role}
    selected_manifest = [x for x in manifest if x['role'] in roles]
    first, second, truth = (load_labels(path, selected_manifest) for path in (args.first, args.second, args.truth))
    if args.role == 'all' and len(flatten(truth, 'lookalikes')) < 200:
        raise SystemExit('Need at least 200 independently reviewed non-HTTP lookalikes.')
    selected = truth
    output = {'first_second_disagreement': disagreements(first, second), 'roles': sorted(roles),
              'baseline_source_sha256': fingerprint(args.baseline_src),
              'candidate_source_sha256': fingerprint(args.candidate_src),
              'manifest_sha256': hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
              'truth_sha256': hashlib.sha256(args.truth.read_bytes()).hexdigest(), 'scores': {}}
    for label, source in (('baseline', args.baseline_src), ('candidate', args.candidate_src)):
        blocks = {}
        for role, name, revision in repositories():
            if role not in roles:
                continue
            repo = repository_path(args.root, name)
            if git(repo, 'rev-parse', 'HEAD') != revision or git(repo, 'status', '--porcelain'):
                raise ValueError(f'{name}: requires clean checkout at {revision}')
            blocks[name] = extract(source, repo)
        output['scores'][label] = {
            role: score([x for x in selected if x['role'] == role], blocks) for role in sorted(roles)
        }
        output['scores'][label]['by_repo'] = {
            name: score([x for x in selected if x['repo'] == name], {name: block})
            for name, block in blocks.items()
        }
    # An exclusive create protects the first saved result at the named path.
    with args.output.open('x') as file:
        json.dump(output, file, indent=2)
        file.write('\n')
    print(json.dumps(output, indent=2))


if __name__ == '__main__':
    main()

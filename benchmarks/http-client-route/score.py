#!/usr/bin/env python3
"""Score client-call extraction and route candidates across pinned repositories."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess  # nosec B404 - literal argv only; no shell execution
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = Path(os.environ.get('ALETHEORE_SRC') or HERE.parents[1] / 'src')
sys.path.insert(0, str(SRC))
from aletheore.http_client_calls import _iter_source_files, map_http_clients  # noqa: E402

_NAME = re.compile(r'^[A-Za-z0-9_.-]+$')
_REPO = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
_SHA = re.compile(r'^[0-9a-f]{40}$')
_PARAM = re.compile(r'\{[^{}]*\}|(?<=/):[A-Za-z_]\w*')


def normalized(path: str) -> str:
    """Normalize common route parameter spellings without changing literals."""
    return _PARAM.sub('{}', path)


def corpus_entries() -> list[tuple[str, str, str, Path]]:
    entries = []
    for row in (line.split() for line in (HERE / 'corpus.txt').read_text().splitlines()
                if line.strip() and not line.lstrip().startswith('#')):
        if len(row) != 4:
            raise SystemExit('corpus.txt rows must be: name owner/repo commit truth.json')
        name, repo, sha, truth_file = row
        if not (_NAME.fullmatch(name) and _REPO.fullmatch(repo) and _SHA.fullmatch(sha)
                and _NAME.fullmatch(truth_file)):
            raise SystemExit(f'corpus.txt contains an invalid entry: {row}')
        entries.append((name, repo, sha, HERE / truth_file))
    if not entries:
        raise SystemExit('corpus.txt has no entries')
    if len({row[0] for row in entries}) != len(entries):
        raise SystemExit('corpus.txt names must be unique')
    return entries


def ensure_checkout(root: Path, name: str, repo: str, sha: str) -> Path:
    git = shutil.which('git')
    if git is None:
        raise SystemExit('git is required')
    path = root / name
    if not path.exists():
        subprocess.run([git, 'clone', '-q', '--filter=blob:none', f'https://github.com/{repo}.git', str(path)],
                       check=True)  # nosec B603 - validated repository slug, fixed arguments
    subprocess.run([git, '-C', str(path), 'checkout', '-q', '--detach', sha], check=True)  # nosec B603 - fixed git arguments, pinned sha
    actual = subprocess.run([git, '-C', str(path), 'rev-parse', 'HEAD'], check=True, capture_output=True,  # nosec B603 - fixed git arguments
                            text=True).stdout.strip()  # nosec B603 - fixed git arguments  # nosec B603 - fixed git arguments
    if actual != sha:
        raise SystemExit(f'{name}: checkout {actual} does not match pinned {sha}')
    return path


def verify_checkout(repo: Path, revision: str, truth: dict, sources: set[str]) -> None:
    """Tie a full checkout to HEAD, or a source-only input to pinned Git blobs."""
    git = shutil.which('git')
    if git and (repo / '.git').exists():
        actual = subprocess.run([git, '-C', str(repo), 'rev-parse', 'HEAD'], check=True, capture_output=True,  # nosec B603 - fixed git arguments
                                text=True).stdout.strip()
        if actual != revision:
            raise SystemExit(f'{repo}: checkout {actual} does not match pinned {revision}')
    else:
        present = {path.relative_to(repo).as_posix() for path in _iter_source_files(repo)}
        if present != sources:
            raise SystemExit(f'{repo}: source-only checkout must contain exactly the reviewed source files')
    blobs = truth.get('source_blobs', {})
    if not sources.issubset(blobs):
        raise SystemExit(f'{repo}: truth file must pin Git blob hashes for every reviewed source')
    for source in sources:
        data = (repo / source).read_bytes()
        header = f'blob {len(data)}\0'.encode()
        actual_blob = hashlib.sha1(header + data, usedforsecurity=False).hexdigest()
        if actual_blob != blobs[source]:
            raise SystemExit(f'{repo / source}: content does not match pinned Git blob {blobs[source]}')


def score(repo: Path, truth_path: Path, revision: str) -> dict:
    truth = json.loads(truth_path.read_text())
    if truth['revision'] != revision:
        raise SystemExit(f'{truth_path.name} and corpus.txt revisions differ')
    sources = truth.get('sources') or [truth.get('source')]
    sources = {source for source in sources if source}
    if not sources:
        raise SystemExit(f'{truth_path.name} must identify at least one reviewed source file')
    verify_checkout(repo, revision, truth, sources)
    expected = {}
    for row in truth['calls']:
        source = row.get('source', next(iter(sources)) if len(sources) == 1 else None)
        if source not in sources:
            raise SystemExit(f'{truth_path.name}: call source {source!r} is not in sources')
        key = (source, row['line'], row['method'], normalized(row['path']))
        if key in expected:
            raise SystemExit(f'{truth_path.name}: duplicate labeled call {key}')
        expected[key] = row
    endpoints = []
    for index, row in enumerate(truth['calls'], start=1):
        key = (row['method'], row['route'])
        if key not in {(endpoint['method'], endpoint['path']) for endpoint in endpoints}:
            endpoints.append({'method': row['method'], 'path': row['route'],
                              'file': 'independently reviewed API route', 'line': index})
    result = map_http_clients(repo, {'checked': True, 'endpoints': endpoints})
    predicted = {}
    for call in result['calls']:
        if call['file'] not in sources:
            continue
        key = (call['file'], call['line'], call['method'], normalized(call['path']))
        predicted.setdefault(key, []).append(call)
    expected_keys, predicted_keys = set(expected), set(predicted)
    exact = expected_keys & predicted_keys
    expected_edges = {(source, row['line'], row['method'], normalized(row['path']), normalized(row['route']))
                      for (source, _, _, _), row in expected.items()}
    candidate_edges = {(link['call_file'], link['call_line'], link['method'], normalized(link['literal_path']),
                        normalized(link['endpoint_path']))
                       for link in result['matches'] if link['call_file'] in sources}
    covered_edges = expected_edges & candidate_edges
    extra_edges = sorted(candidate_edges - expected_edges)
    unresolved = [item for item in result['coverage']['unresolved_calls'] if item['file'] in sources]
    expected_unresolved = {
        (row.get('source', next(iter(sources)) if len(sources) == 1 else None), row['line'])
        for row in truth.get('expected_unresolved', [])
    }
    if any(source not in sources for source, _ in expected_unresolved):
        raise SystemExit(f'{truth_path.name}: unresolved call source is not in sources')
    visible_unresolved = {(item['file'], item['line']) for item in unresolved}
    observed_expected_unresolved = expected_unresolved & visible_unresolved
    return {
        'repository_revision': revision,
        'reviewed_source_files': sorted(sources),
        'reviewed_call_sites': len(expected_keys),
        'detected_call_sites': len(predicted_keys),
        'exact_call_sites': len(exact),
        'call_precision': len(exact) / len(predicted_keys) if predicted_keys else None,
        'call_recall': len(exact) / len(expected_keys) if expected_keys else None,
        'missing_calls': [expected[key] for key in sorted(expected_keys - predicted_keys)],
        'extra_calls': [call for key in sorted(predicted_keys - expected_keys) for call in predicted[key]],
        'reviewed_calls_with_route_candidate': len(covered_edges),
        'route_candidate_recall': len(covered_edges) / len(expected_edges) if expected_edges else 0.0,
        'candidate_links': len(candidate_edges),
        'additional_compatible_candidates': extra_edges,
        'unresolved_calls': unresolved,
        'expected_unresolved_sites': len(expected_unresolved),
        'observed_expected_unresolved_sites': len(observed_expected_unresolved),
        'unresolved_evidence_recall': (len(observed_expected_unresolved) / len(expected_unresolved)
                                       if expected_unresolved else 1.0),
        'skipped_files': [item for item in result['coverage']['skipped_files'] if item['path'] in sources],
    }


def repo_overrides(values: list[str], entries: list[tuple[str, str, str, Path]]) -> dict[str, Path]:
    if len(values) == 1 and '=' not in values[0] and len(entries) == 1:
        return {entries[0][0]: Path(values[0])}
    result = {}
    for value in values:
        name, sep, path = value.partition('=')
        if not sep or not _NAME.fullmatch(name) or not path:
            raise SystemExit('--repo must be NAME=PATH (a bare path is accepted for a one-entry corpus)')
        result[name] = Path(path)
    unknown = set(result) - {row[0] for row in entries}
    if unknown:
        raise SystemExit(f'unknown corpus names in --repo: {sorted(unknown)}')
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', action='append', default=[],
                        help='use an existing checkout as NAME=PATH; repeat for multiple projects')
    parser.add_argument('--corpus', default=str(Path.home() / 'dev' / 'http-client-route-corpus'),
                        help='directory for fetching pinned source repositories')
    parser.add_argument('--json', help='write complete per-call results as JSON')
    args = parser.parse_args()
    entries = corpus_entries()
    overrides = repo_overrides(args.repo, entries)
    def format_metric(value: float | None) -> str:
        return f'{value:.3f}' if value is not None else 'n/a'
    results = []
    for name, upstream, sha, truth_path in entries:
        repo = overrides.get(name) or ensure_checkout(Path(args.corpus), name, upstream, sha)
        result = score(repo, truth_path, sha)
        results.append({'name': name, 'upstream': upstream, **result})
        print(f"{name} @ {sha}")
        if result['reviewed_call_sites']:
            print(f"  call sites: {result['exact_call_sites']}/{result['reviewed_call_sites']} exact; "
                  f"precision {format_metric(result['call_precision'])}; "
                  f"recall {format_metric(result['call_recall'])}")
            print(f"  route candidate recall: {result['reviewed_calls_with_route_candidate']}/"
                  f"{result['reviewed_call_sites']} ({format_metric(result['route_candidate_recall'])}); "
                  f"candidate links: {result['candidate_links']}; extra compatible: "
                  f"{len(result['additional_compatible_candidates'])}")
        else:
            print('  no statically resolvable call labels; scored only reviewed unresolved evidence')
        print(f"  unresolved: {len(result['unresolved_calls'])}; skipped: {len(result['skipped_files'])}")
        if result['expected_unresolved_sites']:
            print(f"  reviewed dynamic sites retained as unresolved: "
                  f"{result['observed_expected_unresolved_sites']}/{result['expected_unresolved_sites']}")
    total_expected = sum(item['reviewed_call_sites'] for item in results)
    total_predicted = sum(item['detected_call_sites'] for item in results)
    total_exact = sum(item['exact_call_sites'] for item in results)
    total_linked = sum(item['reviewed_calls_with_route_candidate'] for item in results)
    total_expected_unresolved = sum(item['expected_unresolved_sites'] for item in results)
    total_visible_unresolved = sum(item['observed_expected_unresolved_sites'] for item in results)
    aggregate_precision = total_exact / total_predicted if total_predicted else None
    aggregate_recall = total_exact / total_expected if total_expected else None
    aggregate_route_recall = total_linked / total_expected if total_expected else None

    print(f"aggregate: {total_exact}/{total_expected} exact; "
          f"precision {format_metric(aggregate_precision)}; "
          f"recall {format_metric(aggregate_recall)}; "
          f"route candidate recall {format_metric(aggregate_route_recall)}")
    if total_expected_unresolved:
        print(f"reviewed dynamic sites retained as unresolved: "
              f"{total_visible_unresolved}/{total_expected_unresolved}")
    if args.json:
        Path(args.json).write_text(json.dumps({'projects': results}, indent=2) + '\n')
    return 0 if all(item['call_recall'] in {None, 1.0} and item['unresolved_evidence_recall'] == 1.0
                    for item in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())

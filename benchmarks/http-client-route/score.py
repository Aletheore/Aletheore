#!/usr/bin/env python3
"""Score HTTP call extraction and contract-candidate coverage on a pinned real client."""
from __future__ import annotations

import argparse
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
from aletheore.http_client_calls import map_http_clients  # noqa: E402

_NAME = re.compile(r'^[A-Za-z0-9_.-]+$')
_REPO = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
_SHA = re.compile(r'^[0-9a-f]{40}$')
_PARAM = re.compile(r'\{[^{}]*\}')


def normalized(path: str) -> str:
    return _PARAM.sub('{}', path)


def corpus_entry() -> tuple[str, str, str]:
    rows = [line.split() for line in (HERE / 'corpus.txt').read_text().splitlines()
            if line.strip() and not line.lstrip().startswith('#')]
    if len(rows) != 1 or len(rows[0]) != 3:
        raise SystemExit('corpus.txt must contain exactly one: name owner/repo commit')
    name, repo, sha = rows[0]
    if not (_NAME.fullmatch(name) and _REPO.fullmatch(repo) and _SHA.fullmatch(sha)):
        raise SystemExit('corpus.txt contains an invalid name, repository, or commit')
    return name, repo, sha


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
                            text=True).stdout.strip()
    if actual != sha:
        raise SystemExit(f'{name}: checkout {actual} does not match pinned {sha}')
    return path


def score(repo: Path) -> dict:
    truth = json.loads((HERE / 'truth.json').read_text())
    if truth['revision'] != corpus_entry()[2]:
        raise SystemExit('truth.json and corpus.txt revisions differ')
    expected = {(truth['source'], row['line'], row['method'], normalized(row['path'])): row
                for row in truth['calls']}
    endpoints = []
    for index, row in enumerate(truth['calls'], start=1):
        key = (row['method'], row['route'])
        if key not in {(endpoint['method'], endpoint['path']) for endpoint in endpoints}:
            endpoints.append({'method': row['method'], 'path': row['route'],
                              'file': 'reviewed RealWorld API contract', 'line': index})
    result = map_http_clients(repo, {'checked': True, 'endpoints': endpoints})
    predicted = {}
    for call in result['calls']:
        key = (call['file'], call['line'], call['method'], normalized(call['path']))
        predicted.setdefault(key, []).append(call)
    expected_keys = set(expected)
    predicted_keys = set(predicted)
    exact = expected_keys & predicted_keys
    link_sites = {(link['call_file'], link['call_line'], link['method']) for link in result['matches']}
    covered_sites = {(truth['source'], row['line'], row['method']) for row in truth['calls']} & link_sites
    expected_sites = {(truth['source'], row['line'], row['method']) for row in truth['calls']}
    expected_edges = {(truth['source'], row['line'], row['method'], normalized(row['route']))
                      for row in truth['calls']}
    candidate_edges = {(link['call_file'], link['call_line'], link['method'], normalized(link['endpoint_path']))
                       for link in result['matches']}
    extra_edges = sorted(candidate_edges - expected_edges)
    return {
        'repository_revision': truth['revision'],
        'expected_call_sites': len(expected_keys),
        'detected_call_sites': len(predicted_keys),
        'exact_call_sites': len(exact),
        'call_precision': len(exact) / len(predicted_keys) if predicted_keys else 0.0,
        'call_recall': len(exact) / len(expected_keys) if expected_keys else 0.0,
        'missing_calls': [expected[key] for key in sorted(expected_keys - predicted_keys)],
        'extra_calls': [call for key in sorted(predicted_keys - expected_keys) for call in predicted[key]],
        'expected_calls_with_contract_candidate': len(covered_sites),
        'contract_candidate_recall': len(covered_sites) / len(expected_sites) if expected_sites else 0.0,
        'candidate_links': len(candidate_edges),
        'additional_compatible_candidates': extra_edges,
        'unresolved_calls': result['coverage']['unresolved_calls'],
        'skipped_files': result['coverage']['skipped_files'],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', help='use an already checked-out source tree')
    parser.add_argument('--corpus', default=str(Path.home() / 'dev' / 'http-client-route-corpus'))
    parser.add_argument('--json', help='write complete per-call results as JSON')
    args = parser.parse_args()
    name, upstream, sha = corpus_entry()
    repo = Path(args.repo) if args.repo else ensure_checkout(Path(args.corpus), name, upstream, sha)
    result = score(repo)
    print(f"{name} @ {sha}")
    print(f"call sites: {result['exact_call_sites']}/{result['expected_call_sites']} exact; "
          f"precision {result['call_precision']:.3f}; recall {result['call_recall']:.3f}")
    print(f"contract candidate recall: {result['expected_calls_with_contract_candidate']}/"
          f"{result['expected_call_sites']} ({result['contract_candidate_recall']:.3f}); "
          f"candidate links: {result['candidate_links']}")
    print(f"unresolved: {len(result['unresolved_calls'])}; skipped: {len(result['skipped_files'])}; "
          f"additional compatible candidates: {len(result['additional_compatible_candidates'])}")
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2) + '\n')
    return 0 if result['call_recall'] == 1.0 else 1


if __name__ == '__main__':
    raise SystemExit(main())

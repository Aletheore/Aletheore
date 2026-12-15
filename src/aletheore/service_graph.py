"""Cross-repository HTTP candidates from already-scanned evidence.

A matching method and path is not proof that one service calls another.
No remote APIs, repository builds, or target application code are executed.
"""
from collections import Counter
from pathlib import Path

from aletheore.http_client_calls import match_http_calls


def build_service_graph(repositories, current_states=None):
    """Join (repository path, AIR evidence) pairs without merging their provenance."""
    if len(repositories) < 2:
        raise ValueError('provide at least two scanned repositories')
    roots = [str(Path(path).resolve()) for path, _ in repositories]
    if len(set(roots)) != len(roots):
        raise ValueError('each repository must be distinct')
    services, edges = [], []
    if current_states is not None and len(current_states) != len(repositories):
        raise ValueError('provide one current state per repository')
    for index, (root, (_, evidence)) in enumerate(zip(roots, repositories)):
        repo = evidence.get('repository') or {}
        clients = repo.get('http_clients') or {}
        routes = repo.get('api_endpoints') or {}
        scanned = evidence.get('scan_state') or {}
        current = (current_states[index] or {}) if current_states is not None else {}
        commit, now = scanned.get('commit'), current.get('commit')
        if not commit or not now:
            freshness = 'unknown'
        elif commit != now:
            freshness = 'different_commit'
        elif scanned.get('dirty') is None or current.get('dirty') is None:
            freshness = 'unknown'
        elif scanned['dirty'] or current['dirty']:
            freshness = 'uncommitted_changes'
        else:
            freshness = 'same_commit_clean'
        services.append({'path': root, 'commit': commit, 'scan_dirty': scanned.get('dirty'),
                         'current_commit': now, 'current_dirty': current.get('dirty'), 'freshness': freshness,
                         'scanned_at': evidence.get('scanned_at'),
                         'calls_checked': bool(clients.get('checked')), 'routes_checked': bool(routes.get('checked')),
                         'routes_truncated': bool(routes.get('truncated')),
                         'unresolved_routes': sum(bool(endpoint.get('unresolved')) for endpoint in routes.get('endpoints') or []),
                         'unresolved_route_includes': len(routes.get('unresolved_includes') or []),
                         'call_coverage': clients.get('coverage')})
    for source_index, (_, source_evidence) in enumerate(repositories):
        source_clients = (source_evidence.get('repository') or {}).get('http_clients') or {}
        if not source_clients.get('checked'):
            continue
        calls = source_clients.get('calls') or []
        for target_index, (_, target_evidence) in enumerate(repositories):
            if source_index == target_index:
                continue
            endpoints = (target_evidence.get('repository') or {}).get('api_endpoints') or {}
            if not endpoints.get('checked'):
                continue
            for link in match_http_calls(calls, endpoints):
                edges.append({**link, 'source_repository': roots[source_index], 'target_repository': roots[target_index],
                              'match_confidence': link.get('confidence'), 'confidence': 'inferred',
                              'match_evidence_type': link.get('evidence_type'),
                              'evidence_type': 'cross-service-candidate',
                              'service_identity': 'not established'})
    # The same path can be served by several repos even when each individual
    # repo has only one candidate. Keep all possibilities and mark ambiguity.
    counts = Counter((e['source_repository'], e['call_file'], e['call_line'], e.get('call_column'), e['method'], e['literal_path']) for e in edges)
    for edge in edges:
        key = (edge['source_repository'], edge['call_file'], edge['call_line'], edge.get('call_column'), edge['method'], edge['literal_path'])
        edge['ambiguous'] = edge['ambiguous'] or counts[key] > 1
    unmatched = []
    for source_index, (_, evidence) in enumerate(repositories):
        clients = (evidence.get('repository') or {}).get('http_clients') or {}
        if not clients.get('checked'):
            continue
        local = {(link['call_file'], link['call_line'], link.get('call_column'), link['method'], link['literal_path'])
                 for link in clients.get('matches', [])}
        targets = [service for i, service in enumerate(services) if i != source_index]
        checked = sum(service['routes_checked'] for service in targets)
        incomplete = any(not service['routes_checked'] or service['routes_truncated'] or service['unresolved_routes']
                         or service['unresolved_route_includes'] for service in targets)
        for call in clients.get('calls') or []:
            key = (call['file'], call['line'], call.get('column'), call['method'], call['path'])
            if (roots[source_index], *key) in counts:
                continue
            unmatched.append({'source_repository': roots[source_index], 'call_file': call['file'],
                              'call_line': call['line'], 'call_column': call.get('column'), 'method': call['method'],
                              'literal_path': call['path'], 'client': call['client'], 'call_confidence': call.get('confidence'),
                              'local_candidate': key in local, 'target_repositories_checked': checked,
                              'target_coverage_incomplete': incomplete,
                              'reason': 'no candidate in supplied checked target scans' if checked else 'no target route scans available'})
    edges.sort(key=lambda e: (e['source_repository'], e['call_file'], e['call_line'], e['target_repository'], e['endpoint_file'], e['endpoint_line']))
    pairs = Counter((e['source_repository'], e['target_repository']) for e in edges)
    dependencies = [{'source_repository': source, 'target_repository': target, 'candidate_count': count,
                     'confidence': 'inferred'} for (source, target), count in sorted(pairs.items())]
    return {'services': services, 'dependencies': dependencies, 'candidates': edges, 'unmatched_calls': unmatched,
            'limitations': ['Matching paths and methods are candidates, not proof of a service-to-service call.',
                            'Only the supplied scans and their stated coverage are included; absence is not proof of no dependency.',
                            'Commit and working-tree checks do not establish freshness for ignored files or external configuration.']}

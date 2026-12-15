"""Cross-repository HTTP, RPC, event, and catalog dependency candidates.

A matching method and path is not proof that one service calls another.
No remote APIs, repository builds, or target application code are executed.
"""
from collections import Counter
from pathlib import Path
import re

from aletheore.http_client_calls import match_http_calls


def build_service_graph(repositories, current_states=None):
    """Join (repository path, AIR evidence) pairs without merging their provenance."""
    if len(repositories) < 2:
        raise ValueError('provide at least two scanned repositories')
    roots = [str(Path(path).resolve()) for path, _ in repositories]
    if len(set(roots)) != len(roots):
        raise ValueError('each repository must be distinct')
    services, edges = [], []
    catalog_entities = []
    if current_states is not None and len(current_states) != len(repositories):
        raise ValueError('provide one current state per repository')
    for index, (root, (_, evidence)) in enumerate(zip(roots, repositories)):
        repo = evidence.get('repository') or {}
        clients = repo.get('http_clients') or {}
        protocol_clients = repo.get('api_protocol_clients') or {}
        routes = repo.get('api_endpoints') or {}
        catalog = repo.get('service_catalog') or {}
        for entity in catalog.get('entities') or []:
            if isinstance(entity, dict) and isinstance(entity.get('ref'), str):
                catalog_entities.append((index, entity))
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
                         'call_coverage': clients.get('coverage'),
                         'grpc_calls_checked': bool(protocol_clients.get('checked')),
                         'grpc_call_coverage': protocol_clients.get('coverage'),
                         'catalog_checked': bool(catalog.get('checked')),
                         'catalog_entities': catalog.get('entities') or []})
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
    for source_index, (_, source_evidence) in enumerate(repositories):
        protocol_clients = (source_evidence.get('repository') or {}).get('api_protocol_clients') or {}
        if not protocol_clients.get('checked'):
            continue
        for call in protocol_clients.get('grpc_calls') or []:
            method = re.sub(r'[^a-z0-9]', '', str(call.get('method') or '').casefold())
            if method.endswith('async'):
                method = method[:-5]
            if not method:
                continue
            found = []
            for target_index, (_, target_evidence) in enumerate(repositories):
                if target_index == source_index:
                    continue
                target_endpoints = (target_evidence.get('repository') or {}).get('api_endpoints') or {}
                if not target_endpoints.get('checked'):
                    continue
                for endpoint in target_endpoints.get('endpoints') or []:
                    if endpoint.get('protocol') != 'rpc' or endpoint.get('framework') != 'protobuf':
                        continue
                    rpc = (endpoint.get('operationId') or endpoint.get('handler') or '').rsplit('.', 1)[-1]
                    rpc_key = re.sub(r'[^a-z0-9]', '', rpc.casefold())
                    if rpc_key == method:
                        found.append((target_index, endpoint))
            for target_index, endpoint in found:
                edges.append({
                    'source_repository': roots[source_index], 'target_repository': roots[target_index],
                    'call_file': call.get('file'), 'call_line': call.get('line'), 'call_column': call.get('column'),
                    'receiver': call.get('receiver'), 'call_method': call.get('method'),
                    'contract_file': endpoint.get('file'), 'contract_line': endpoint.get('line'),
                    'service': endpoint.get('service'), 'rpc': endpoint.get('operationId'),
                    'relationship': 'calls-rpc-candidate', 'match_evidence_type': 'contract-candidate',
                    'evidence_type': 'cross-service-grpc-candidate', 'confidence': 'inferred',
                    'ambiguous': len(found) > 1, 'service_identity': 'not established',
                    'note': 'generated method-name and Protocol Buffer RPC name match; service identity, receiver binding and runtime communication are not verified',
                })
    event_candidates = []
    for producer_index, (_, producer_evidence) in enumerate(repositories):
        producer_section = (producer_evidence.get('repository') or {}).get('event_messaging') or {}
        if not producer_section.get('checked'):
            continue
        for producer in producer_section.get('producers') or []:
            for consumer_index, (_, consumer_evidence) in enumerate(repositories):
                if producer_index == consumer_index:
                    continue
                consumer_section = (consumer_evidence.get('repository') or {}).get('event_messaging') or {}
                if not consumer_section.get('checked'):
                    continue
                for consumer in consumer_section.get('consumers') or []:
                    if (producer.get('broker'), producer.get('destination_type'), producer.get('destination')) != (
                        consumer.get('broker'), consumer.get('destination_type'), consumer.get('destination')
                    ):
                        continue
                    event_candidates.append({
                        'source_repository': roots[producer_index], 'target_repository': roots[consumer_index],
                        'source_file': producer.get('file'), 'source_line': producer.get('line'),
                        'source_symbol': producer.get('symbol'), 'target_file': consumer.get('file'),
                        'target_line': consumer.get('line'), 'target_symbol': consumer.get('symbol'),
                        'broker': producer.get('broker'), 'destination_type': producer.get('destination_type'),
                        'destination': producer.get('destination'), 'relationship': 'publishes-to-subscribed-destination',
                        'evidence_type': 'event-destination-candidate', 'confidence': 'matched',
                        'ambiguous': False, 'service_identity': 'not established',
                        'note': 'literal destination match; broker routing and runtime delivery are not verified',
                    })
    event_counts = Counter((edge['source_repository'], edge['source_file'], edge['source_line'],
                            edge['broker'], edge['destination_type'], edge['destination'])
                           for edge in event_candidates)
    for edge in event_candidates:
        key = (edge['source_repository'], edge['source_file'], edge['source_line'],
               edge['broker'], edge['destination_type'], edge['destination'])
        edge['ambiguous'] = event_counts[key] > 1
    edges.extend(event_candidates)
    # The same path can be served by several repos even when each individual
    # repo has only one candidate. Keep all possibilities and mark ambiguity.
    http_edges = [edge for edge in edges if edge.get('evidence_type') == 'cross-service-candidate']
    counts = Counter((e['source_repository'], e['call_file'], e['call_line'], e.get('call_column'), e['method'], e['literal_path']) for e in http_edges)
    for edge in http_edges:
        key = (edge['source_repository'], edge['call_file'], edge['call_line'], edge.get('call_column'), edge['method'], edge['literal_path'])
        edge['ambiguous'] = edge['ambiguous'] or counts[key] > 1
    grpc_edges = [edge for edge in edges if edge.get('evidence_type') == 'cross-service-grpc-candidate']
    grpc_counts = Counter((e['source_repository'], e['call_file'], e['call_line'], e.get('call_column'), e.get('call_method'))
                          for e in grpc_edges)
    for edge in grpc_edges:
        key = (edge['source_repository'], edge['call_file'], edge['call_line'], edge.get('call_column'), edge.get('call_method'))
        edge['ambiguous'] = edge['ambiguous'] or grpc_counts[key] > 1
    catalog_by_ref = {}
    for target_index, entity in catalog_entities:
        catalog_by_ref.setdefault(entity['ref'].casefold(), []).append((target_index, entity))
    for source_index, source_entity in catalog_entities:
        for dependency_ref in source_entity.get('depends_on') or []:
            for target_index, target_entity in catalog_by_ref.get(str(dependency_ref).casefold(), []):
                if target_index == source_index:
                    continue
                edges.append({
                    'source_repository': roots[source_index], 'target_repository': roots[target_index],
                    'source_entity': source_entity['ref'], 'target_entity': target_entity['ref'],
                    'source_catalog_file': source_entity.get('file'), 'target_catalog_file': target_entity.get('file'),
                    'relationship': 'declared-dependency', 'confidence': 'explicit',
                    'evidence_type': 'catalog-declaration', 'ambiguous': len(catalog_by_ref.get(str(dependency_ref).casefold(), [])) > 1,
                })
    api_providers = {}
    for target_index, entity in catalog_entities:
        if entity.get('kind', '').casefold() != 'component':
            continue
        for api_ref in entity.get('provides_apis') or []:
            api_providers.setdefault(str(api_ref).casefold(), []).append((target_index, entity))
    for source_index, source_entity in catalog_entities:
        if source_entity.get('kind', '').casefold() != 'component':
            continue
        for api_ref in source_entity.get('consumes_apis') or []:
            providers = api_providers.get(str(api_ref).casefold(), [])
            for target_index, target_entity in providers:
                if target_index == source_index:
                    continue
                edges.append({
                    'source_repository': roots[source_index], 'target_repository': roots[target_index],
                    'source_entity': source_entity['ref'], 'target_entity': target_entity['ref'],
                    'api_ref': api_ref, 'source_catalog_file': source_entity.get('file'),
                    'target_catalog_file': target_entity.get('file'),
                    'relationship': 'consumes-api-provided-by', 'confidence': 'explicit',
                    'evidence_type': 'catalog-declaration', 'ambiguous': len(providers) > 1,
                })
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
    unmatched_grpc_calls = []
    for source_index, (_, evidence) in enumerate(repositories):
        protocol_clients = (evidence.get('repository') or {}).get('api_protocol_clients') or {}
        if not protocol_clients.get('checked'):
            continue
        matched = {(edge.get('call_file'), edge.get('call_line'), edge.get('call_column'), edge.get('call_method'))
                   for edge in grpc_edges if edge.get('source_repository') == roots[source_index]}
        local = {(call.get('call_file'), call.get('call_line'), call.get('call_column'), call.get('call_method'))
                 for call in protocol_clients.get('grpc_matches') or []}
        checked = sum(bool(((repositories[i][1].get('repository') or {}).get('api_endpoints') or {}).get('checked'))
                      for i in range(len(repositories)) if i != source_index)
        incomplete = any(not (((repositories[i][1].get('repository') or {}).get('api_endpoints') or {}).get('checked'))
                         or bool(((repositories[i][1].get('repository') or {}).get('api_endpoints') or {}).get('truncated'))
                         for i in range(len(repositories)) if i != source_index)
        for call in protocol_clients.get('grpc_calls') or []:
            key = (call.get('file'), call.get('line'), call.get('column'), call.get('method'))
            if key in matched or key in local:
                continue
            unmatched_grpc_calls.append({'source_repository': roots[source_index], 'call_file': call.get('file'),
                                         'call_line': call.get('line'), 'call_column': call.get('column'),
                                         'call_method': call.get('method'), 'rpc': call.get('rpc'),
                                         'target_repositories_checked': checked,
                                         'target_coverage_incomplete': incomplete,
                                         'reason': 'no candidate in supplied checked target RPC contracts' if checked else 'no target RPC contract scans available'})
    edges.sort(key=lambda e: (e['source_repository'], e['target_repository'], e.get('evidence_type', ''),
                              e.get('call_file', ''), e.get('call_line', 0), e.get('source_entity', '')))
    http_pairs = Counter((e['source_repository'], e['target_repository']) for e in edges
                         if e.get('evidence_type') == 'cross-service-candidate')
    dependencies = [{'source_repository': source, 'target_repository': target, 'candidate_count': count,
                     'confidence': 'inferred'} for (source, target), count in sorted(http_pairs.items())]
    grpc_pairs = Counter((e['source_repository'], e['target_repository']) for e in edges
                         if e.get('evidence_type') == 'cross-service-grpc-candidate')
    dependencies.extend({'source_repository': source, 'target_repository': target, 'candidate_count': count,
                         'confidence': 'inferred', 'evidence_type': 'cross-service-grpc-candidate'}
                        for (source, target), count in sorted(grpc_pairs.items()))
    catalog_pairs = Counter((e['source_repository'], e['target_repository']) for e in edges
                            if e.get('evidence_type') == 'catalog-declaration')
    dependencies.extend({'source_repository': source, 'target_repository': target, 'candidate_count': count,
                         'confidence': 'explicit', 'evidence_type': 'catalog-declaration'}
                        for (source, target), count in sorted(catalog_pairs.items()))
    event_pairs = Counter((e['source_repository'], e['target_repository']) for e in edges
                          if e.get('evidence_type') == 'event-destination-candidate')
    dependencies.extend({'source_repository': source, 'target_repository': target, 'candidate_count': count,
                         'confidence': 'matched', 'evidence_type': 'event-destination-candidate'}
                        for (source, target), count in sorted(event_pairs.items()))
    return {'services': services, 'dependencies': dependencies, 'candidates': edges, 'unmatched_calls': unmatched,
            'unmatched_grpc_calls': unmatched_grpc_calls,
            'limitations': ['Matching HTTP paths and protocol operation names are candidates, not proof of a service-to-service call.',
                            'Catalog edges are explicit declared dependencies, not proof of runtime communication.',
                            'Event destination matches do not prove broker routing or runtime message delivery.',
                            'Only the supplied scans and their stated coverage are included; absence is not proof of no dependency.',
                            'Commit and working-tree checks do not establish freshness for ignored files or external configuration.']}

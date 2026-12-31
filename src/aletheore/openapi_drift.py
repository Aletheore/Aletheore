"""Candidate OpenAPI-to-code route comparisons; a missing match is not proof of drift."""
from __future__ import annotations

import re


def _shape(path: str) -> str:
    path = path if path.startswith('/') else '/' + path
    path = re.sub(r'<(?:[^<>:]+:)?([^<>]+)>', '{}', path)
    path = re.sub(r'\{[^{}]+\}', '{}', path)
    path = re.sub(r'(?<!:):[A-Za-z_][A-Za-z0-9_]*', '{}', path)
    return re.sub(r'/+', '/', path).rstrip('/') or '/'


_CONTRACT_FRAMEWORKS = frozenset({'openapi', 'graphql_schema', 'protobuf', 'pact'})
_ANY_METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS', 'TRACE')


def compare_contract_routes(endpoints: list[dict], *, truncated: bool = False) -> dict:
    """Report exact method/path gaps as candidates, accounting for incomplete extraction."""
    contracts = [e for e in endpoints if e.get('framework') == 'openapi' and not e.get('unresolved') and e.get('method') != 'UNKNOWN']
    code = [e for e in endpoints if e.get('framework') not in _CONTRACT_FRAMEWORKS and not e.get('unresolved')]
    contract_entries = [e for e in endpoints if e.get('framework') == 'openapi']
    files = sorted({e.get('file', '') for e in contract_entries if e.get('file')})
    code_keys = {(str(e.get('method') or '').upper(), _shape(str(e.get('path') or ''))) for e in code}
    code_keys.update((method, shape) for actual, shape in list(code_keys) if actual == 'ANY' for method in _ANY_METHODS)
    contract_keys = {(str(e.get('method') or '').upper(), _shape(str(e.get('path') or ''))) for e in contracts}
    unresolved = [e for e in endpoints if e.get('framework') == 'openapi' and e.get('unresolved')]
    contract_only = []
    for e in contracts:
        key = (str(e.get('method') or '').upper(), _shape(str(e.get('path') or '')))
        if key not in code_keys:
            contract_only.append({'method': key[0], 'path': e.get('path'), 'contract_file': e.get('file'),
                                  'operation_id': e.get('operationId') or e.get('handler'),
                                  'request_schema_refs': e.get('request_schema_refs', []),
                                  'response_schema_refs': e.get('response_schema_refs', []),
                                  'status': 'contract_without_code_candidate', 'confidence': 'inferred'})
    code_only = []
    # With multiple contracts, repository-wide scope cannot establish which
    # service owns a code route, so do not label it as absent from a contract.
    if len(files) == 1:
        for e in code:
            key = (str(e.get('method') or '').upper(), _shape(str(e.get('path') or '')))
            matched = key in contract_keys or (key[0] == 'ANY' and any((m, key[1]) in contract_keys for m in _ANY_METHODS))
            if not matched:
                code_only.append({'method': key[0], 'path': e.get('path'), 'code_file': e.get('file'),
                                  'status': 'code_without_contract_candidate', 'confidence': 'inferred'})
    checked = bool(files) and not truncated and not unresolved
    reason = None
    if truncated:
        reason = 'endpoint extraction was truncated'
    elif unresolved:
        reason = 'one or more contract references could not be resolved'
    elif not files:
        reason = 'no OpenAPI operations found'
    return {'checked': checked, 'contract_files': files, 'contract_operation_count': len(contracts),
            'code_route_count': len(code), 'contract_without_code': contract_only,
            'code_without_contract': code_only, 'unresolved_contract_references': unresolved,
            'ambiguous_code_scope': bool(len(files) > 1), 'reason': reason,
            'limitations': 'These are static candidates. Framework extraction gaps, generated routes, runtime configuration, and service boundaries can explain unmatched operations.'}

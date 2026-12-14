"""Throwaway: turns .aletheore/air.json into data.js for the dashboard map mockup."""
import json, collections, pathlib
d = json.load(open('.aletheore/air.json'))
mods = {m['path']: m for m in d['repository']['modules']}
def sub(p):
    parts = p.split('/')
    if parts[0] == 'src' and len(parts) > 3: return '/'.join(parts[:3])
    if len(parts) > 2: return '/'.join(parts[:2])
    return '/'.join(parts[:-1]) or '(root)'
files = collections.defaultdict(list)
for p in mods: files[sub(p)].append(p)
top = [k for k, v in sorted(files.items(), key=lambda kv: -len(kv[1]))][:14]
def S(p):
    s = sub(p); return s if s in top else 'other'
subs = {k: {'id': k, 'files': [], 'in': 0, 'out': 0} for k in top + ['other']}
for p in mods: subs[S(p)]['files'].append(p)
edges = collections.Counter()
for a, b in d['repository']['dependency_graph']['edges']:
    if a in mods and b in mods and S(a) != S(b): edges[(S(a), S(b))] += 1
# layering: break cycles via DFS, then longest path
adj = collections.defaultdict(set)
for (a, b), c in edges.items(): adj[a].add(b)
state = {}; dag = collections.defaultdict(set)
def dfs(u):
    state[u] = 1
    for v in sorted(adj[u]):
        if state.get(v) == 1: continue
        dag[u].add(v)
        if v not in state: dfs(v)
    state[u] = 2
for k in subs:
    if k not in state: dfs(k)
col = {k: 0 for k in subs}
for _ in range(len(subs)):
    for u in dag:
        for v in dag[u]: col[v] = max(col[v], col[u] + 1)
hot = {h['path']: h['churn_count'] for h in d['git']['hotspots']}
sec = collections.Counter(); 
for f in d['security']['secrets']['findings']:
    if not f.get('likely_placeholder') and not f.get('accepted'): sec[S(f['path'])] += 1
dead = collections.Counter(S(m['path']) for m in d['repository']['dead_code']['unreachable_modules'])
ep = collections.Counter(S(e['file']) for e in d['repository']['api_endpoints']['endpoints'] if e.get('file') in mods)
own = d['git']['file_ownership']
out = []
for k, s in subs.items():
    fs = s['files']
    if not fs: continue
    churn = sum(hot.get(p, 0) for p in fs)
    funcs = sum(len(mods[p]['symbols'].get('functions', [])) for p in fs)
    out.append({'id': k, 'name': k.split('/')[-1] if k != 'other' else 'other', 'path': k, 'col': col[k],
                'files': len(fs), 'funcs': funcs, 'churn': churn, 'secrets': sec[k], 'dead': dead[k], 'endpoints': ep[k]})
bycol = collections.defaultdict(list)
for n in sorted(out, key=lambda n: -n['files']): bycol[n['col']].append(n)
for c, ns in bycol.items():
    for i, n in enumerate(ns): n['row'] = i
# detail for the heaviest files: functions + source
hotfiles = sorted(hot, key=lambda p: -hot[p])[:40]
detail = {}
for p in set(hotfiles) | {f for k in top[:6] for f in sorted(subs[k]['files'], key=lambda p: -hot.get(p, 0))[:4]}:
    if p not in mods or not pathlib.Path(p).exists(): continue
    src = pathlib.Path(p).read_text(errors='replace').splitlines()[:700]
    fl = [{'name': f['name'], 'l0': f['start_line'], 'l1': f['end_line'], 'params': f.get('params', '')} for f in mods[p]['symbols'].get('functions', [])][:60]
    detail[p] = {'funcs': fl, 'src': src, 'churn': hot.get(p, 0), 'imports': mods[p].get('imports', [])[:12], 'imported_by': mods[p].get('imported_by', [])[:12],
                 'owner': (own.get(p) or [''])[0] if isinstance(own.get(p), list) else ''}
filesby = {k: sorted(subs[k]['files'], key=lambda p: -hot.get(p, 0))[:14] for k in subs if subs[k]['files']}
secf = [{'path': f['path'], 'line': f['line'], 'pattern': f['pattern']} for f in d['security']['secrets']['findings'] if not f.get('likely_placeholder') and not f.get('accepted')][:50]
data = {'repo': pathlib.Path('.').resolve().name, 'scanned_at': d['scanned_at'][:16], 'nodes': out,
        'edges': [{'a': a, 'b': b, 'n': c} for (a, b), c in edges.items()], 'files': filesby, 'detail': detail, 'secrets': secf,
        'totals': {'files': len(mods), 'secrets': sum(sec.values()), 'vulns': len(d['security']['dependency_vulnerabilities']['findings']), 'endpoints': len(d['repository']['api_endpoints']['endpoints'])}}
pathlib.Path('docs/superpowers/mockups/dashboard-map/data.js').write_text('window.DATA=' + json.dumps(data) + ';')
print(len(out), 'nodes', len(edges), 'edges', len(detail), 'detail files', max(col.values()) + 1, 'cols')

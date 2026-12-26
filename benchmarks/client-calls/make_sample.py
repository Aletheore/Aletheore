"""Select pinned source paths without reading source bodies or extractor output."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent


def repositories():
    for line in (HERE / 'repos.lock').read_text().splitlines():
        if line and not line.startswith('#'):
            yield line.split()


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


def repository_path(root, name):
    return root / name.replace('/', '--')


def sample(root):
    result = []
    for role, name, revision in repositories():
        repo = repository_path(root, name)
        if not repo.exists():
            repo.mkdir(parents=True)
            git(repo, 'init', '-q')
            git(repo, 'remote', 'add', 'origin', f'https://github.com/{name}.git')
        subprocess.run(['git', '-C', str(repo), 'fetch', '--quiet', '--depth=1',
                        '--filter=blob:none', 'origin', revision], check=True)
        paths = [p for p in git(repo, 'ls-tree', '-r', '--name-only', revision).splitlines()
                 if p.endswith('.py') and not any(part in {'vendor', 'vendored', 'third_party'}
                                                 for part in Path(p).parts)]
        # Freeze a deterministic, filename-stratified sample rather than
        # selecting files according to predictions or observed misses.
        ranked = sorted(paths, key=lambda p: hashlib.sha256(f'1543:{name}:{p}'.encode()).hexdigest())
        likely = [p for p in ranked if re.search(r'http|request|client|session|api|transport', Path(p).stem, re.I)]
        selected = likely[:10]
        selected += [p for p in ranked if p not in selected][:20-len(selected)]
        if len(selected) != 20:
            raise ValueError(f'{name}: insufficient Python files')
        result.extend(dict(repo=name, revision=revision, role=role, file=p) for p in sorted(selected))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--template', type=Path, required=True)
    args = parser.parse_args()
    files = sample(args.root)
    args.manifest.write_text('[\n' + ',\n'.join('  ' + json.dumps(row) for row in files) + '\n]\n')
    draft = [dict(**file, reviewed=False, sites=[], lookalikes=[], out_of_scope=[], ambiguous=[])
             for file in files]
    args.template.write_text(json.dumps(draft, indent=2) + '\n')
    print(f'Selected {len(files)} files across {len(set(f["repo"] for f in files))} pinned repos')


if __name__ == '__main__':
    main()

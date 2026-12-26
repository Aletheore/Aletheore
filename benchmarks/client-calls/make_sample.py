"""Select pinned Python files using import declarations, never HTTP predictions."""
import argparse
import ast
import hashlib
import json
import subprocess
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIBRARIES = {'requests', 'httpx', 'aiohttp'}
EXCLUDED = {'vendor', 'vendored', 'third_party', '.venv', 'site-packages'}
SEED = 1543
FILES_PER_REPO = 20
IMPORT_FILES = 10


def repositories():
    for line in (HERE / 'repos.lock').read_text().splitlines():
        if line and not line.startswith('#'):
            yield line.split()


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


def repository_path(root, name):
    return root / name.replace('/', '--')


def python_blobs(repo, revision):
    """Return non-vendored regular Python file paths and blob IDs at the pin."""
    tree = subprocess.check_output(['git', '-C', str(repo), 'ls-tree', '-r', '-z', revision])
    for entry in tree.split(b'\0'):
        if not entry:
            continue
        meta, raw_path = entry.split(b'\t', 1)
        mode, kind, object_id = meta.split()
        path = raw_path.decode('utf-8', 'surrogateescape')
        if (mode in {b'100644', b'100755'} and kind == b'blob' and path.endswith('.py')
                and not EXCLUDED.intersection(Path(path).parts)):
            yield path, object_id


def has_supported_import(source):
    """Inspect only import declarations; do not evaluate or inspect call sites."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(source)
    except (SyntaxError, ValueError, UnicodeError, RecursionError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split('.')[0] in LIBRARIES for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and not node.level:
            if (node.module or '').split('.')[0] in LIBRARIES:
                return True
    return False


def import_strata(repo, revision):
    """Classify pinned blobs without checking them out or exposing their contents."""
    positive, other, skipped = [], [], 0
    process = subprocess.Popen(['git', '-C', str(repo), 'cat-file', '--batch'],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        for path, object_id in python_blobs(repo, revision):
            process.stdin.write(object_id + b'\n')
            process.stdin.flush()
            header = process.stdout.readline().split()
            if len(header) != 3 or header[1] != b'blob':
                raise ValueError(f'Cannot read pinned Python blob for {path}')
            size = int(header[2])
            source = process.stdout.read(size)
            if len(source) != size or process.stdout.read(1) != b'\n':
                raise ValueError(f'Incomplete pinned Python blob for {path}')
            imported = has_supported_import(source)
            if imported is None:
                skipped += 1
            else:
                (positive if imported else other).append(path)
    finally:
        process.stdin.close()
        process.stdout.close()
        if process.wait():
            raise RuntimeError('git cat-file failed')
    return positive, other, skipped


def select_paths(name, positive, other):
    """Exactly ten import-positive and ten other parsed files, ranked by hash."""
    def rank(path):
        return hashlib.sha256(f'{SEED}:{name}:{path}'.encode('utf-8', 'surrogateescape')).hexdigest()

    if len(positive) < IMPORT_FILES or len(other) < FILES_PER_REPO - IMPORT_FILES:
        raise ValueError(f'{name}: need at least {IMPORT_FILES} files in each import stratum')
    return sorted(sorted(positive, key=rank)[:IMPORT_FILES]
                  + sorted(other, key=rank)[:FILES_PER_REPO - IMPORT_FILES])


def sample(root):
    result = []
    for role, name, revision in repositories():
        repo = repository_path(root, name)
        if not repo.exists():
            repo.mkdir(parents=True)
            git(repo, 'init', '-q')
            git(repo, 'remote', 'add', 'origin', f'https://github.com/{name}.git')
        # Fetch only the recorded pin. Never install or execute corpus code.
        if subprocess.run(['git', '-C', str(repo), 'cat-file', '-e', revision + '^{commit}'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            subprocess.run(['git', '-C', str(repo), 'fetch', '--quiet', '--depth=1',
                            'origin', revision], check=True)
        positive, other, skipped = import_strata(repo, revision)
        selected = select_paths(name, positive, other)
        print(f'{role} {name}: {len(positive)} import-positive, {len(other)} other, '
              f'{skipped} unparseable; selected {IMPORT_FILES}+{FILES_PER_REPO - IMPORT_FILES}')
        result.extend(dict(repo=name, revision=revision, role=role, file=p) for p in selected)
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

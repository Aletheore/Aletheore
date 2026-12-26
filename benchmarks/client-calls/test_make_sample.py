"""Selection tests use only synthetic source; no benchmark corpus is scored."""
import subprocess
from pathlib import Path

import pytest

from make_sample import has_supported_import, import_strata, select_paths


@pytest.mark.parametrize(('source', 'expected'), [
    (b'import requests as rq\n', True),
    (b'import os, httpx\n', True),
    (b'from aiohttp.client import ClientSession\n', True),
    (b'from httpx import (\n    Client,\n)\n', True),
    (b'def optional():\n    import requests\n', True),
    (b'import httpx2\nfrom httpx2 import Client\n', False),
    (b'from .requests import get\nfrom . import httpx\n', False),
    (b'# import requests\n"""from aiohttp import ClientSession"""\n', False),
    (b'custom.requests.get("/a")\n', False),
    (b'import requests_extra\n', False),
    (b'def broken(\n', None),
])
def test_import_only_classification(source, expected):
    assert has_supported_import(source) is expected


def test_stratified_selection_deterministic_and_disjoint():
    positive = [f'http_{i}.py' for i in range(25)]
    other = [f'other_{i}.py' for i in range(30)]
    selected = select_paths('example/project', positive, other)
    assert len(selected) == len(set(selected)) == 20
    assert len(set(selected) & set(positive)) == 10
    assert len(set(selected) & set(other)) == 10
    assert selected == select_paths('example/project', positive[::-1], other[::-1])


def test_insufficient_stratum_is_not_silently_filled():
    with pytest.raises(ValueError, match='each import stratum'):
        select_paths('example/project', ['http.py'], [f'n{i}.py' for i in range(20)])


def test_only_regular_parseable_pinned_python_blobs_are_used(tmp_path):
    def run(*args):
        return subprocess.check_output(['git', '-C', str(tmp_path), *args], text=True).strip()

    run('init', '-q')
    run('config', 'user.name', 'Synthetic')
    run('config', 'user.email', 'synthetic@example.test')
    sources = {
        'calls.py': 'import requests\n',
        'other.py': 'import httpx2\n',
        'broken.py': 'def broken(\n',
        'vendor/excluded.py': 'import aiohttp\n',
        'third_party/excluded.py': 'import httpx\n',
        'docs.txt': 'import aiohttp\n',
    }
    for name, contents in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
    run('add', '.')
    run('commit', '-qm', 'synthetic pinned sample')
    revision = run('rev-parse', 'HEAD')
    # The working tree is deliberately different; it is not the corpus.
    (tmp_path / 'calls.py').write_text('import something_else\n')
    assert import_strata(tmp_path, revision) == (['calls.py'], ['other.py'], 1)

from aletheore.static_analysis.python_path_containment import finding_uses_proven_python_path_containment


def _check(tmp_path, body: str, sink_line: int) -> bool:
    path = tmp_path / "downloads.py"
    path.write_text(body, encoding="utf-8")
    return finding_uses_proven_python_path_containment(path, sink_line)


def test_commonpath_equality_in_positive_guard_proves_containment(tmp_path):
    assert _check(
        tmp_path,
        "import os\n"
        "from pathlib import Path\n"
        "def download(request):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    resolved_root = root.resolve()\n"
        "    if os.path.commonpath([str(resolved_root), str(candidate)]) == str(resolved_root):\n"
        "        return open(candidate)\n",
        8,
    )


def test_is_relative_to_positive_guard_proves_containment(tmp_path):
    assert _check(
        tmp_path,
        "from pathlib import Path\n"
        "def download(request):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    if candidate.is_relative_to(root.resolve()):\n"
        "        return open(candidate)\n",
        6,
    )


def test_pathlib_method_sink_uses_the_contained_receiver(tmp_path):
    assert _check(
        tmp_path,
        "from pathlib import Path\n"
        "def download(request):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    if candidate.is_relative_to(root.resolve()):\n"
        "        return candidate.read_text()\n",
        6,
    )


def test_relative_to_validation_in_try_body_proves_containment(tmp_path):
    assert _check(
        tmp_path,
        "from pathlib import Path\n"
        "def download(request):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    try:\n"
        "        candidate.relative_to(root.resolve())\n"
        "        return open(candidate)\n"
        "    except ValueError:\n"
        "        raise PermissionError()\n",
        7,
    )


def test_resolve_without_containment_stays_a_finding(tmp_path):
    assert not _check(
        tmp_path,
        "from pathlib import Path\n"
        "def download(request):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    return open(candidate)\n",
        4,
    )


def test_negative_commonpath_and_sink_outside_guard_stay_findings(tmp_path):
    assert not _check(
        tmp_path,
        "import os\n"
        "from pathlib import Path\n"
        "def download(request):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    resolved_root = root.resolve()\n"
        "    if os.path.commonpath([resolved_root, candidate]) != resolved_root:\n"
        "        raise PermissionError()\n"
        "    return open(candidate)\n",
        9,
    )
    assert not _check(
        tmp_path,
        "import os\n"
        "from pathlib import Path\n"
        "def download(request):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    resolved_root = root.resolve()\n"
        "    if os.path.commonpath([resolved_root, candidate]) == resolved_root:\n"
        "        pass\n"
        "    return open(candidate)\n",
        9,
    )


def test_reassignment_after_containment_check_stays_a_finding(tmp_path):
    assert not _check(
        tmp_path,
        "from pathlib import Path\n"
        "def download(request):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    if candidate.is_relative_to(root.resolve()):\n"
        "        candidate = request.args['other']\n"
        "        return open(candidate)\n",
        7,
    )


def test_conditionally_resolved_candidate_stays_a_finding(tmp_path):
    assert not _check(
        tmp_path,
        "import os\n"
        "from pathlib import Path\n"
        "def download(request, flag):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = root / request.args['file']\n"
        "    if flag:\n"
        "        candidate = candidate.resolve()\n"
        "    resolved_root = root.resolve()\n"
        "    if os.path.commonpath([resolved_root, candidate]) == resolved_root:\n"
        "        return open(candidate)\n",
        10,
    )


def test_conditionally_resolved_root_stays_a_finding(tmp_path):
    assert not _check(
        tmp_path,
        "import os\n"
        "from pathlib import Path\n"
        "def download(request, flag):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    if flag:\n"
        "        resolved_root = root.resolve()\n"
        "    if os.path.commonpath([resolved_root, candidate]) == resolved_root:\n"
        "        return open(candidate)\n",
        9,
    )


def test_untrusted_root_parameter_stays_a_finding(tmp_path):
    assert not _check(
        tmp_path,
        "def download(root, request):\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    if candidate.is_relative_to(root.resolve()):\n"
        "        return open(candidate)\n",
        4,
    )


def test_request_derived_root_stays_a_finding(tmp_path):
    assert not _check(
        tmp_path,
        "from pathlib import Path\n"
        "def download(request):\n"
        "    root = Path(request.args['root']).resolve()\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    if candidate.is_relative_to(root.resolve()):\n"
        "        return open(candidate)\n",
        6,
    )


def test_unrelated_realpath_guard_does_not_prove_candidate_containment(tmp_path):
    assert not _check(
        tmp_path,
        "import os\n"
        "from pathlib import Path\n"
        "def download(request, other):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / request.args['file']).resolve()\n"
        "    if os.path.realpath(other).is_relative_to(root.resolve()):\n"
        "        return open(candidate)\n",
        7,
    )

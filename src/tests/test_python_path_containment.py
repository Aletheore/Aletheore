from aletheore.static_analysis.python_path_containment import (
    finding_uses_proven_python_path_containment,
    source_path_containment_check,
)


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


def test_relative_to_or_bypass_does_not_prove_containment(tmp_path):
    assert not _check(
        tmp_path,
        "from pathlib import Path\n"
        "def download(name, allow):\n"
        "    root = Path('/srv/data').resolve()\n"
        "    candidate = (root / name).resolve()\n"
        "    if candidate.is_relative_to(root) or allow:\n"
        "        return open(candidate)\n",
        6,
    )


def test_commonpath_or_bypass_does_not_prove_containment(tmp_path):
    assert not _check(
        tmp_path,
        "import os\n"
        "from pathlib import Path\n"
        "def download(name, allow):\n"
        "    root = Path('/srv/data')\n"
        "    candidate = (root / name).resolve()\n"
        "    resolved_root = root.resolve()\n"
        "    if os.path.commonpath([str(resolved_root), str(candidate)]) == str(resolved_root) or allow:\n"
        "        return open(candidate)\n",
        8,
    )


def test_and_guard_with_containment_proves_containment(tmp_path):
    assert _check(
        tmp_path,
        "from pathlib import Path\n"
        "def download(name, enabled):\n"
        "    root = Path('/srv/data').resolve()\n"
        "    candidate = (root / name).resolve()\n"
        "    if candidate.is_relative_to(root) and enabled:\n"
        "        return open(candidate)\n",
        6,
    )


def test_or_guard_requires_every_arm_to_prove_containment(tmp_path):
    assert _check(
        tmp_path,
        "from pathlib import Path\n"
        "def download(name):\n"
        "    root = Path('/srv/data').resolve()\n"
        "    candidate = (root / name).resolve()\n"
        "    if candidate.is_relative_to(root) or candidate.is_relative_to(root):\n"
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


def test_nested_early_exit_does_not_dominate_sink(tmp_path):
    source = (
        "from pathlib import Path\n"
        "def download(name, condition):\n"
        "    root = Path('/srv/data').resolve()\n"
        "    candidate = (root / name).resolve()\n"
        "    if condition:\n"
        "        if not candidate.is_relative_to(root):\n"
        "            raise PermissionError()\n"
        "    return open(candidate)\n"
    )
    assert not _check(tmp_path, source, 7)
    assert source_path_containment_check(source, 7, "candidate") is None


def test_early_exit_in_nested_function_does_not_guard_outer_sink(tmp_path):
    source = (
        "from pathlib import Path\n"
        "def download(name):\n"
        "    root = Path('/srv/data').resolve()\n"
        "    candidate = (root / name).resolve()\n"
        "    def validate():\n"
        "        if not candidate.is_relative_to(root):\n"
        "            raise PermissionError()\n"
        "    return open(candidate)\n"
    )
    assert not _check(tmp_path, source, 7)
    assert source_path_containment_check(source, 7, "candidate") is None


def test_evidence_is_from_the_guard_that_survives_reassignment(tmp_path):
    source = (
        "from pathlib import Path\n"
        "def download(name, other):\n"
        "    root = Path('/srv/data').resolve()\n"
        "    candidate = (root / name).resolve()\n"
        "    if not candidate.is_relative_to(root):\n"
        "        raise PermissionError()\n"
        "    candidate = (root / other).resolve()\n"
        "    if candidate.is_relative_to(root):\n"
        "        return open(candidate)\n"
    )
    evidence = source_path_containment_check(source, 9, "candidate")
    assert evidence == (8, "candidate.is_relative_to(root)")

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/ci.yml"


def workflow_text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def test_ci_covers_all_desktop_platforms_for_suite_and_apa():
    text = workflow_text()
    matrix = "os: [ubuntu-latest, windows-latest, macos-latest]"
    assert text.count(matrix) == 2
    assert text.count('python-version: "3.14"') == 2
    assert 'node-version: "22"' in text


def test_ci_is_read_only_and_does_not_require_secrets():
    text = workflow_text()
    assert "permissions:\n  contents: read" in text
    assert text.count("persist-credentials: false") == 2
    assert "npm ci --ignore-scripts" in text
    assert "${{ secrets." not in text
    assert "${{ secrets[" not in text


def test_ci_runs_tests_build_secret_scan_and_real_installer():
    text = workflow_text()
    for expected in (
        "python -B -m pytest tests -q",
        "npm test --prefix plugin-core",
        "npm test --prefix dsh-plugin",
        "npm test --prefix trae-plugin",
        "python build_plugin.py build",
        "python scripts/check_dist_secrets.py dist",
        "python scripts/install_plugin.py install",
        "Test Peer Collab Strategizer",
        "working-directory: skills/peer-collab-strategizer",
        "skills/peer-collab-strategizer/requirements.txt",
    ):
        assert expected in text


def test_ci_pcs_tests_inside_suite_matrix_and_junit_reported():
    text = workflow_text()
    suite_block = text.split("  archive-plate-assembler:", 1)[0]
    assert "id: pcs-tests" in suite_block
    assert "steps.pcs-tests.outcome == 'failure'" in suite_block
    uos_text = (ROOT / ".github/workflows/uos-selfhosted.yml").read_text(encoding="utf-8")
    assert "working-directory: skills/peer-collab-strategizer" in uos_text


def test_ci_referenced_local_paths_exist():
    text = workflow_text()
    paths = set(re.findall(r"(?:working-directory: )([^\n]+)", text))
    for relative in (
        "libs",
        "dsh-plugin",
        "skills/lit-scout-harvester",
        "skills/archive-plate-assembler",
        "dsh-plugin/package-lock.json",
        "trae-plugin/package-lock.json",
        "skills/lit-scout-harvester/requirements-agent.txt",
        "skills/archive-plate-assembler/requirements.txt",
        "skills/peer-collab-strategizer",
        "skills/peer-collab-strategizer/requirements.txt",
    ):
        assert (ROOT / relative).exists(), relative
    for relative in paths:
        assert (ROOT / relative).exists(), relative


def test_uos_selfhosted_workflow_is_manual_and_labeled():
    path = ROOT / ".github/workflows/uos-selfhosted.yml"
    text = path.read_text(encoding="utf-8")
    assert "workflow_dispatch:" in text
    assert "push:" not in text
    assert text.count("runs-on: [self-hosted, uos]") == 2
    assert "third-party UOS container" not in text

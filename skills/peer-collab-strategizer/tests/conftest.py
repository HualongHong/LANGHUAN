"""Offline pytest fixtures for PCS unit tests (Python 3.14+, stdlib-first)."""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
os.environ.setdefault("DEEPSEEK_API_KEY", "pcs-dummy-test-key")
os.environ.setdefault("OPENALEX_API_KEY", "pcs-dummy-test-key")

SKILL_ROOT = Path(__file__).resolve().parents[1]
SUITE_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
AGENTKIT_PARENT = SUITE_ROOT / "libs"

for path in (SCRIPTS_DIR, AGENTKIT_PARENT, SKILL_ROOT):
    if path.is_dir() and str(path) not in sys.path:
        sys.path.insert(0, str(path))


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("network access is disabled in PCS offline unit tests")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)


def make_valid_report() -> str:
    return (
        "# 示例合作评估报告\n\n"
        "## 维度 1：成果谱系\n\n"
        "```text\n"
        "P-成果-01: 互花米草除治区植被恢复方法互补假设（示例，需核验）\n"
        "├── 信源等级: B（OpenAlex 公开聚合）\n"
        "├── 置信度: 80%\n"
        "├── 数据类别归属: D1\n"
        "├── 互补性贡献: ★★★（生态监测方法与植被恢复场景互补）\n"
        "├── 独立性影响评估: 低（保留双方独立署名与数据主权）\n"
        "├── 需人工验证: 否（D1 公开事实，抽检即可）\n"
        "├── 验证路径: https://doi.org/10.1000/example-01 检索于 2026-12-19\n"
        "└── 时效性/衰退风险: 12 个月内有效，后续随新文献更新\n"
        "```\n\n"
        "## 已确认事实\n\n"
        "```text\n"
        "P-事实-01: 某公开地方标准已发布实施\n"
        "├── 信源等级: A（官方标准公开页）\n"
        "├── 置信度: 90%\n"
        "├── 数据类别归属: D1\n"
        "├── 互补性贡献: ★★☆（提供评价口径参照）\n"
        "├── 独立性影响评估: 低（公开标准双方均可使用）\n"
        "├── 需人工验证: 否\n"
        "├── 验证路径: https://example.org/std/1 检索于 2026-12-19\n"
        "└── 时效性/衰退风险: 标准修订周期内有效\n"
        "```\n\n"
        "## 失信记录\n\n"
        "无\n"
    )


@pytest.fixture
def valid_report(tmp_path: Path) -> Path:
    path = tmp_path / "report.md"
    path.write_text(make_valid_report(), encoding="utf-8")
    return path

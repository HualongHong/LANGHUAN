#!/usr/bin/env bash
# 兼容入口；实际安装逻辑由跨平台 Python 标准库实现。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if command -v python3 >/dev/null 2>&1; then
  exec python3 scripts/install_plugin.py "$@"
fi
if command -v python >/dev/null 2>&1; then
  exec python scripts/install_plugin.py "$@"
fi
if command -v py >/dev/null 2>&1; then
  exec py -3 scripts/install_plugin.py "$@"
fi

printf '[LangHuan] 错误: 未找到 Python 3；也可直接运行: python scripts/install_plugin.py %s\n' "$*" >&2
exit 1

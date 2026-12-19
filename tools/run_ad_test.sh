#!/usr/bin/env bash
# 锅里捞啥 (HotPot) 微信小游戏广告自动化测试启动脚本
# 用法:
#   ./run_ad_test.sh                # 默认跑 1 轮（含激励视频 30s/提前关闭 + 20次主流程 + 50次原生模板广告）
#   ./run_ad_test.sh --rounds 50    # 跑 50 轮全量压测
#   ./run_ad_test.sh --rounds 50 --resume  # 断点续跑

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY_SCRIPT="${SCRIPT_DIR}/hotpot_ad_test.py"

if command -v py >/dev/null 2>&1; then
  PYTHON_CMD=(py -3.13)
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_CMD=(python3)
elif command -v python >/dev/null 2>&1; then
  PYTHON_CMD=(python)
else
  echo "[ERROR] 未找到 Python，请先安装 Python 3.10+ 并安装 pillow (pip install pillow)。" >&2
  exit 1
fi

HDC_DEFAULT="D:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/toolchains/hdc.exe"
EXTRA_ARGS=()
if [[ -f "${HDC_DEFAULT}" ]]; then
  EXTRA_ARGS+=(--hdc "${HDC_DEFAULT}")
fi

echo "=== 启动《锅里捞啥》广告自动化测试 ==="
echo "脚本: ${PY_SCRIPT}"
echo "参数: $*"
echo "输出目录: ${SCRIPT_DIR}/ad_test_results"

exec "${PYTHON_CMD[@]}" "${PY_SCRIPT}" "${EXTRA_ARGS[@]}" "$@"

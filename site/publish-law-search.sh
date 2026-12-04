#!/usr/bin/env bash
# 发布「法规库在线检索」到 GitHub Pages
# ==============================================
# 一条命令跑完：重建页面 → 数据校验 → 本地 UI 测试 → 提交 → 推送 → 等 Pages 构建 → 线上复验。
#
# 用法：
#   bash site/publish-law-search.sh            # 正常发布
#   bash site/publish-law-search.sh --no-build # 只跑测试，不推送（用于改动尚未定稿时）
#
# 约定：
#   · 发布站工作副本在 site/law-search/（独立 git 仓库，远端 asktai/law-search）
#   · 页面由 site/build-law-search.py 从技能库生成，**不手工编辑 index.html**
#   · 任何一步失败即中止——不推半成品
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SITE="$HERE/law-search"
REPO="asktai/law-search"
URL="https://asktai.github.io/law-search/"

NO_BUILD=0
[ "${1:-}" = "--no-build" ] && NO_BUILD=1

step() { printf '\n\033[1;36m▶ %s\033[0m\n' "$*"; }
fail() { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

step "1/6 重建页面（从技能库取数）"
python3 "$HERE/build-law-search.py" || fail "重建失败"

step "2/6 数据完整性校验"
node "$HERE/verify-law-search.js" || fail "数据校验失败"

step "3/6 本地浏览器 UI 测试"
node "$HERE/ui-test.js" || fail "UI 测试失败"

if [ "$NO_BUILD" = "1" ]; then
  step "已指定 --no-build，到此为止（未提交、未推送）"
  exit 0
fi

step "4/6 提交并推送"
cd "$SITE"
git add -A
if git diff --cached --quiet; then
  echo "  无改动，跳过提交"
else
  git commit -q -m "重建：法规库数据同步（$(date +%Y-%m-%d)）

由 site/build-law-search.py 从技能核验库 core/legal-articles.json 重新生成，
页面与库同源，不手工编辑 index.html。"
  git push origin main || fail "推送失败"
fi

step "5/6 等待 Pages 构建"
for i in $(seq 1 12); do
  s="$(gh api "repos/$REPO/pages" --jq '.status' 2>/dev/null || echo unknown)"
  if [ "$s" = "built" ]; then echo "  构建完成"; break; fi
  printf '  status=%s\n' "$s"
  sleep 10
done
[ "$s" = "built" ] || fail "Pages 未在 2 分钟内构建完成（最后状态 $s）"

step "6/6 线上复验"
node "$HERE/online-test.js" || fail "线上复验失败"

printf '\n\033[1;32m✓ 发布完成\033[0m  %s\n' "$URL"

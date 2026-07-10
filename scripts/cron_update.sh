#!/usr/bin/env bash
# 村驴菜谱库每日增量更新脚本
# 用法: bash cron_update.sh

set -e

SKILL_DIR="$HOME/.hermes/skills/cunlv-recipes"
SCRIPT="$SKILL_DIR/scripts/update_recipes.py"
DB="$SKILL_DIR/references/recipe_db.jsonl"

# 确保 venv 可用
source "$HOME/.hermes/venv/bin/activate" 2>/dev/null || true

# 增量更新
python3 "$SCRIPT" 2>&1

# 如果有更新，显示新菜谱数量
if [ -f "$DB" ]; then
    TOTAL=$(wc -l < "$DB" | tr -d ' ')
    echo "菜谱库总计: $TOTAL 道菜"
fi

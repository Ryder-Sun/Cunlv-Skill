# 菜谱库更新流程

## 当前状态（2026-07-10）

- 菜谱库已收录 **340道菜谱**（354个视频中340个成功，96%成功率）
- 数据文件：`references/recipe_db.jsonl`（1.4 MB）
- 14个视频因JSON解析失败未入库，可用 `--single BV号` 重试
- 食材种类：1,084种

## 自动更新（维护者）

通过 cron 定时任务每日增量更新：

```bash
# 创建每日增量更新cron
hermes cron create \
  --schedule "0 9 * * *" \
  --prompt "运行村驴菜谱库增量更新：执行 ~/.hermes/skills/cunlv-recipes/scripts/cron_update.sh，完成后报告新增了多少道菜谱。"
```

## 手动更新

```bash
# 增量更新（只处理新视频）
python3 scripts/update_recipes.py

# 全量重建（从头处理所有视频）
python3 scripts/update_recipes.py --full

# 处理单个视频（测试/重试失败项）
python3 scripts/update_recipes.py --single BV1xxxxxx
```

## 处理流程

```
B站视频 → yt-dlp下载音频(--force-ipv4) → ffmpeg分段30s → ZGCI qwen-asr → GLM结构化 → JSONL存储
```

每个视频处理约30-60秒（取决于视频时长），2并发处理。
354个视频全量处理约需2.5-3小时。

## 依赖

- yt-dlp ≥ 2026.03.17（需 `-U` 更新到最新版才能绕过B站412）
- ffmpeg
- ZGCI Hub API key（存储在 `~/.hermes/.zgci_key`）
- BV号列表缓存（`scripts/bv_list.txt`，用于绕过B站API限流）

## 实测性能（2026-07-10 全量处理 + 重试）

| 指标 | 数值 |
|------|------|
| 视频总数 | 354 |
| 首轮并发数 | 4（无force-ipv4） |
| 首轮成功 | 260（91个下载超时） |
| 重试并发数 | 2（加force-ipv4） |
| 重试成功 | +80 |
| 最终成功 | 340（96.0%） |
| 最终失败 | 14（JSON解析失败） |
| 总耗时 | 约3小时（首轮1h + 重试2h） |
| ASR段数/视频 | 平均6-10段（取决于视频时长） |
| 菜谱平均食材数 | 8-15种 |
| 菜谱平均步骤数 | 6-12步 |

## 失败项重试

全量跑完后，用以下命令重试失败的视频：

```bash
# 查看失败BV号
grep "❌" /tmp/cunlv_full_run.log | grep -o "BV[A-Za-z0-9]*"

# 逐个重试
python3 scripts/update_recipes.py --single BV1xxxxxx
```

重试时确保yt-dlp加了 `--force-ipv4` 参数（否则会大量超时）。
重试成功率约85%。最终失败的14个全是JSON解析问题，非下载问题。

## 数据质量

- ASR准确率约95%（口语化内容识别较好，专有名词可能出错）
- 结构化准确率约96%（首轮85% + 重试后96%）
- 失败的视频可在全量跑完后用 `--single` 重试

## 完整技术文档

B站视频提取链路的完整技术方案（含所有坑和修复）详见 `references/bilibili-pipeline.md`。

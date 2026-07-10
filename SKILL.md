---
name: cunlv-recipes
description: "村驴美食菜谱库：结构化查询B站美食UP主村驴的全部教程。支持精确菜名搜索和模糊食材搜索，输出含食材用量、操作流程、注意事项的结构化菜谱。"
version: 1.0.0
author: Ryder
license: MIT
metadata:
  hermes:
    tags: [cooking, recipes, cunlv, food, bilibili]
---

# 村驴美食菜谱库

村驴（B站美食UP主，粉丝317万）的菜谱库，把她每期视频教程中的食材用量、操作流程、注意事项全部结构化提取出来，让用户看一眼就知道怎么做、需要准备什么，不用反复拉视频进度条。

**当前收录：340道菜谱，1,084种食材，覆盖354个视频中的96%。**

## 使用方式

安装后无需任何配置，菜谱数据内置在 `references/recipe_db.jsonl` 中。

用户问类似以下问题时加载此skill：

- "醋蒸鸡怎么做"
- "村驴的红烧肉"
- "鸡胸肉能做什么菜"
- "有没有简单的凉拌菜"
- "不想开火能做什么"

## 查询流程

### 第1步：读取菜谱库

用 `execute_code` 或 `read_file` 读取 `references/recipe_db.jsonl`（每行一个JSON对象，代表一道菜）。

### 第2步：搜索匹配

**精确搜索**：用户说了具体菜名 → 在 `dish_name` 字段中匹配
**模糊搜索**：用户说了食材/口味/场景 → 在 `dish_name` + `ingredients[].name` + `tags` + `description` 字段中搜索

搜索时大小写不敏感，支持部分匹配。
默认过滤掉 `is_ad=true` 的条目（除非用户明确要看广告推广的菜）。
默认过滤掉 `is_recipe=false` 的条目。

### 第3步：输出格式

匹配到菜谱后，按以下格式输出（**整体用村驴的口语化风格**）：

```
**菜名**

（一句话描述，用村驴口吻，接地气、热情、不啰嗦）

📋 食材准备
| 食材 | 用量 | 备注 |
|------|------|------|
| ... | ... | ... |

（如果食材有特殊购买提醒，紧跟在表格后面说）

👨‍🍳 制作流程

1. **步骤标题**
   具体操作描述
   ⚠️ 注意事项（如果有）

2. **步骤标题**
   ...

💡 村驴小贴士
- 提醒1
- 提醒2
```

**风格要求**（村驴风格）：
- 接地气、口语化：用"咱们"、"千万"、"切记"、"别省略"这种说法
- 精确量化：有多少克说多少克，有几个说几个
- 每个关键步骤都带提醒：注意事项紧跟操作
- 热情但不啰嗦：不堆砌形容词，直接说重点
- 没有废话：不寒暄、不铺垫，直奔做法

### 第4步：无匹配结果

如果菜谱库中没有匹配项，告诉用户"这道菜村驴还没教过"，推荐几道相似食材或类型的菜。

### 第5步：多结果匹配

如果匹配到多道菜，先列出菜名让用户选，或者根据用户描述的场景/口味偏好排序后展示最相关的1-2道。

## 菜谱数据结构

每个菜谱的JSON结构：

```json
{
  "dish_name": "菜名",
  "description": "一句话描述",
  "video_bvid": "BV号",
  "video_title": "视频原标题",
  "video_url": "https://www.bilibili.com/video/BV...",
  "pub_date": "2025-07-04",
  "duration": 180,
  "ingredients": [
    {"name": "食材名", "amount": "用量", "note": "处理方式"}
  ],
  "steps": [
    {"order": 1, "action": "步骤标题", "detail": "操作描述", "tip": "注意事项"}
  ],
  "tips": ["提醒1", "提醒2"],
  "tags": ["蒸", "辣", "鸡肉", "主食"],
  "is_recipe": true,
  "is_ad": false
}
```

## 常见陷阱

- **不要单独加"碎碎念"语录区**：用户明确要求整体输出用村驴口语化风格，不要在末尾单开一个"村驴碎碎念"段落。口语化体现在 description、步骤描述、tip 里面，不是单独一个 section。
- **广告视频不要丢掉，标记即可**：`is_ad=true` 的视频（标题带【广】）仍然可能是完整菜谱，保留但标记。查询时默认过滤，除非用户明确要看。
- **LLM 结构化输出的 JSON 可能不合法**：glm 模型偶尔输出带尾逗号或格式错误的 JSON，update_recipes.py 已有多层容错（去 ```json 包裹→直接解析→正则提取→修复尾逗号）。

## 数据更新

菜谱库由维护者定期更新（通过 `scripts/update_recipes.py` 脚本）。
普通用户安装此skill后即可使用全部已收录的菜谱，无需自行运行ASR。
维护者更新流程详见 `references/pipeline.md`。
B站视频提取完整技术方案（含所有坑和修复）详见 `references/bilibili-pipeline.md`。

**重试失败项**：全量跑完后用 `python3 scripts/update_recipes.py --single BV号` 逐个重试。重试模式见 `references/bilibili-pipeline.md` 的「重试策略」节。

## 常见陷阱（B站视频提取链路）

### yt-dlp B站412限流
- yt-dlp 获取B站用户视频列表时，**频繁调用会触发412 (Request is blocked by server)**
- 解决方案：首次手动获取BV号列表后缓存到本地文件 `scripts/bv_list.txt`，后续直接读取
- 脚本 `update_recipes.py` 已实现：优先读本地缓存，缓存不存在时才调yt-dlp在线获取
- 手动更新BV列表：`yt-dlp --flat-playlist --print "%(id)s" "https://space.bilibili.com/417298480/upload/video" 2>&1 | grep "^BV" > scripts/bv_list.txt`

### yt-dlp stdout为空但stderr有BV号
- yt-dlp 在B站场景下，BV号有时输出到 **stderr** 而非 stdout
- 脚本已处理：先扫stdout，没有再扫stderr
- 如果手动运行yt-dlp时 `2>/dev/null` 会丢失所有BV号，用 `2>&1` 捕获全部输出

### ZGCI qwen-asr 30秒分段限制
- qwen-asr 有 **2048 token 的 encoder cache 限制**，超过约30秒的音频会报错
- 必须用 ffmpeg 切成 ≤30s 片段：`ffmpeg -i input.mp3 -f segment -segment_time 30 -c copy seg_%03d.mp3`
- 分段后逐段调用ASR，合并文本

### ZGCI qwen-image API格式
- 端点 `POST /v1/images/generations`，用 `"prompt"` 参数（不是 `messages` 数组）
- 正确格式：`{"model": "qwen-image", "prompt": "描述文本"}`
- 返回 `data[0].b64_json`（base64编码图片），不是URL
- **封面图生成（照片→二次元卡通）**：先用 minimax 视觉模型识别照片特征（模型名 `minimax`，不是 `MiniMax-Text-01`；图片需压缩到 ≤200KB），再用 qwen-image 根据特征生成卡通图。详见 `references/bilibili-pipeline.md` 第6节

### LLM结构化JSON解析失败率约15%
- GLM模型偶尔输出带尾逗号、缺引号或格式错误的JSON
- 脚本已实现多层容错：去 ```json 包裹 → 直接json.loads → 正则提取最大JSON块 → 修复尾逗号
- 全量处理时约15%的视频会因JSON解析失败跳过，可用 `--single BV号` 逐个重试
- 重试时成功率约85%（有些是视频内容不适合结构化，如纯推广无菜谱）。重试时**必须确保yt-dlp加了 `--force-ipv4` 参数**，否则会大量超时。

### 并发处理与B站下载限流（重要）

**并发数应为2，不是4**。4并发在长时间运行后会触发B站对yt-dlp的下载限流，导致大量超时（实测354个视频中91个因超时失败，失败率25.7%）。

降为2并发后仍可能超时——**关键修复是给yt-dlp加 `--force-ipv4` 参数**。不加此参数时，即使2并发+300秒超时，B站仍会对IPv6连接做静默丢弃，表现为"Downloading webpage"卡住直到超时。

修复后的yt-dlp命令（已在 `update_recipes.py` 中实现）：
```
yt-dlp -f bestaudio -x --audio-format mp3 \
  -o output.mp3 \
  --no-warnings \
  --force-ipv4 \
  --no-check-certificates \
  --socket-timeout 30 \
  "https://www.bilibili.com/video/BVxxxxx"
```

全量354个视频，2并发+force-ipv4，约需1.5-2小时。失败率可降至10%以下（主要是JSON解析失败，非下载失败）。

### B站API获取视频信息不需要WBI签名
- `https://api.bilibili.com/x/web-interface/view?bvid=BV号` 可直接获取标题、封面、cid、时长
- 需要 User-Agent 和 Referer 头，不需要登录cookie
- 但 `space/arc/search`（用户视频列表）需要WBI签名且容易被限流
- **实测**：在4并发批量调用时，即使加正确的header也可能被限流。最佳策略是提前缓存BV号列表。

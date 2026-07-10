# B站视频→结构化数据提取 Pipeline

本文档记录从B站视频批量提取结构化数据的完整技术方案，基于村驴菜谱库（354个视频）的实战经验。

## 整体流程

```
B站视频 → yt-dlp下载音频 → ffmpeg分段30s → ZGCI qwen-asr转文字 → LLM结构化 → JSONL存储
```

## 各环节详解

### 1. 获取视频BV号列表

**推荐方案**：手动获取一次，缓存到本地文件。

```bash
yt-dlp --flat-playlist --print "%(id)s" \
  "https://space.bilibili.com/417298480/upload/video" 2>&1 | grep "^BV" > scripts/bv_list.txt
```

**坑**：
- B站 `space/arc/search` API 需要WBI签名，且频繁调用触发412限流
- yt-dlp 获取用户视频列表也会被限流（412），但不如API严格
- yt-dlp 有时把BV号输出到 stderr 而非 stdout，用 `2>&1` 捕获全部输出
- 缓存到本地后，后续直接读文件，完全绕过限流

### 2. 下载视频音频

```bash
yt-dlp -f bestaudio -x --audio-format mp3 \
  -o output.mp3 \
  --no-warnings \
  --force-ipv4 \
  --no-check-certificates \
  --socket-timeout 30 \
  "https://www.bilibili.com/video/BVxxxxx"
```

**关键参数**：
- `--force-ipv4`：**必须加**。B站对IPv6连接做静默丢弃，不加会卡在"Downloading webpage"直到超时。这是最大的坑。
- `--socket-timeout 30`：防止连接挂死
- `--no-check-certificates`：避免SSL证书问题中断下载
- 超时设为300秒（subprocess timeout），大部分视频30秒内完成下载

**并发数**：≤2。4并发在长时间运行后会触发B站下载限流，实测354个视频中91个超时失败（25.7%失败率）。2并发+force-ipv4后失败率降至10%以下。

### 3. 音频分段

```bash
ffmpeg -y -i input.mp3 \
  -f segment -segment_time 30 \
  -c copy seg_%03d.mp3
```

ZGCI qwen-asr 有约2048 token的encoder cache限制，超过30秒的音频会报错。必须切成≤30s片段，逐段调用ASR，最后合并文本。

### 4. ZGCI qwen-asr 语音转文字

- 端点：`POST https://hub.zgci.org/v1/audio/transcriptions`
- 模型名：`qwen-asr`
- 认证：`Authorization: Bearer <key>`（存储在 `~/.hermes/.zgci_key`）
- 请求格式：multipart/form-data，字段 `model=qwen-asr` + `file=音频文件`
- 返回：`{"text": "转录文本"}`
- 超时：120秒/段

**坑**：
- ZGCI Hub 端点是 `hub.zgci.org`（不是 `.ai`）
- SSL证书可能过期，需要 `ssl.CERT_NONE`
- 每段之间sleep 0.5秒，避免API限流

### 5. LLM结构化

用ZGCI GLM模型（`POST /v1/chat/completions`，model=`glm`），将ASR文本提取为结构化JSON。

**JSON解析失败率约15%**，原因和修复：
- GLM偶尔输出带尾逗号的JSON → `re.sub(r',\s*}', '}', ...)` 修复
- GLM偶尔在JSON外面包 ` ```json ` → 先strip再解析
- GLM偶尔输出不完整JSON → 正则提取最大`{...}`块

多层容错顺序：
1. 去掉 ```json 包裹
2. 直接 `json.loads`
3. 正则提取 `{...}` 块
4. 修复尾逗号后重试

### 6. ZGCI qwen-image 文生图（用于封面图）

- 端点：`POST https://hub.zgci.org/v1/images/generations`
- 模型名：`qwen-image`
- **用 `prompt` 参数**（不是 `messages` 数组）
- 正确格式：`{"model": "qwen-image", "prompt": "描述文本"}`
- 返回 `data[0].b64_json`（base64编码图片），不是URL
- 需要base64解码后写入文件

#### 封面图生成：照片→二次元卡通风格

基于真人照片生成二次元卡通封面，需要 **两步多模型协作**：

1. **用 minimax 视觉模型识别照片特征**：将照片压缩到 ≤200KB（PIL resize 到 512×512 + JPEG quality 85），base64 编码后用 data URI 发送给 minimax，要求输出发型、发色、脸型、五官、衣着等结构化描述。
   - 模型名：`minimax`（不是 `MiniMax-Text-01`，后者会 model_not_found）
   - 端点：`POST /v1/chat/completions`，content 数组含 `image_url`(data URI) + `text`
   - 大图必须压缩：超过 500KB 会超时

2. **用 qwen-image 根据特征生成卡通图**：将 minimax 输出的外貌特征描述转化为英文 prompt，加入目标风格关键词（anime style, cartoon chef, warm color palette 等），调用 qwen-image 生成。
   - prompt 越具体越好：发型、发色、脸型、眼镜、衣着、配饰、背景、色调都要明确
   - 风格关键词：`anime style illustration, clean flat illustration style, bright colors, high quality detail`
   - 返回 b64_json，base64 decode 后写入 .png 文件

**踩坑记录**：
- `MiniMax-Text-01` 模型名不存在，正确名称是 `minimax`
- qwen-image 用 `messages` 参数会报 400 `"prompt cannot be empty"`，必须用 `prompt` 参数
- minimax 大图超时（120s+），必须先压缩图片再发送

## 数据质量统计（354个视频全量处理 + 重试，2026-07-10）

| 指标 | 数值 |
|------|------|
| 总视频 | 354 |
| 成功入库 | 340（96.0%成功率） |
| 首轮成功 | 260（4并发，91个下载超时） |
| 重试成功 | +80（2并发+force-ipv4） |
| 最终失败 | 14（JSON解析失败，非下载失败） |
| 最终成功率 | 96.0%（340/354） |
| 广告标记 | 21条 |
| 非菜谱 | 3条 |
| 正菜谱 | 318条 |
| 食材种类 | 1,084 |
| 缺步骤/食材 | 各1条 |
| JSON解析失败率 | ~15%（首轮），重试后降至~4% |
| 数据库大小 | 1.4 MB |

## 重试策略

失败的视频用 `--single BV号` 逐个重试。大部分超时失败的视频在加 `--force-ipv4` 后可以成功下载。

**关键教训**：首轮4并发跑了354个视频，260成功91失败（25.7%失败率），全部失败原因是yt-dlp下载超时。重试时降到2并发+`--force-ipv4`，91个中77个成功（85%重试成功率）。最终14个失败全是JSON解析问题，非下载问题。

**重试脚本模式**：
```python
# 1. 从日志收集失败BV号
#    grep "❌" /tmp/cunlv_full_run.log | grep -o "BV[0-9A-Za-z]*" | sort -u > failed_bvs.txt
# 2. 排除已成功的：对比 recipe_db.jsonl 中已有的 video_bvid
# 3. 2并发 ThreadPoolExecutor + process_video() + append_recipe()
# 4. 重试脚本需import update_recipes模块的函数
```

## 并发处理经验总结

| 并发数 | force-ipv4 | 下载失败率 | 总耗时(354视频) | 说明 |
|--------|-----------|-----------|----------------|------|
| 4（串行fallback） | 否 | 25.7% | ~1h | 大量超时 |
| 2 | 是 | <5% | ~2.5h | 稳定可靠 |

**结论**：B站下载场景下，2并发+force-ipv4是最佳配置。不要追求高并发，B站限流比API限流更严格且更难恢复。

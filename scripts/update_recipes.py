#!/usr/bin/env python3
"""
村驴菜谱库全量/增量更新脚本

功能：
1. 从B站获取村驴（mid=417298480）全部视频列表
2. 下载视频音频，用ZGCI qwen-asr做语音转文字
3. 用ZGCI glm模型将ASR文本结构化为菜谱JSON
4. 写入 recipe_db.jsonl

使用方式：
  python3 update_recipes.py                    # 增量更新（只处理新视频）
  python3 update_recipes.py --full             # 全量重建
  python3 update_recipes.py --single BV1xxxxxx # 处理单个视频

依赖：
  - yt-dlp (获取视频列表+下载音频)
  - ffmpeg (音频分段)
  - ZGCI Hub API key (~/.hermes/.zgci_key)

作者: Ryder
"""

import json
import os
import sys
import ssl
import time
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.request
import urllib.parse
from pathlib import Path
from datetime import datetime

# === 配置 ===
CUNLV_MID = 417298480
CUNLV_NAME = "村驴"
SKILL_DIR = Path(__file__).parent.parent
DB_PATH = SKILL_DIR / "references" / "recipe_db.jsonl"
TEMP_DIR = Path("/tmp/cunlv_update")
ASR_SEGMENT_SECONDS = 30  # qwen-asr 的 token 限制，30秒一段比较安全

# ZGCI API
ZGCI_KEY = Path(os.path.expanduser("~/.hermes/.zgci_key")).read_text().strip()
ZGCI_BASE = "https://hub.zgci.org/v1"

# SSL context (ZGCI 证书可能过期)
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def get_existing_bvids():
    """读取已有菜谱库，返回已处理的BV号集合"""
    if not DB_PATH.exists():
        return set()
    bvids = set()
    with open(DB_PATH, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                recipe = json.loads(line)
                bvid = recipe.get("video_bvid", "")
                if bvid:
                    bvids.add(bvid)
            except json.JSONDecodeError:
                continue
    return bvids


def get_video_list():
    """获取村驴全部视频BV号列表（优先本地缓存，备选yt-dlp）"""
    print("正在获取视频列表...")
    
    # 方案1：从本地BV号列表文件读取（最快，不触发限流）
    local_list = Path(__file__).parent / "bv_list.txt"
    if local_list.exists():
        bvids = []
        with open(local_list) as f:
            for line in f:
                line = line.strip()
                if line.startswith("BV"):
                    bvids.append(line)
        if bvids:
            print(f"从本地缓存获取到 {len(bvids)} 个视频")
            return bvids
    
    # 方案2：用yt-dlp在线获取（可能被限流）
    print("本地缓存不存在，尝试用yt-dlp获取...")
    result = subprocess.run(
        [
            "yt-dlp", "--flat-playlist", "--print", "%(id)s",
            f"https://space.bilibili.com/{CUNLV_MID}/upload/video"
        ],
        capture_output=True, text=True, timeout=180
    )
    bvids = []
    for line in result.stdout.strip().split("\n"):
        line = line.strip()
        if line.startswith("BV"):
            bvids.append(line)
    if not bvids:
        for line in result.stderr.strip().split("\n"):
            line = line.strip()
            if line.startswith("BV"):
                bvids.append(line)
    print(f"yt-dlp获取到 {len(bvids)} 个视频")
    return bvids


def get_video_info(bvid):
    """通过B站API获取视频标题、发布日期、时长、cid"""
    url = f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
        "Referer": "https://www.bilibili.com"
    })
    resp = urllib.request.urlopen(req, context=CTX, timeout=15)
    data = json.loads(resp.read())["data"]
    return {
        "bvid": bvid,
        "aid": data["aid"],
        "cid": data["cid"],
        "title": data["title"],
        "pubdate": datetime.fromtimestamp(data["pubdate"]).strftime("%Y-%m-%d"),
        "duration": data["duration"],
        "desc": data.get("desc", ""),
    }


def download_audio(bvid, output_path):
    """用 yt-dlp 下载视频音频"""
    result = subprocess.run(
        [
            "yt-dlp", "-f", "bestaudio", "-x", "--audio-format", "mp3",
            "-o", str(output_path),
            "--no-warnings",
            "--force-ipv4",
            "--no-check-certificates",
            "--socket-timeout", "30",
            f"https://www.bilibili.com/video/{bvid}"
        ],
        capture_output=True, text=True, timeout=300
    )
    return output_path.exists()


def split_audio(audio_path, segment_dir, segment_seconds=ASR_SEGMENT_SECONDS):
    """用 ffmpeg 将音频切分成指定秒数的片段"""
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(audio_path),
            "-f", "segment", "-segment_time", str(segment_seconds),
            "-c", "copy", str(segment_dir / "seg_%03d.mp3")
        ],
        capture_output=True, text=True, timeout=30
    )
    segments = sorted(segment_dir.glob("seg_*.mp3"))
    return segments


def asr_transcribe(audio_path):
    """用 ZGCI qwen-asr 做语音转文字"""
    # 构建 multipart/form-data
    with open(audio_path, "rb") as f:
        file_data = f.read()

    boundary = "----FormBoundary7MA4YWxkTrZu0gW"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="model"\r\n\r\n'
        f"qwen-asr\r\n"
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{audio_path.name}"\r\n'
        f"Content-Type: audio/mpeg\r\n\r\n"
    ).encode() + file_data + f"\r\n--{boundary}--\r\n".encode()

    req = urllib.request.Request(
        f"{ZGCI_BASE}/audio/transcriptions",
        data=body,
        headers={
            "Authorization": f"Bearer {ZGCI_KEY}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        }
    )
    resp = urllib.request.urlopen(req, context=CTX, timeout=120)
    result = json.loads(resp.read())
    return result.get("text", "")


def transcribe_video(bvid, video_info):
    """完整转录一个视频：下载→分段→ASR→合并"""
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    audio_path = TEMP_DIR / f"{bvid}.mp3"
    segment_dir = TEMP_DIR / f"{bvid}_segs"

    # 清理旧的分段目录
    if segment_dir.exists():
        import shutil
        shutil.rmtree(segment_dir)
    segment_dir.mkdir()

    # 下载音频
    print(f"  下载音频...")
    if not download_audio(bvid, audio_path):
        print(f"  ❌ 音频下载失败")
        return None

    # 分段
    segments = split_audio(audio_path, segment_dir)
    if not segments:
        print(f"  ❌ 音频分段失败")
        return None

    # ASR
    print(f"  转录 {len(segments)} 段...")
    texts = []
    for i, seg in enumerate(segments):
        try:
            text = asr_transcribe(seg)
            if text:
                texts.append(text)
            print(f"    段 {i+1}/{len(segments)}: {text[:50]}...")
        except Exception as e:
            print(f"    段 {i+1} 失败: {e}")
        time.sleep(0.5)

    # 清理临时文件
    audio_path.unlink(missing_ok=True)
    import shutil
    shutil.rmtree(segment_dir, ignore_errors=True)

    return "\n".join(texts)


def structure_recipe(asr_text, video_info):
    """用 ZGCI glm 模型将ASR文本结构化为菜谱JSON"""
    prompt = f"""你是一个菜谱结构化助手。下面是B站美食UP主"村驴"一期视频的语音转文字内容。
请提取出结构化的菜谱信息，输出JSON格式。

要求：
1. 菜名简洁准确
2. 食材和配料要列出具体用量（原文说了多少克就写多少克，说了几个就写几个，没说就用"适量"）
3. 流程步骤要按时间顺序，每步标注关键动作和注意事项
4. 村驴贴士：记录她的关键提醒和口语化建议
5. tags字段：列出这道菜的关键标签（如烹饪方式、主要食材、口味、难度等）
6. 判断 is_ad：如果视频是广告推广（标题带【广】或内容以推广为主），is_ad=true
7. 判断 is_recipe：如果视频不是菜谱教程（如日常分享、通知等），is_recipe=false

只输出JSON，不要其他文字。

输出JSON格式：
{{
  "dish_name": "菜名",
  "description": "一句话描述这道菜（用村驴的口语化风格）",
  "video_bvid": "{video_info['bvid']}",
  "video_title": "{video_info['title']}",
  "video_url": "https://www.bilibili.com/video/{video_info['bvid']}",
  "pub_date": "{video_info['pubdate']}",
  "duration": {video_info['duration']},
  "ingredients": [
    {{"name": "食材名", "amount": "用量", "note": "处理方式或备注"}}
  ],
  "steps": [
    {{"order": 1, "action": "步骤标题", "detail": "具体操作描述", "tip": "注意事项（可选）"}}
  ],
  "tips": ["村驴的关键提醒1", "村驴的关键提醒2"],
  "tags": ["标签1", "标签2"],
  "is_recipe": true,
  "is_ad": false
}}

以下是ASR文本：
{asr_text}"""

    data = json.dumps({
        "model": "glm",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 4096
    }).encode()

    req = urllib.request.Request(
        f"{ZGCI_BASE}/chat/completions",
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {ZGCI_KEY}"
        }
    )
    resp = urllib.request.urlopen(req, context=CTX, timeout=120)
    result = json.loads(resp.read())
    content = result["choices"][0]["message"]["content"]

    # 提取JSON（处理 ```json 包裹和脏数据）
    # 先去掉 ```json ... ``` 包裹
    cleaned = re.sub(r'^```(?:json)?\s*', '', content.strip(), flags=re.MULTILINE)
    cleaned = re.sub(r'\s*```$', '', cleaned.strip())
    # 尝试直接解析
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    # 回退：正则提取最大的JSON块
    json_match = re.search(r'\{[\s\S]*\}', content)
    if json_match:
        try:
            return json.loads(json_match.group())
        except json.JSONDecodeError as e:
            # 最后尝试：修复常见JSON错误（尾逗号等）
            fixed = re.sub(r',\s*}', '}', json_match.group())
            fixed = re.sub(r',\s*]', ']', fixed)
            try:
                return json.loads(fixed)
            except json.JSONDecodeError:
                raise ValueError(f"JSON解析失败: {e}\n原始内容: {content[:500]}")
    else:
        raise ValueError(f"无法从响应中提取JSON: {content[:200]}")


def process_video(bvid):
    """处理单个视频的完整流程"""
    # 获取视频信息
    video_info = get_video_info(bvid)
    print(f"\n处理: {bvid} - {video_info['title']}")

    # 转录
    asr_text = transcribe_video(bvid, video_info)
    if not asr_text:
        print(f"  ❌ 转录失败")
        return None

    # 结构化
    print(f"  结构化...")
    try:
        recipe = structure_recipe(asr_text, video_info)
        print(f"  ✅ {recipe['dish_name']} - {len(recipe.get('ingredients', []))}种食材, {len(recipe.get('steps', []))}步")
        return recipe
    except Exception as e:
        print(f"  ❌ 结构化失败: {e}")
        return None


def append_recipe(recipe):
    """将菜谱追加到数据库"""
    with open(DB_PATH, "a") as f:
        f.write(json.dumps(recipe, ensure_ascii=False) + "\n")


def main():
    mode = "incremental"
    single_bvid = None

    if "--full" in sys.argv:
        mode = "full"
    elif "--single" in sys.argv:
        mode = "single"
        idx = sys.argv.index("--single")
        single_bvid = sys.argv[idx + 1]

    # 确保数据库目录存在
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    if mode == "single":
        # 处理单个视频
        print(f"单视频模式: {single_bvid}")
        recipe = process_video(single_bvid)
        if recipe:
            print(json.dumps(recipe, ensure_ascii=False, indent=2))
        return

    # 获取已有BV号
    existing = get_existing_bvids() if mode == "incremental" else set()

    if mode == "full":
        # 全量模式：备份旧数据库，从头开始
        if DB_PATH.exists():
            backup_path = DB_PATH.with_suffix(".jsonl.bak")
            DB_PATH.rename(backup_path)
            print(f"旧数据库已备份到 {backup_path}")
        existing = set()

    # 获取视频列表
    all_bvids = get_video_list()
    new_bvids = [bv for bv in all_bvids if bv not in existing]
    print(f"已有 {len(existing)} 个，新增 {len(new_bvids)} 个待处理")

    if not new_bvids:
        print("没有新视频需要处理")
        return

    # 逐个处理（并发）
    MAX_WORKERS = 2  # 并发数：B站下载限流严重，2并发更稳定
    success = 0
    failed = 0
    results_lock = threading.Lock()

    def process_one(bvid, idx, total):
        nonlocal success, failed
        print(f"\n[{idx}/{total}] ", end="", flush=True)
        try:
            recipe = process_video(bvid)
            if recipe:
                with results_lock:
                    append_recipe(recipe)
                    success += 1
                print(f"  ✅ [{idx}/{total}] {recipe.get('dish_name', bvid)}")
            else:
                with results_lock:
                    failed += 1
                print(f"  ❌ [{idx}/{total}] {bvid} 处理失败")
        except Exception as e:
            with results_lock:
                failed += 1
            print(f"  ❌ [{idx}/{total}] {bvid} 异常: {e}")

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = []
        for i, bvid in enumerate(new_bvids):
            futures.append(executor.submit(process_one, bvid, i + 1, len(new_bvids)))
        for future in as_completed(futures):
            future.result()

    print(f"\n{'='*50}")
    print(f"完成！成功 {success}，失败 {failed}")
    print(f"数据库路径: {DB_PATH}")


if __name__ == "__main__":
    main()

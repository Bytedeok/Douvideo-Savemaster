"""
负责将视频文件下载到本地 downloads 目录，并以 SSE 事件流的形式报告进度。
"""

import json
import re
import time
import logging
from pathlib import Path
from typing import AsyncGenerator

import httpx

logger = logging.getLogger(__name__)

_CHUNK_SIZE = 65536  # 64 KB

_DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/17.0 Mobile/15E148 Safari/604.1"
    ),
    "Referer": "https://www.douyin.com/",
}


def sanitize_filename(raw: str, aweme_id: str) -> str:
    """生成安全的本地文件名，去除特殊字符，避免路径穿越。"""
    # 只保留中文、字母、数字、空格、下划线、连字符
    name = re.sub(r'[^\w一-鿿\s\-]', '', raw).strip()
    name = re.sub(r'\s+', '_', name)
    name = name[:60] or "video"  # 限制长度，兜底
    return f"{name}_{aweme_id}.mp4"


async def download_video(
    play_url: str,
    aweme_id: str,
    title: str,
    dest_dir: Path,
) -> AsyncGenerator[str, None]:
    """
    异步生成器：下载视频并持续 yield JSON 格式的 SSE 数据行。

    事件类型：
      {"type": "progress", "percent": 42.5, "downloaded": 1048576, "total": 2097152}
      {"type": "done",     "filename": "xxx.mp4"}
      {"type": "error",    "message": "..."}
    """
    filename = sanitize_filename(title, aweme_id)
    dest_path = dest_dir / filename

    # 若文件已存在且完整，跳过下载直接返回
    if dest_path.exists() and dest_path.stat().st_size > 0:
        logger.info("文件已存在，跳过下载: %s", dest_path)
        yield _event("done", filename=filename)
        return

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            headers=_DOWNLOAD_HEADERS,
            timeout=httpx.Timeout(connect=10, read=60, write=60, pool=10),
        ) as client:
            async with client.stream("GET", play_url) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("content-length", 0))
                downloaded = 0
                last_yield_time = 0.0

                with open(dest_path, "wb") as f:
                    async for chunk in resp.aiter_bytes(_CHUNK_SIZE):
                        f.write(chunk)
                        downloaded += len(chunk)

                        # 限制推送频率：每 200 ms 或每完成 5% 推送一次
                        now = time.monotonic()
                        if now - last_yield_time >= 0.2:
                            percent = (downloaded / total * 100) if total else 0.0
                            yield _event(
                                "progress",
                                percent=round(percent, 1),
                                downloaded=downloaded,
                                total=total,
                            )
                            last_yield_time = now

        yield _event("done", filename=filename)

    except httpx.HTTPStatusError as e:
        _cleanup(dest_path)
        yield _event("error", message=f"HTTP 错误 {e.response.status_code}：播放地址可能已失效，请重新解析")
    except httpx.TimeoutException:
        _cleanup(dest_path)
        yield _event("error", message="下载超时，请检查网络后重试")
    except Exception as e:
        _cleanup(dest_path)
        logger.exception("下载异常")
        yield _event("error", message=f"下载失败：{e}")


def _event(event_type: str, **kwargs) -> str:
    return json.dumps({"type": event_type, **kwargs}, ensure_ascii=False)


def _cleanup(path: Path) -> None:
    """下载中断时删除不完整文件。"""
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass

"""
解析逗音分享链接，提取视频无水印播放地址。

注意：本模块依赖逗音内部 API，接口结构随时可能变动。
如遇解析失败，通常是接口已更新，需要适配新的响应结构。
"""

import re
import json
import logging
from typing import Optional, Tuple
import httpx

from schemas import VideoInfo

logger = logging.getLogger(__name__)

# 模拟移动端浏览器，避免被直接拒绝
_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.0 Mobile/15E148 Safari/604.1"
)

_BASE_HEADERS = {
    "User-Agent": _MOBILE_UA,
    "Referer": "https://www.douyin.com/",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


async def parse_share_url(share_url: str) -> VideoInfo:
    """
    主入口：传入分享短链，返回 VideoInfo（含无水印播放地址）。
    内部按顺序尝试多种解析策略，全部失败才抛出异常。
    """
    async with httpx.AsyncClient(
        follow_redirects=True,
        headers=_BASE_HEADERS,
        timeout=20,
        trust_env=True,   # 读取系统代理 / 环境变量里的 HTTP_PROXY / HTTPS_PROXY
    ) as client:
        real_url, aweme_id = await _resolve_redirect(client, share_url)
        logger.info("重定向后地址: %s，aweme_id: %s", real_url, aweme_id)

        # 策略 1：iesdouyin 旧版 API（无需 token，历史上较稳定）
        try:
            return await _fetch_via_iesdouyin(client, aweme_id)
        except Exception as e:
            logger.warning("iesdouyin API 失败: %s，尝试 web API", e)

        # 策略 2：逗音 web API
        try:
            return await _fetch_via_web_api(client, aweme_id)
        except Exception as e:
            logger.warning("web API 失败: %s，尝试解析页面 HTML", e)

        # 策略 3：解析视频详情页内嵌 JSON
        try:
            return await _fetch_via_html(client, real_url, aweme_id)
        except Exception as e:
            logger.warning("HTML 解析失败: %s", e)

        raise ValueError(
            "三种解析策略均失败。可能原因：\n"
            "1. 链接已过期或视频已删除\n"
            "2. 逗音接口结构已更新（需要适配新 API）\n"
            "3. 视频为私密内容，无法公开访问"
        )


# ──────────────────────────────────────────────
# 内部辅助函数
# ──────────────────────────────────────────────

async def _resolve_redirect(client: httpx.AsyncClient, url: str) -> Tuple[str, str]:
    """跟随重定向，拿到真实页面地址并提取 aweme_id。"""
    resp = await client.get(url)
    final_url = str(resp.url)

    aweme_id = _extract_aweme_id(final_url)
    if not aweme_id:
        # 有时短链重定向到中间页，HTML 里有真实地址
        aweme_id = _extract_aweme_id_from_html(resp.text)
    if not aweme_id:
        raise ValueError(f"无法从重定向地址中提取视频 ID：{final_url}")

    return final_url, aweme_id


def _extract_aweme_id(url: str) -> Optional[str]:
    patterns = [
        r"/video/(\d{15,20})",
        r"aweme_id=(\d{15,20})",
        r"/(\d{15,20})(?:[/?#]|$)",
    ]
    for pat in patterns:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def _extract_aweme_id_from_html(html: str) -> Optional[str]:
    patterns = [
        r'"aweme_id"\s*:\s*"?(\d{15,20})"?',
        r"aweme_id=(\d{15,20})",
    ]
    for pat in patterns:
        m = re.search(pat, html)
        if m:
            return m.group(1)
    return None


async def _fetch_via_iesdouyin(client: httpx.AsyncClient, aweme_id: str) -> VideoInfo:
    url = "https://www.iesdouyin.com/web/api/v2/aweme/iteminfo/"
    resp = await client.get(url, params={"item_ids": aweme_id})
    resp.raise_for_status()
    data = resp.json()

    items = data.get("item_list") or []
    if not items:
        raise ValueError(f"iesdouyin API 返回空列表，aweme_id={aweme_id}")

    return _parse_item(items[0])


async def _fetch_via_web_api(client: httpx.AsyncClient, aweme_id: str) -> VideoInfo:
    url = "https://www.douyin.com/aweme/v1/web/aweme/detail/"
    params = {
        "aweme_id": aweme_id,
        "aid": "1128",
        "version_name": "23.5.0",
        "device_platform": "android",
        "os_version": "2333",
    }
    resp = await client.get(url, params=params)
    resp.raise_for_status()
    data = resp.json()

    detail = data.get("aweme_detail")
    if not detail:
        raise ValueError(f"web API 未返回视频详情，aweme_id={aweme_id}")

    return _parse_item(detail)


async def _fetch_via_html(
    client: httpx.AsyncClient, page_url: str, aweme_id: str
) -> VideoInfo:
    """
    从视频详情页 HTML 中提取内嵌的 __NEXT_DATA__ JSON 或 render data。
    这是最后的 fallback，结构最容易变动。
    """
    resp = await client.get(page_url)
    html = resp.text

    # 尝试 __NEXT_DATA__
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if m:
        try:
            next_data = json.loads(m.group(1))
            # 路径因页面版本不同而异
            aweme_detail = (
                next_data.get("props", {})
                .get("pageProps", {})
                .get("aweme_detail")
                or next_data.get("props", {})
                .get("initialState", {})
                .get("aweme", {})
                .get("detail")
            )
            if aweme_detail:
                return _parse_item(aweme_detail)
        except json.JSONDecodeError:
            pass

    # 尝试 RENDER_DATA
    m = re.search(r'id="RENDER_DATA"[^>]*>(.*?)</script>', html, re.S)
    if m:
        try:
            render_data = json.loads(m.group(1).strip())
            # 遍历所有键寻找含有 aweme_detail 的对象
            detail = _deep_find(render_data, "aweme_detail")
            if detail:
                return _parse_item(detail)
        except (json.JSONDecodeError, AttributeError):
            pass

    raise ValueError("页面 HTML 中未找到视频数据，页面结构可能已更新")


def _parse_item(item: dict) -> VideoInfo:
    """从 API 响应的单个视频对象中提取所需字段。"""
    aweme_id = str(item.get("aweme_id", ""))
    title = item.get("desc") or f"video_{aweme_id}"
    author = (
        item.get("author", {}).get("nickname")
        or item.get("author_user_id", "unknown")
    )

    video = item.get("video", {})

    # 无水印地址：优先 play_addr，其次 download_addr
    # wm_video_url / wm_video_url_H264 是带水印版，不取
    play_url = _pick_url(
        video.get("play_addr", {}).get("url_list")
        or video.get("download_addr", {}).get("url_list")
    )
    if not play_url:
        raise ValueError("API 响应中未找到可用的播放地址")

    cover_url = _pick_url(
        video.get("cover", {}).get("url_list")
        or video.get("origin_cover", {}).get("url_list")
    ) or ""

    return VideoInfo(
        aweme_id=aweme_id,
        title=title,
        author=author,
        cover_url=cover_url,
        play_url=play_url,
    )


def _pick_url(url_list: Optional[list]) -> Optional[str]:
    if not url_list:
        return None
    # url_list 中可能包含多个镜像，取第一个可用的
    for url in url_list:
        if url and url.startswith("http"):
            return url
    return None


def _deep_find(obj, key: str):
    """递归在嵌套 dict/list 中寻找指定 key 的值。"""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            result = _deep_find(v, key)
            if result is not None:
                return result
    elif isinstance(obj, list):
        for item in obj:
            result = _deep_find(item, key)
            if result is not None:
                return result
    return None

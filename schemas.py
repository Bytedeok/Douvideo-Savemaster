import re
from pydantic import BaseModel, field_validator
from typing import Optional


class ParseRequest(BaseModel):
    url: str

    @field_validator("url")
    @classmethod
    def must_look_like_douyin(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("链接不能为空")
        # 从分享文本中提取 URL（抖音复制的分享文案里包含链接）
        m = re.search(r'https?://[^\s]+douyin\.com[^\s]*', v)
        if m:
            return m.group(0).rstrip('，。,.')
        if not any(k in v for k in ("douyin.com", "iesdouyin.com")):
            raise ValueError("未找到逗音链接，请复制视频分享链接后粘贴")
        return v


class VideoInfo(BaseModel):
    aweme_id: str
    title: str
    author: str
    cover_url: str
    play_url: str


class ParseResponse(BaseModel):
    success: bool
    data: Optional[VideoInfo] = None
    error: Optional[str] = None


class DownloadRequest(BaseModel):
    play_url: str
    aweme_id: str
    title: str


class DownloadProgressEvent(BaseModel):
    type: str
    percent: float = 0.0
    downloaded: int = 0
    total: int = 0
    filename: Optional[str] = None
    message: Optional[str] = None

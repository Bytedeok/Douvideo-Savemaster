import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from schemas import ParseRequest, ParseResponse, DownloadRequest
from video_parser import parse_share_url
from downloader import download_video

# 可选：设置环境变量 ACCESS_TOKEN=你的密码 来开启访问保护
ACCESS_TOKEN = os.environ.get("ACCESS_TOKEN", "")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

DOWNLOADS_DIR = Path("downloads")
DOWNLOADS_DIR.mkdir(exist_ok=True)

app = FastAPI(title="逗音无水印视频下载", version="1.0.0")

app.mount("/static", StaticFiles(directory="static"), name="static")


@app.middleware("http")
async def token_auth(request: Request, call_next):
    """若设置了 ACCESS_TOKEN 环境变量，则要求请求带上 ?token=xxx 或 Cookie token=xxx"""
    if not ACCESS_TOKEN:
        return await call_next(request)
    if request.url.path in ("/api/health",):
        return await call_next(request)
    token = request.query_params.get("token") or request.cookies.get("token")
    if token != ACCESS_TOKEN:
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "未授权"}, status_code=401)
        # 普通页面重定向到登录页
        return FileResponse("static/login.html")
    resp = await call_next(request)
    resp.set_cookie("token", ACCESS_TOKEN, max_age=86400 * 30, httponly=True)
    return resp


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse("static/index.html")


@app.post("/api/parse", response_model=ParseResponse, summary="解析逗音分享链接")
async def api_parse(req: ParseRequest):
    """
    传入逗音分享短链，返回视频标题、作者、封面及无水印播放地址。
    不执行下载，只做解析。
    """
    try:
        video_info = await parse_share_url(req.url)
        return ParseResponse(success=True, data=video_info)
    except ValueError as e:
        return ParseResponse(success=False, error=str(e))
    except Exception as e:
        logging.getLogger(__name__).exception("解析异常")
        name = type(e).__name__
        if "ConnectError" in name or "Connect" in name:
            return ParseResponse(success=False, error="网络连接失败：无法访问抖音服务器。\n请检查：\n1. 网络是否正常\n2. 是否需要开启代理/VPN\n3. 防火墙是否拦截了请求")
        return ParseResponse(success=False, error=f"解析失败（{name}）：{e}")


@app.post("/api/download", summary="下载视频（SSE 进度流）")
async def api_download(req: DownloadRequest):
    """
    开始下载视频，以 Server-Sent Events 流返回实时进度。
    前端用 fetch + ReadableStream 消费，不能用 EventSource（后者仅支持 GET）。

    事件格式（data 字段为 JSON 字符串）：
      data: {"type": "progress", "percent": 42.5, "downloaded": 1048576, "total": 2097152}
      data: {"type": "done", "filename": "视频标题_aweme_id.mp4"}
      data: {"type": "error", "message": "..."}
    """
    async def event_stream():
        async for payload in download_video(
            play_url=req.play_url,
            aweme_id=req.aweme_id,
            title=req.title,
            dest_dir=DOWNLOADS_DIR,
        ):
            yield f"data: {payload}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # 禁用 Nginx 缓冲，确保实时推送
        },
    )


@app.get("/api/file/{filename}", summary="获取已下载的视频文件")
async def api_get_file(filename: str):
    """
    提供已下载视频文件的下载响应。
    filename 只允许包含安全字符，防止路径穿越。
    """
    # 安全校验：禁止路径穿越字符
    if any(c in filename for c in ("/", "\\", "..", ":")):
        raise HTTPException(status_code=400, detail="非法文件名")

    file_path = DOWNLOADS_DIR / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="文件不存在，请先下载")

    return FileResponse(
        path=file_path,
        filename=filename,
        media_type="video/mp4",
    )


@app.get("/api/health", include_in_schema=False)
async def health():
    return {"status": "ok"}

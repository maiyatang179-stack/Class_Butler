"""「光与秩序」新界面资源分发：/ui/<文件名> 白名单只读视图。

正式部署时 Django 直接出页面，反向代理不处理静态文件（见 deploy/proxy.conf），
DEBUG=False 时 Django 也不会自动提供 static 文件，所以由本视图直接分发。
资源文件内容与设计交付的原件保持一致；更新文件时要把模板里的 ?v= 版本号加 1。
"""

from pathlib import Path

from django.http import FileResponse, Http404

_UI_FILES = {
    "liquid-glass.css": "text/css",
    "studio-controls.css": "text/css",
    "studio-controls.js": "application/javascript",
    "liquid-glass.js": "application/javascript",
    "stable-actions.js": "application/javascript",
}
_UI_DIR = Path(__file__).resolve().parent / "ui_assets"


def ui_asset(request, name):
    """只允许白名单里的文件名，其余（含大小写变体、路径穿越）一律 404。"""
    if name not in _UI_FILES:
        raise Http404
    return FileResponse(
        (_UI_DIR / name).open("rb"),
        content_type=f"{_UI_FILES[name]}; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )

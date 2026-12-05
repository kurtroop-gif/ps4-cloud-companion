from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from server.config import PROJECT_ROOT

router = APIRouter()
PACKAGE_NAME = "PS4_Cloud_Companion_Installer.pkg"
PACKAGE = PROJECT_ROOT / "deploy" / "artifacts" / PACKAGE_NAME
PAGE = (Path(__file__).parent / "templates" / "install.html").read_text(encoding="utf-8")


@router.get("/install", response_class=HTMLResponse)
async def install_page():
    download = (
        '<a class="button" href="/install/installer.pkg">Скачать установщик PS4</a>'
        if PACKAGE.is_file()
        else '<p role="status">Пакет пока не опубликован на этом сервере.</p>'
    )
    return HTMLResponse(PAGE.replace("{{ download }}", download), headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })


@router.get("/install/installer.pkg")
async def installer_package():
    if not PACKAGE.is_file():
        raise HTTPException(404, "Пакет установщика пока недоступен.")
    return FileResponse(PACKAGE, filename=PACKAGE_NAME, media_type="application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})

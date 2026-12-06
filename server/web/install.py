from html import escape
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from server.services.client_releases import installer_url

router = APIRouter()
PAGE = (Path(__file__).parent / "templates" / "install.html").read_text(encoding="utf-8")


@router.get("/install", response_class=HTMLResponse)
async def install_page(request: Request):
    url = installer_url(request.app.state)
    download = (
        f'<a class="button" href="{escape(url)}">Скачать установщик PS4</a>'
        if url else '<p role="status">Пакет пока не опубликован на этом сервере.</p>'
    )
    return HTMLResponse(PAGE.replace("{{ download }}", download), headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })


@router.get("/install/installer.pkg", include_in_schema=False)
async def installer_package(request: Request):
    url = installer_url(request.app.state)
    if not url:
        raise HTTPException(404, "Пакет установщика пока недоступен.")
    return RedirectResponse(url, headers={"Cache-Control": "no-store"})

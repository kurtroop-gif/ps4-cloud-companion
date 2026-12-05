from typing import Annotated, Literal

import anyio
from fastapi import APIRouter, HTTPException, Query, Request, Response
from starlette.requests import ClientDisconnect

from server.config import CHUNK_SIZE
from server.services.aob_workspaces import LIMITS, MAX_CHUNK
from server.services.cheat_port import port_goldhen
from server.services.file_limits import limit_http_files
from server.web.auth import WebUser

router = APIRouter(prefix="/dashboard/api/aob")


@router.post("/uploads", status_code=201)
async def start(request: Request, user_id: WebUser):
    limit_http_files(request, user_id)
    return {"upload": request.app.state.aob_workspaces.create(user_id)}


@router.delete("/uploads/{identifier}", status_code=204)
async def cancel(request: Request, user_id: WebUser, identifier: str):
    workspaces = request.app.state.aob_workspaces
    workspaces.find(user_id, identifier)
    workspaces.discard(identifier)
    return Response(status_code=204)


@router.post("/uploads/{identifier}/parts/{name}")
async def upload_part(request: Request, user_id: WebUser, identifier: str,
                      name: Literal["json", "target", "source"], offset: Annotated[int, Query(ge=0)]):
    workspaces = request.app.state.aob_workspaces
    workspace = workspaces.find(user_id, identifier)
    async with workspace.lock:
        path = workspace.path(name)
        current = path.stat().st_size if path.exists() else 0
        if current != offset:
            raise HTTPException(409, "Смещение части не совпадает.")
        received = 0
        try:
            with anyio.fail_after(30):
                async with await anyio.open_file(path, "ab") as output:
                    async for data in request.stream():
                        received += len(data)
                        if received > MAX_CHUNK or current + received > LIMITS[name]:
                            raise HTTPException(413, "Файл превышает лимит портера.")
                        for start in range(0, len(data), CHUNK_SIZE):
                            await output.write(data[start:start + CHUNK_SIZE])
        except (ClientDisconnect, TimeoutError) as exc:
            workspaces.discard(identifier)
            raise HTTPException(400, "Загрузка прервана.") from exc
        except BaseException:
            workspaces.discard(identifier)
            raise
        return {"next": current + received}


@router.post("/uploads/{identifier}/port")
async def run(request: Request, user_id: WebUser, identifier: str, title: str, version: str,
              target_base: Annotated[int, Query(ge=0, lt=2**53)] = 0,
              source_base: Annotated[int, Query(ge=0, lt=2**53)] = 0):
    workspaces = request.app.state.aob_workspaces
    workspace = workspaces.find(user_id, identifier)

    def process():
        from contextlib import ExitStack
        with ExitStack() as stack:
            document, target = (stack.enter_context(workspace.path(name).open("rb")) for name in ("json", "target"))
            path = workspace.path("source")
            source = stack.enter_context(path.open("rb")) if path.is_file() else None
            return port_goldhen(document, target, title, version, source=source,
                                target_base=target_base, source_base=source_base)

    async with workspace.lock:
        try:
            async with request.app.state.aob_slot:
                return await anyio.to_thread.run_sync(process)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except OSError:
            raise HTTPException(400, "Не удалось прочитать загруженные файлы.") from None
        finally:
            workspaces.discard(identifier)


from fastapi.responses import HTMLResponse
from server.web.routes import ASSETS, CSS, WEB_ROOT, csp_hash

PORTER_JS = "\n" + (ASSETS / "aob.js").read_text(encoding="utf-8")
PORTER_HTML = (WEB_ROOT / "templates" / "aob.html").read_text(encoding="utf-8").replace(
    "{{ dashboard_css }}", CSS
).replace("{{ porter_js }}", PORTER_JS)


@router.get("/page", response_class=HTMLResponse)
async def porter_page(user_id: WebUser):
    return HTMLResponse(PORTER_HTML, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": (
            "default-src 'none'; base-uri 'none'; form-action 'none'; connect-src 'self'; "
            f"frame-ancestors 'none'; style-src {csp_hash(CSS)}; script-src {csp_hash(PORTER_JS)}"
        ),
    })

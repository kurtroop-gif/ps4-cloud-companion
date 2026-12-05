import anyio
from fastapi import HTTPException
from starlette.requests import ClientDisconnect


async def read_key_input(request, buffer):
    try:
        with anyio.fail_after(10):
            async for chunk in request.stream():
                if len(chunk) > 64 - len(buffer):
                    raise HTTPException(400, "Ключ должен содержать 64 шестнадцатеричных символа.")
                buffer.extend(chunk)
    except (ClientDisconnect, TimeoutError):
        raise HTTPException(400, "Передача ключа прервана.") from None

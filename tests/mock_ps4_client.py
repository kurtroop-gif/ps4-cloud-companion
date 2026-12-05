"""Pair a simulated PS4 in Telegram, then upload and verify a sample ZIP."""

import argparse
import io
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile


def request(url, *, method="GET", body=None, token=None, content_type=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as response:
        return response.read()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--console-name", default="Mock PS4")
    args = parser.parse_args()
    base = args.url.rstrip("/")

    pairing = json.loads(request(
        f"{base}/auth/init", method="POST",
        body=json.dumps({"console_name": args.console_name}).encode(),
        content_type="application/json",
    ))
    print(f"Отправьте боту в личном чате: /link {pairing['code']}", flush=True)

    poll_query = urllib.parse.urlencode({"device_id": pairing["device_id"]})
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        result = json.loads(request(f"{base}/auth/poll?{poll_query}"))
        if result["status"] == "linked":
            token = result["api_token"]
            break
        time.sleep(2)
    else:
        raise RuntimeError("Время ожидания привязки истекло.")

    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("savedata/mock-save.dat", b"PS4 Cloud Companion sample save\n")
    payload = data.getvalue()
    query = urllib.parse.urlencode({"title_id": "CUSA00001", "game_name": "Mock PS4 Game"})
    saved = json.loads(request(
        f"{base}/saves/upload?{query}", method="POST", body=payload,
        token=token, content_type="application/octet-stream",
    ))
    saves = json.loads(request(f"{base}/saves/list", token=token))
    downloaded = request(f"{base}/saves/download/{saved['id']}", token=token)
    if saved not in saves or downloaded != payload:
        raise RuntimeError("Сохранение не прошло проверку после загрузки.")
    print(json.dumps(saved, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode(errors='replace')}", file=sys.stderr)
        sys.exit(1)
    except (OSError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)

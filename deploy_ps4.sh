#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
exec python3 - "$@" <<'PY'
import argparse
from ftplib import FTP, all_errors, error_perm
from io import BytesIO
from ipaddress import IPv4Address
from pathlib import Path
import os
import re
from uuid import uuid4

PORT = 2121
PLUGIN = "/data/GoldHEN/plugins/cloud_companion.prx"
CONFIG = "/data/cloud_companion/config.ini"
LOCAL_CONFIG = Path("client/config.ini.ready")
PLUGINS_INI = "/data/GoldHEN/plugins.ini"


def download(ftp, path):
    result = BytesIO()
    ftp.retrbinary(f"RETR {path}", result.write)
    return result.getvalue()


def read_plugins_ini(ftp):
    ftp.cwd("/data/GoldHEN")
    if "plugins.ini" in ftp.nlst():
        return download(ftp, PLUGINS_INI)
    return None


def upload(ftp, path, data):
    temporary = f"{path}.upload-{uuid4().hex}"
    try:
        ftp.storbinary(f"STOR {temporary}", BytesIO(data))
        if download(ftp, temporary) != data:
            raise ValueError(f"Содержимое временного файла отличается: {path}")
        ftp.rename(temporary, path)
    except (ValueError, *all_errors):
        try:
            ftp.delete(temporary)
        except all_errors:
            pass
        raise
    # GoldHEN serves a decrypted ELF when retrieving a named .prx.
    # Check the raw PRX under its temporary name before publishing it.
    if path == PLUGIN:
        print(f"Загружен {path}, байты проверены перед переименованием", flush=True)
        return
    if download(ftp, path) != data:
        raise ValueError(f"Содержимое после загрузки отличается: {path}")
    print(f"Загружен и проверен {path}", flush=True)


def ensure_directory(ftp, path):
    try:
        ftp.cwd(path)
    except error_perm as error:
        if not str(error).startswith("550"):
            raise
        ftp.mkd(path)
        ftp.cwd(path)


def add_plugin(source, title):
    entry = PLUGIN.encode()
    newline = b"\r\n" if b"\r\n" in source else b"\n"
    header = b"[" + title + b"]"
    section = re.search(rb"(?mi)^" + re.escape(header) + rb"[ \t]*(?:;[^\r\n]*)?(?:\r?\n|$)", source)
    if section:
        following = source[section.end():]
        next_section = re.search(rb"(?m)^\s*\[[^\r\n]+\]", following)
        entries = following[:next_section.start()] if next_section else following
        for line in entries.splitlines():
            key, _, setting = line.split(b";", 1)[0].partition(b"=")
            if key.strip() == entry:
                if setting.strip().lower() not in (b"", b"true", b"on", b"1"):
                    raise ValueError(f"Запись Cloud Companion в {header.decode()} уже есть и отключена.")
                return source
        prefix = source[:section.end()]
        separator = b"" if prefix.endswith(b"\n") else newline
        return prefix + separator + entry + newline + following
    separator = newline if source and not source.endswith(b"\n") else b""
    return source + separator + header + newline + entry + newline


def remove_shell_entry(source):
    result = []
    shell = False
    for line in source.splitlines(keepends=True):
        value = line.split(b";", 1)[0].strip()
        if value.startswith(b"[") and value.endswith(b"]"):
            shell = value.lower() == b"[npxs20001]"
        if not (shell and value.partition(b"=")[0].strip() == PLUGIN.encode()):
            result.append(line)
    updated = b"".join(result)
    return re.sub(rb"(?mi)^\[NPXS20001\][ \t]*(?:\r?\n|$)(?=(?:[ \t]*\r?\n)*(?:\[|\Z))", b"", updated)


def main():
    parser = argparse.ArgumentParser(description="Установка Cloud Companion через FTP GoldHEN")
    parser.add_argument("ip", nargs="?", help="IPv4 консоли, также можно задать PS4_HOST")
    parser.add_argument("--reset-config", action="store_true",
                        help="сохранить резервную копию конфига и загрузить настройки первой привязки")
    args = parser.parse_args()
    host = args.ip or os.getenv("PS4_HOST", "").strip()
    if not host:
        parser.error("укажите IPv4 консоли аргументом или задайте PS4_HOST")
    address = IPv4Address(host)
    if args.reset_config and not LOCAL_CONFIG.is_file():
        parser.error(f"для --reset-config подготовьте {LOCAL_CONFIG} из client/config.ini.example")
    plugin = Path("client/cloud_companion.prx").read_bytes()
    with FTP() as ftp:
        banner = ftp.connect(str(address), PORT, timeout=10)
        ftp.login()
        original = read_plugins_ini(ftp)
        updated = add_plugin(remove_shell_entry(original or b""), b"default")
        print(f"FTP {address}:{PORT} — {banner}", flush=True)
        ensure_directory(ftp, "/data/GoldHEN/plugins")
        ensure_directory(ftp, "/data/cloud_companion")
        upload(ftp, PLUGIN, plugin)
        names = ftp.nlst()
        if "sync_state.txt" in names:
            print("Сохранён существующий /data/cloud_companion/sync_state.txt")
        exists = "config.ini" in names
        if exists and not args.reset_config:
            print(f"Сохранён существующий {CONFIG}")
        elif not LOCAL_CONFIG.is_file():
            print("Плагин создаст шаблон config.ini при первом запуске.")
        else:
            config = LOCAL_CONFIG.read_bytes()
            backup = None
            if exists:
                backup = f"{CONFIG}.backup-{uuid4().hex}"
                ftp.rename(CONFIG, backup)
                print(f"Сохранена резервная копия {backup}")
            try:
                upload(ftp, CONFIG, config)
            except (ValueError, *all_errors):
                if backup:
                    ftp.rename(backup, CONFIG)
                raise
        if read_plugins_ini(ftp) != original:
            raise ValueError("plugins.ini изменился во время установки. Запустите скрипт повторно.")
        if updated != original:
            upload(ftp, PLUGINS_INI, updated)
        else:
            print(f"Проверен {PLUGINS_INI}, записи в [default] уже есть")
    print("Установка проверена. Запустите игру на PS4.")


try:
    main()
except (ValueError, *all_errors) as error:
    raise SystemExit(f"Деплой остановлен: {error}") from None
PY

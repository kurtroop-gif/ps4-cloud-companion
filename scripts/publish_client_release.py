"""Build and publish a versioned PS4 release when explicitly invoked."""

import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = "kurtroop-gif/ps4-cloud-companion"
VPS = "xe-oracle"
PRX = "cloud_companion.prx"
PKG = "PS4_Cloud_Companion_Installer.pkg"
MANIFEST = "manifest.json"
ASSETS = (PRX, PKG)
VERSION_TAG = re.compile(r"v\d+\.\d+\.\d+\Z", re.ASCII)


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def output(*args):
    return run(*args, stdout=subprocess.PIPE, text=True).stdout.strip()


def gh(*args, **kwargs):
    return run("gh", "release", *args, "--repo", REPO, **kwargs)


def releases():
    rows = output("gh", "api", "--paginate", f"repos/{REPO}/releases", "--jq",
                  ".[] | {tag_name,draft,target_commitish,published_at,assets: [.assets[] | {name,size,digest}]}")
    return [json.loads(row) for row in rows.splitlines()]


def version_number(tag):
    return tuple(map(int, tag[1:].split(".")))


def check_source(tag, existing):
    if output("git", "status", "--porcelain", "--untracked-files=normal"):
        raise SystemExit("Commit all release inputs before building.")
    head = output("git", "rev-parse", "HEAD")
    branch = output("git", "ls-remote", "origin", "refs/heads/main").split()
    if not branch or branch[0] != head:
        raise SystemExit("Push the release commit to origin/main before publishing.")
    current = next((item for item in existing if item["tag_name"] == tag), None)
    previous = [item["tag_name"] for item in existing
                if VERSION_TAG.fullmatch(item["tag_name"]) and not item["draft"] and item is not current]
    if previous:
        latest = max(previous, key=version_number)
        if version_number(tag) <= version_number(latest):
            raise SystemExit(f"Raise CLIENT_VERSION above {latest}.")
        run("git", "fetch", "origin", f"refs/tags/{latest}")
        if not output("git", "diff", "--name-only", "FETCH_HEAD", head, "--",
                      "client/", ":(exclude)client/core/version.h"):
            raise SystemExit("Client releases require changes under client/.")
    if current:
        target = current["target_commitish"]
        if not current["draft"]:
            run("git", "fetch", "origin", f"refs/tags/{tag}")
            target = output("git", "rev-parse", "FETCH_HEAD^{commit}")
        if target != head:
            raise SystemExit(f"{tag} is reserved for another commit. Raise CLIENT_VERSION.")
    return head, current


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def bundle(staging, version, current):
    # A published release is immutable. Use its bytes verbatim when retrying a partial publication.
    if current and not current["draft"]:
        gh("download", current["tag_name"], "--dir", str(staging), "--pattern", PRX, "--pattern", PKG)
    else:
        for name, source in ((PRX, Path("client")), (PKG, Path("client/build/installer"))):
            with (source / name).open("rb") as src, (staging / name).open("wb") as dest:
                while chunk := src.read(65536):
                    dest.write(chunk)
    prx = staging / PRX
    with prx.open("rb") as stream:
        header = stream.read(32)
        if header.startswith(bytes.fromhex("4f153d1d")):
            stream.seek(32 + int.from_bytes(header[24:26], "little") * 32)
            header = stream.read(4)
    size = prx.stat().st_size
    if not (4 <= size <= 4 * 1024**2 and header.startswith(b"\x7fELF") and (staging / PKG).stat().st_size):
        raise SystemExit("Invalid PRX or installer build.")
    manifest = {
        "version": version,
        "prx_sha256": checksum(prx),
        "prx_size": size,
        "pkg_sha256": checksum(staging / PKG),
        "released_at": (current or {}).get("published_at") or datetime.now(timezone.utc).isoformat(),
    }
    (staging / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def prepare_github(tag, head, staging, current):
    if current and not current["draft"]:
        return
    if not current:
        gh("create", tag, "--draft", "--target", head, "--title", f"PS4 Cloud Companion {tag}",
           "--notes", "GoldHEN PRX and USB installer. The plugin supports automatic updates over verified HTTPS.")
    gh("upload", tag, *(str(staging / name) for name in ASSETS), "--clobber")
    gh("edit", tag, "--draft=false", "--latest")


def publish_vps(staging):
    with tempfile.TemporaryFile() as archive:
        with tarfile.open(fileobj=archive, mode="w") as tar:
            for name in (*ASSETS, MANIFEST):
                tar.add(staging / name, arcname=name, recursive=False)
        archive.seek(0)
        source = Path("scripts/install_client_release.py").read_text(encoding="utf-8")
        run("ssh", "-o", "BatchMode=yes", VPS,
            "sudo -n python3 -c " + shlex.quote(source), stdin=archive)


def main():
    if len(sys.argv) != 1:
        raise SystemExit("Usage: scripts/publish_client_release.sh (set OO_PS4_TOOLCHAIN and INSTALL_BASE_URL)")
    origin = os.environ.get("INSTALL_BASE_URL", "")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?/?", origin):
        raise SystemExit("Set INSTALL_BASE_URL to the verified public HTTPS origin.")
    version = re.search(r'^#define CLIENT_VERSION "([0-9]+\.[0-9]+\.[0-9]+)"$',
                        Path("client/core/version.h").read_text(encoding="utf-8"), re.MULTILINE)[1]
    tag = "v" + version
    with Path(output("git", "rev-parse", "--git-path", "publish-client.lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        existing = releases()
        head, current = check_source(tag, existing)
        run("make", "-C", "client", "host_test", f"PYTHON={sys.executable}")
        run("make", "-C", "client", "ps4")
        run("make", "-C", "client", "pkg", f"PYTHON={sys.executable}")
        with tempfile.TemporaryDirectory(prefix="companion-release-") as tmp:
            staging = Path(tmp)
            bundle(staging, version, current)
            prepare_github(tag, head, staging, current)
            published = next((item for item in releases() if item["tag_name"] == tag and not item["draft"]), None)
            expected = {name: (staging / name).stat().st_size for name in ASSETS}
            if published is None or {asset["name"]: asset["size"] for asset in published["assets"]} != expected:
                raise SystemExit(f"Unexpected assets on {tag}.")
            for asset in published["assets"]:
                if asset["digest"] and asset["digest"] != "sha256:" + checksum(staging / asset["name"]):
                    raise SystemExit(f"GitHub asset digest mismatch on {tag}.")
            publish_vps(staging)
        for release in existing:
            obsolete = release["tag_name"]
            if obsolete != tag:
                gh("delete", obsolete, "--yes", "--cleanup-tag")


if __name__ == "__main__":
    main()

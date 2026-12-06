#!/bin/sh
set -eu
export DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1

sdk=$1
tool=$sdk/bin/linux/PkgTool.Core
id=BREW64010
content=IV0000-${id}_00-CLOUDCOMPANION01
version=$(sed -n 's/^#define CLIENT_VERSION "\([0-9.]*\)"$/\1/p' core/version.h)
major=${version%%.*}
minor_patch=${version#*.}
minor=${minor_patch%%.*}
app_version=$(printf '%02d.%02d' "$major" "$minor")
cd build/installer
mkdir -p sce_sys/about
assets=$sdk/samples/hello_world/sce_sys
cp "$assets/about/right.sprx" sce_sys/about/
cp "$assets/icon0.png" sce_sys/
sfo=sce_sys/param.sfo
rm -f "$sfo" "$content.pkg"
"$tool" sfo_new "$sfo"
integer() { "$tool" sfo_setentry "$sfo" "$1" --type Integer --maxsize 4 --value "$2"; }
string() { "$tool" sfo_setentry "$sfo" "$1" --type Utf8 --maxsize "$2" --value "$3"; }
integer APP_TYPE 1
integer ATTRIBUTE 0
integer DOWNLOAD_DATA_SIZE 0
integer SYSTEM_VER 0
string APP_VER 8 "$app_version"
string CATEGORY 4 gd
string CONTENT_ID 48 "$content"
string TITLE 128 'Cloud Companion Installer'
string TITLE_ID 12 "$id"
string VERSION 8 "$app_version"
"$sdk/bin/linux/create-gp4" -out package.gp4 --content-id="$content" \
    --files "eboot.bin sce_sys/about/right.sprx $sfo sce_sys/icon0.png"
"$tool" pkg_build package.gp4 .
mv "$content.pkg" PS4_Cloud_Companion_Installer.pkg

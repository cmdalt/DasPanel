#!/bin/bash
# Atölye .deb paketini derler ve paketler/ klasörüne koyar.
# Derleme geçici bir kopyada yapılır; başarısız olursa projede hiçbir şey değişmez.
set -euo pipefail

usage() {
    cat <<'USAGE'
Kullanım: tools/build_deb.sh [seçenekler]

  -v, --version SÜRÜM   sürümü yükselt (changelog, __init__.py, metainfo.xml)
  -m, --message METİN   changelog maddesi; -v ile zorunlu, birden çok kez verilebilir
  -i, --install         derledikten sonra kur (sudo ister)
  -h, --help            bu yardım

Örnek:
  tools/build_deb.sh
  tools/build_deb.sh -v 0.16.15 -m "Fix the dock spacing" -i
USAGE
}

die() { echo "hata: $*" >&2; exit 1; }

version=
messages=()
install=0
while [ $# -gt 0 ]; do
    case "$1" in
        -v|--version) [ $# -ge 2 ] || die "$1 bir değer ister"; version=$2; shift 2 ;;
        -m|--message) [ $# -ge 2 ] || die "$1 bir değer ister"; messages+=("$2"); shift 2 ;;
        -i|--install) install=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; die "bilinmeyen seçenek: $1" ;;
    esac
done

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"

if ! command -v dpkg-buildpackage >/dev/null || ! command -v dh >/dev/null; then
    die "derleme araçları eksik. Proje klasöründe bir kez şunu çalıştır:
  sudo apt build-dep ./"
fi

current=$(sed -n '1s/^[^(]*(\([^)]*\)).*/\1/p' debian/changelog)
[ -n "$current" ] || die "debian/changelog içinden sürüm okunamadı"

if [ -n "$version" ]; then
    [[ $version =~ ^[0-9]+(\.[0-9]+)+$ ]] || die "geçersiz sürüm: $version (örnek: 0.16.15)"
    dpkg --compare-versions "$version" gt "$current" || die "$version, şu anki $current sürümünden büyük olmalı"
    [ ${#messages[@]} -gt 0 ] || die "-v ile birlikte -m \"değişiklik\" ver"
elif [ ${#messages[@]} -gt 0 ]; then
    die "-m yalnızca -v ile kullanılır"
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/src"
tar --exclude=./.git --exclude=./build --exclude=./paketler --exclude=__pycache__ -cf - . | tar -xf - -C "$work/src"

versioned=(debian/changelog atolye/__init__.py data/org.atolye.Atolye.metainfo.xml)
if [ -n "$version" ]; then
    (cd "$work/src" && /usr/bin/python3 - "$version" "$(date -R)" "${messages[@]}" <<'PY'
import re, sys, textwrap
from datetime import date
from pathlib import Path

version, stamp, *messages = sys.argv[1:]

def sub(path, pattern, new):
    text, count = re.subn(pattern, lambda _: new, Path(path).read_text(), count=1, flags=re.M)
    if count != 1:
        sys.exit(f"hata: {path} içinde sürüm bulunamadı")
    Path(path).write_text(text)

log = Path("debian/changelog")
old = log.read_text()
maintainer = re.search(r"^ -- (.+?>)  ", old, re.M).group(1)
items = "\n".join(textwrap.fill(" ".join(m.split()), 78, initial_indent="  * ",
                  subsequent_indent="    ", break_long_words=False, break_on_hyphens=False)
                  for m in messages)
log.write_text(f"atolye ({version}) unstable; urgency=medium\n\n{items}\n\n -- {maintainer}  {stamp}\n\n{old}")
sub("atolye/__init__.py", r'^VERSION = ".*"$', f'VERSION = "{version}"')
sub("data/org.atolye.Atolye.metainfo.xml", r"<releases>",
    f'<releases><release version="{version}" date="{date.today()}"/>')
PY
    )
else
    version=$current
fi

echo "Atölye $version derleniyor..."
(cd "$work/src" && dpkg-buildpackage -us -uc -b)

deb=atolye_${version}_all.deb
[ -f "$work/$deb" ] || die "beklenen paket oluşmadı: $deb"
mkdir -p paketler
cp "$work/$deb" paketler/
if [ "$version" != "$current" ]; then
    for f in "${versioned[@]}"; do cat "$work/src/$f" > "$f"; done
fi
echo "Hazır: paketler/$deb"

if [ "$install" = 1 ]; then
    sudo apt install --reinstall "./paketler/$deb"
    echo "Değişikliklerin görünmesi için oturumu kapatıp yeniden aç."
fi

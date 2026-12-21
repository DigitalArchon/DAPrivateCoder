#!/bin/bash
# Runs inside the build container (see Containerfile); started by packaging/build-appimage.sh.
#   build.sh build   /src.tar (the commit's files) -> /out/DAPrivateCoder-<version>-x86_64.AppImage
#   build.sh lock    lock what pyproject.toml and the *.in files add, into /out (UPGRADE=1: re-resolve
#                    everything); review, then commit them
# Inputs are pinned (pins.sh, *.lock with hashes) and every timestamp is SOURCE_DATE_EPOCH, so the
# same commit gives the same AppImage, byte for byte. DA Vibe Manager's build, without what only it
# carries (tor, the Claude Code CLI): Claude Code here is the user's own.
set -euo pipefail
umask 022
export LC_ALL=C.UTF-8 TZ=UTC PYTHONHASHSEED=0 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore \
    PIP_CACHE_DIR=/cache/pip
: "${SOURCE_DATE_EPOCH:?}"

mode="${1:-build}"
W=/work
rm -rf "$W" && mkdir -p "$W/src" "$W/wheels" "$W/sdists" "$W/AppDir/usr"
tar -xf /src.tar -C "$W/src"
P="$W/src/packaging/appimage"
# shellcheck source=pins.sh
. "$P/pins.sh"

fetch() {  # url sha256 dest: download once into the cache, always verify
    local url=$1 sum=$2 dest=$3
    if [ ! -f "$dest" ] || ! echo "$sum  $dest" | sha256sum -c --quiet - 2>/dev/null; then
        # https only, redirects included: a hash proves what arrived, not who saw it asked for
        curl --proto '=https' --tlsv1.2 -fsSL --retry 3 -o "$dest.part" "$url"
        echo "$sum  $dest.part" | sha256sum -c --quiet -
        mv "$dest.part" "$dest"
    fi
}
mkdir -p /cache
fetch "$PBS_URL" "$PBS_SHA256" /cache/python.tar.gz
fetch "$RUNTIME_URL" "$RUNTIME_SHA256" /cache/runtime-x86_64

# a Python for building (with the build tools) and a clean copy that becomes the AppImage's
mkdir -p "$W/buildpy"
tar -xzf /cache/python.tar.gz -C "$W/buildpy" --strip-components=1 --no-same-owner
tar -xzf /cache/python.tar.gz -C "$W/AppDir/usr" --no-same-owner        # -> usr/python
"$W/buildpy/bin/python3" -m venv "$W/venv"
V="$W/venv/bin"
export PATH="$V:$PATH"      # meson and ninja for the source builds

if [ "$mode" = lock ]; then
    # The resolver's own TLS trust while it reads PyPI: the container's CA store (the snapshot's
    # ca-certificates), never pip's vendored certifi. The build itself needs none of this: every
    # package it installs is checked against the lock's hashes.
    export PIP_CERT=/etc/ssl/certs/ca-certificates.crt
    # pip-tools and everything it runs on, checked against their hashes as the build's own tools are:
    # what writes the locks is pinned like what the locks pin (lock-requirements.in)
    "$V/pip" install -q --require-hashes --no-deps -r "$P/lock-requirements.lock"
    cd "$P"
    # pip-compile keeps the pins of a lock it is writing over: so a floor or a package added is
    # locked without moving everything else to whatever is newest today (as DA Vibe Manager's).
    # UPGRADE=1 re-resolves the lot, the lock tools' own lock with them.
    for name in requirements build-requirements sdists lock-requirements test-requirements; do
        if [ "${UPGRADE:-0}" != 1 ] && [ -f "$name.lock" ]; then
            cp "$name.lock" "/out/$name.lock"
        fi
    done
    "$V/pip-compile" -q --generate-hashes --allow-unsafe --no-strip-extras --output-file /out/requirements.lock \
        "$W/src/pyproject.toml"
    for name in build-requirements sdists lock-requirements test-requirements; do
        "$V/pip-compile" -q --generate-hashes --allow-unsafe --output-file "/out/$name.lock" "$name.in"
    done
    sed -i "s#$W/src/#./#g; s#/out/#packaging/appimage/#g" /out/*.lock
    exit 0
fi

: "${VERSION:?}"
"$V/pip" install -q --require-hashes --no-deps -r "$P/build-requirements.lock"

# PyGObject and pycairo have no Linux wheels: build them from their pinned sources against the
# GLib 2.80 / girepository-2.0 headers. They load the host's GLib, GTK and WebKitGTK at run time.
# Locked runtime packages that publish no wheel at all, built the same way (pure Python).
SDIST_ONLY="proxy-tools"
fetch_sdists() {  # lock [names...]: fetch pinned source archives from PyPI, checked against the lock
    "$W/buildpy/bin/python3" - "$W/sdists" "$@" <<'PY'
import hashlib, json, re, sys, urllib.request

class HttpsOnly(urllib.request.HTTPRedirectHandler):
    # what curl --proto '=https' does above: a redirect away from https is refused
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            sys.exit(f"{req.full_url} redirects to {newurl}, which is not https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def urlopen(url):
    if not url.startswith("https://"):
        sys.exit(f"{url} is not https")
    return urllib.request.build_opener(HttpsOnly).open(url)

dest, lockfile, names = sys.argv[1], sys.argv[2], set(sys.argv[3:])
lock = open(lockfile).read()
for name, version, hashes in re.findall(r"^([\w.-]+)==([\w.]+)((?:\s*\\\s*--hash=sha256:\w+)+)", lock, re.M):
    if names and name not in names:
        continue
    meta = json.load(urlopen(f"https://pypi.org/pypi/{name}/{version}/json"))
    sdist = next(u for u in meta["urls"] if u["packagetype"] == "sdist")
    data = urlopen(sdist["url"]).read()
    if hashlib.sha256(data).hexdigest() not in re.findall(r"sha256:(\w+)", hashes):
        sys.exit(f"{sdist['filename']}: its hash isn't in {lockfile}")
    # saved under a normalised name, which the build steps below look for
    open(f"{dest}/{name.lower().replace('-', '_')}-{version}.tar.gz", "wb").write(data)
PY
}
fetch_sdists "$P/sdists.lock"
# shellcheck disable=SC2086
fetch_sdists "$P/requirements.lock" $SDIST_ONLY
# Source paths end up in compiled code (__FILE__ in assertion messages), so each source is unpacked
# into a fixed directory (pip would use a random one) and the build path is mapped out entirely.
export CFLAGS="-ffile-prefix-map=$W/=" CXXFLAGS="-ffile-prefix-map=$W/="
unpack() {  # name -> fixed source directory
    mkdir -p "$W/srcs/$1"
    tar -xzf "$W/sdists/$1"-*.tar.gz -C "$W/srcs/$1" --strip-components=1 --no-same-owner
    echo "$W/srcs/$1"
}
build_sdist() {  # name: fixed source and build directories, stripped
    "$V/pip" wheel -q --no-build-isolation --no-deps -w "$W/wheels" \
        -Cbuild-dir="$W/build-$1" -Cinstall-args=--strip "$(unpack "$1")"
}
build_sdist pycairo
"$V/pip" install -q --no-deps "$W/wheels"/pycairo-*.whl     # PyGObject builds its cairo support against it
build_sdist pygobject
for name in $SDIST_ONLY; do
    "$V/pip" wheel -q --no-build-isolation --no-deps -w "$W/wheels" "$(unpack "${name//-/_}")"
done
"$V/pip" wheel -q --no-build-isolation --no-deps -w "$W/wheels" "$W/src"     # DA Private Coder itself
# the rest of the runtime lock: wheels only
"$W/buildpy/bin/python3" - "$P/requirements.lock" "$W/binary.lock" $SDIST_ONLY <<'PY'
import re, sys
text, skip = open(sys.argv[1]).read(), set(sys.argv[3:])
# a block per requirement, extras included (name[extra]==...: else it joins the block before)
blocks = re.split(r"(?m)^(?=[\w.-]+(?:\[[^\]]*\])?==)", text)
open(sys.argv[2], "w").write("".join(b for b in blocks if re.split(r"[\[=]", b, maxsplit=1)[0] not in skip))
PY

# the AppImage's Python: locked wheels only (hash-checked), then the ones built here
PY="$W/AppDir/usr/python/bin/python3"
"$PY" -m pip install -q --no-compile --no-deps --require-hashes --only-binary :all: -r "$W/binary.lock"
"$PY" -m pip install -q --no-compile --no-deps "$W/wheels"/*.whl
# Tinfoil's V3 verifier: tinfoil 0.16.1 alone, by hash, in a folder of its own (it can't share a
# process with the tinfoil 0.15.0 NanoGPT's relay needs), run in a process of its own on the app's
# packages (llm/tinfoil_v3.py); AppRun names it (DAPRIVATECODER_TINFOIL_V3). Its requirements are the
# app's own packages: each must be installed at a version it accepts. (DA Toolkit's ccf2f9a, as
# SealedLore's 34e1e97.)
TINFOIL_V3="$W/AppDir/usr/lib/tinfoil-v3"
"$PY" -m pip install -q --no-compile --no-deps --require-hashes --only-binary :all: --target "$TINFOIL_V3" \
    -r "$P/tinfoil-v3.lock"
"$V/python" - "$TINFOIL_V3" "$W"/AppDir/usr/python/lib/python3.*/site-packages <<'TINFOIL_V3'
import importlib.metadata as md
import sys
from pathlib import Path

from packaging.requirements import Requirement

folder, site = Path(sys.argv[1]), sys.argv[2]
held = sorted(p.name for p in folder.iterdir())
if held != ["tinfoil", "tinfoil-0.16.1.dist-info"]:
    sys.exit(f"the V3 verifier's folder holds {held}, not tinfoil 0.16.1 alone")
have = {d.metadata["Name"].lower().replace("_", "-"): d.version for d in md.distributions(path=[site])}
(dist,) = md.distributions(path=[str(folder)])
for text in dist.requires or []:
    wanted = Requirement(text)
    if wanted.marker and not wanted.marker.evaluate({"extra": ""}):
        continue
    name = wanted.name.lower().replace("_", "-")
    if name not in have or not wanted.specifier.contains(have[name], prereleases=True):
        sys.exit(f"tinfoil 0.16.1 needs {wanted}; the app ships {name} {have.get(name)}")
print("tinfoil 0.16.1 alone, its requirements the app's")
TINFOIL_V3
# It runs as the app runs it, from the image's own folder and Python, and verifies the recorded
# document as of when it was received; its post-quantum key loads with the bundled cryptography;
# and the relay's SDK is still tinfoil 0.15.0. (-B, and the runner's process writes no bytecode
# either: __pycache__ is cleared below, before the image's own is compiled.)
"$PY" -I -B - "$TINFOIL_V3" "$W/src/tests/data/tinfoil" <<'V3CHECK'
import datetime as dt
import importlib.metadata as md
import json
import sys
from pathlib import Path

from daprivatecoder.llm import tinfoil_v3

folder, data = Path(sys.argv[1]), Path(sys.argv[2])
record = json.loads((data / "v3_capture.json").read_text(encoding="utf-8"))
facts = tinfoil_v3.verify((data / "v3_document.json").read_bytes(), bytes.fromhex(record["nonce"]), folder,
                          at=dt.datetime.fromisoformat(record["received_at"]))
key, suite = tinfoil_v3.sealing_key(facts)
if suite != tinfoil_v3.MLKEM768_X25519:
    sys.exit(f"the recorded document's key seals with {suite}, not post-quantum")
if md.version("tinfoil") != "0.15.0":
    sys.exit(f"the app's own tinfoil is {md.version('tinfoil')}, not the relay's 0.15.0")
print(f"V3 verifier: {facts.code_tag} on {facts.hardware}, sealed {suite}")
V3CHECK
# The console scripts pip wrote for them (daprivatecoder, claude-private, keyring, ...) start
# #!/work/AppDir/usr/python/bin/python3, which is nowhere but in this container: on a user's machine
# they would run nothing, and they carry the build path. The app runs none of them (AppRun runs the
# Python itself); python-build-standalone's own scripts start #!/bin/sh and stay.
for script in "$W"/AppDir/usr/python/bin/*; do
    if [ -f "$script" ] && [ ! -L "$script" ] && head -n1 "$script" | grep -q "^#!$W/"; then
        rm "$script"
    fi
done
"$PY" -m pip uninstall -q -y pip                  # nothing is installed at run time
# No package that exists to send telemetry is shipped (no_telemetry.DENIED_DISTRIBUTIONS: the locks are held to
# the same list by tests/test_no_telemetry.py), in the image's Python or Tinfoil's V3 verifier's folder: the build
# stops, naming them. (DA Vibe Manager's build.sh, f2e9647.)
"$PY" -I - "$W/src/src/daprivatecoder/no_telemetry.py" "$TINFOIL_V3" <<'PY'
import importlib.metadata, importlib.util, sys
spec = importlib.util.spec_from_file_location("no_telemetry", sys.argv[1])
no_telemetry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(no_telemetry)
found = no_telemetry.denied(d.metadata["Name"] for d in importlib.metadata.distributions(path=[*sys.path, *sys.argv[2:]]))
if found:
    sys.exit("The AppImage would carry packages that send telemetry: " + ", ".join(found))
PY
# girepository-2.0 for hosts that don't have it (Debian/Ubuntu split it out of GLib); loaded only
# when missing (app._bundled_girepository), so Fedora and Arch use their own
install -D -m 644 "$(readlink -f /usr/lib/x86_64-linux-gnu/libgirepository-2.0.so.0)" \
    "$W/AppDir/usr/lib/girepository-fallback/libgirepository-2.0.so.0"
# the base typelibs GTK's refer to (xlib, cairo, freetype, ...): Arch ships them separately
# (gobject-introspection-runtime), and WebKitGTK doesn't pull them in. One directory each, so only
# the ones a host lacks are added to its search path.
for t in $(dpkg -L gir1.2-freedesktop | grep '\.typelib$'); do
    install -D -m 644 "$t" "$W/AppDir/usr/lib/girepository-fallback/typelibs/$(basename "$t" .typelib)/$(basename "$t")"
done
find "$W/AppDir" -name direct_url.json -delete    # build paths
find "$W/AppDir" -name __pycache__ -type d -prune -exec rm -rf {} +
# Each package's RECORD still listed what was taken out above (direct_url.json, the console
# scripts). direct_url.json's line was more than untidy: it carries the hash of a file that holds
# the hash of the wheel archive pip installed from, and for the packages built here (PyGObject,
# pycairo, proxy-tools, DA Private Coder) that archive is made in this container, so the image
# depended on the bytes of a zip that is in none of its files. records.py drops the lines of files
# that are gone and gives a changed file the hash and size it has, leaving every other line as it
# was: RECORD says what is in the image. (DA Toolkit's 266a002, as DA Vibe Manager's b14c1b1.)
"$W/buildpy/bin/python3" "$P/records.py" "$W"/AppDir/usr/python/lib/python3.*/site-packages "$TINFOIL_V3"
# Bytecode that stores the source's hash where its date would go, unchecked: Python loads it without
# looking at the source again, which on a read-only mount nobody can change, and it comes out the same
# from every build. -s/-p name each source as it is inside the image (/usr/python/lib/...), not as it
# is here (/work/AppDir/...); Python puts the true path in when it loads a module. -B, or the
# interpreter running compileall writes the modules it imports itself first, dated, and compileall
# takes those for done. (DA Assistant's build, 8cfe093.)
"$PY" -B -m compileall -q -j1 --invalidation-mode unchecked-hash -s "$W/AppDir" -p / \
    "$W/AppDir/usr/python/lib" "$TINFOIL_V3" >/dev/null

# AppDir layout (AppImage spec): entry point, desktop entry, icon, AppStream metadata
install -m 755 "$P/AppRun" "$W/AppDir/AppRun"
install -m 644 "$P/daprivatecoder.desktop" "$P/daprivatecoder.png" "$W/AppDir/"
ln -s daprivatecoder.png "$W/AppDir/.DirIcon"
install -D -m 644 "$P/au.com.digitalarchon.daprivatecoder.appdata.xml" \
    "$W/AppDir/usr/share/metainfo/au.com.digitalarchon.daprivatecoder.appdata.xml"
# the version where AppImage managers look: the desktop entry (X-AppImage-Version) and AppStream
sed -i "s/@VERSION@/$VERSION/; s/@DATE@/$(date -u -d "@$SOURCE_DATE_EPOCH" +%F)/" \
    "$W/AppDir/daprivatecoder.desktop" "$W/AppDir/usr/share/metainfo/au.com.digitalarchon.daprivatecoder.appdata.xml"
grep -qx "X-AppImage-Version=$VERSION" "$W/AppDir/daprivatecoder.desktop"
grep -q "<release version=\"$VERSION\"" "$W/AppDir/usr/share/metainfo/au.com.digitalarchon.daprivatecoder.appdata.xml"
# also where the AppStream launchable (desktop-id daprivatecoder.desktop) is looked up
install -d "$W/AppDir/usr/share/applications"
ln -s ../../../daprivatecoder.desktop "$W/AppDir/usr/share/applications/daprivatecoder.desktop"
desktop-file-validate "$W/AppDir/daprivatecoder.desktop"

# Nothing in the image may name the folder it was built in: a path there leads nowhere on a user's
# machine. (Wheels built elsewhere may name their own build folders; this is ours.)
if named="$(grep -rlaF "$W/AppDir" "$W/AppDir")"; then
    echo "These name the build folder $W/AppDir:" >&2
    echo "$named" >&2
    exit 1
fi

chmod -R u+rwX,go+rX,go-w "$W/AppDir"
find "$W/AppDir" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
# (mksquashfs takes every timestamp from SOURCE_DATE_EPOCH by itself)
mksquashfs "$W/AppDir" "$W/app.squashfs" -quiet -noappend -root-owned -no-xattrs \
    -comp zstd -Xcompression-level 19 -b 1M

NAME="DAPrivateCoder-$VERSION-x86_64.AppImage"
cat /cache/runtime-x86_64 "$W/app.squashfs" > "/out/$NAME"
chmod 755 "/out/$NAME"
(cd /out && sha256sum "$NAME" > "$NAME.sha256" && cat "$NAME.sha256")

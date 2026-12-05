#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
hd=false
if [ "${1:-}" = "--hd" ]; then
    hd=true
    shift
fi
mkdir -p build
python3 server/local_server.py >build/local-server.log 2>&1 &
server_pid=$!
hd_classes=
trap 'kill "$server_pid" 2>/dev/null || true; if [ -n "$hd_classes" ]; then rm -r "$hd_classes"; fi' EXIT
trap 'exit 130' INT TERM
i=0
until grep -q '^Listening on ' build/local-server.log; do
    if ! kill -0 "$server_pid" 2>/dev/null || [ "$i" -ge 60 ]; then cat build/local-server.log >&2; exit 1; fi
    i=$((i+1))
    sleep 0.1
done
export RMS_HOME="${RMS_HOME:-$PWD/build/rms-local}"
if [ "$hd" = true ]; then
    jdk=${JAVA_HOME:-"$PWD/工具/jdk17"}
    hd_classes=$(mktemp -d "$PWD/build/emulator-hd.XXXXXX")
    # Reuse the runner's local-network guard, input handling and capture checks.
    sed -e 's/"240","320"/"320","480"/' -e 's/frame.getWidth()!=240 || frame.getHeight()!=320/frame.getWidth()!=320 || frame.getHeight()!=480/' \
        -e 's|kdjl/device.xml|kdjl/device_hd.xml|' \
        tools/emulator/OriginalRunner.java >"$hd_classes/OriginalRunner.java"
    sh patches/wma_stub/build.sh
    "$jdk/bin/javac" --release 17 -encoding UTF-8 -cp 工具/microemulator.jar -d "$hd_classes" "$hd_classes/OriginalRunner.java"
    mkdir -p "$RMS_HOME"
    headless=false
    mode=gui
    if [ "$#" -gt 0 ]; then
        headless=true
        mode=capture
        mkdir -p "$1"
    fi
    "$jdk/bin/java" "-Djava.awt.headless=$headless" "-Duser.home=$RMS_HOME" -Djava.net.useSystemProxies=false \
        -cp "工具/microemulator.jar:build/wma_stub.jar:$hd_classes:tools/emulator" \
        OriginalRunner "$mode" "$PWD/build/kdjl_local.jar" "$@"
elif [ "$#" -gt 0 ]; then
    tools/emulator/run.sh capture "$PWD/build/kdjl_local.jar" "$@"
else
    tools/emulator/run.sh gui "$PWD/build/kdjl_local.jar"
fi

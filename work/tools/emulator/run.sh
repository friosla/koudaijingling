#!/bin/sh
# Arguments: gui JAR | capture JAR SCREEN_DIR [numeric MIDP keycode or wait=milliseconds ...]
set -eu
cd "$(dirname "$0")/../.."
jdk=${JAVA_HOME:-"$PWD/工具/jdk17"}
sh patches/wma_stub/build.sh
mkdir -p build/emulator_classes
"$jdk/bin/javac" --release 17 -encoding UTF-8 -cp 工具/microemulator.jar -d build/emulator_classes tools/emulator/OriginalRunner.java
rms=${RMS_HOME:-"$PWD/build/rms-original"}
mkdir -p "$rms"
case "$1" in
    gui) headless=false ;;
    capture) headless=true; mkdir -p "$3" ;;
    *) echo 'Use gui or capture' >&2; exit 2 ;;
esac
exec "$jdk/bin/java" "-Djava.awt.headless=$headless" "-Duser.home=$rms" -Djava.net.useSystemProxies=false -cp "工具/microemulator.jar:build/wma_stub.jar:build/emulator_classes:tools/emulator" OriginalRunner "$@"

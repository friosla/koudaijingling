#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
jdk=${JAVA_HOME:-"$PWD/工具/jdk17"}
mkdir -p build/wma_classes
"$jdk/bin/javac" --release 8 -encoding UTF-8 -classpath 工具/microemulator.jar -d build/wma_classes patches/wma_stub/src/javax/wireless/messaging/*.java
"$jdk/bin/jar" cf build/wma_stub.jar -C build/wma_classes javax

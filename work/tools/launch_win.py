#!/usr/bin/env python3
"""Cross-platform (Windows-native) one-click launcher for koudai-restore.

Double-click `启动游戏.cmd` at the repository root (defaults to 320x480 --hd),
or pass `--classic` for the original 240x320 keypad window.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / 'work'
BUILD = WORK / 'build'


def fail(msg: str) -> None:
    print(f'\n[启动失败] {msg}\n', file=sys.stderr)
    sys.exit(1)


def find_jdk() -> Path:
    candidates: list[Path] = []
    if os.environ.get('JAVA_HOME'):
        candidates.append(Path(os.environ['JAVA_HOME']))
    candidates.append(WORK / '工具' / 'jdk17')
    javac = shutil.which('javac')
    if javac:
        candidates.append(Path(javac).resolve().parents[1])

    for home in candidates:
        if not all(Path(tool(home, name)).is_file() for name in ('javac', 'java', 'jar')):
            continue
        try:
            result = subprocess.run([tool(home, 'javac'), '-version'],
                                    capture_output=True, text=True, check=False)
        except OSError:
            continue
        version = (result.stdout or result.stderr).strip().removeprefix('javac ')
        if result.returncode == 0 and (version == '17' or version.startswith('17.')):
            return home.resolve()

    fail(
        '未找到 JDK 17（需要 javac / java / jar）。\n'
        '请安装 JDK 17 并设置环境变量 JAVA_HOME，或将 JDK 17 解压到：work\\工具\\jdk17'
    )
    raise AssertionError('unreachable')


def tool(jdk: Path, name: str) -> str:
    suffix = '.exe' if os.name == 'nt' else ''
    return str(jdk / 'bin' / f'{name}{suffix}')


def ensure_prerequisites(jdk: Path) -> tuple[Path, Path]:
    original_jar = ROOT / '随手口袋.jar'
    if not original_jar.is_file():
        fail(
            f'根目录缺少原版客户端：{original_jar}\n'
            '请将原版 随手口袋.jar（SHA-256: 7dddaaca...1f2a）放到仓库根目录后重试。'
        )

    microemu = WORK / '工具' / 'microemulator.jar'
    if not microemu.is_file():
        fail(
            f'缺少模拟器：{microemu}\n'
            '请自行下载 MicroEmulator 2.0.4 并放到 work\\工具\\microemulator.jar。'
        )

    try:
        import PIL  # noqa: F401
    except ImportError:
        fail(
            '当前 Python 环境缺少 Pillow（加载 1:1 地图必需）。\n'
            f'请在命令行执行：{sys.executable} -m pip install Pillow'
        )

    return original_jar, microemu


def build_wma_stub(jdk: Path, microemu: Path) -> Path:
    wma_jar = BUILD / 'wma_stub.jar'
    wma_classes = BUILD / 'wma_classes'
    src_dir = WORK / 'patches' / 'wma_stub' / 'src' / 'javax' / 'wireless' / 'messaging'
    sources = sorted(str(p) for p in src_dir.glob('*.java'))
    if not sources:
        fail(f'未找到 WMA 桩源码：{src_dir}')

    wma_classes.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [tool(jdk, 'javac'), '--release', '8', '-encoding', 'UTF-8',
         '-classpath', str(microemu), '-d', str(wma_classes), *sources],
        check=True,
    )
    subprocess.run(
        [tool(jdk, 'jar'), 'cf', str(wma_jar), '-C', str(wma_classes), 'javax'],
        check=True,
    )
    return wma_jar


def needs_content_rebuild() -> bool:
    db = WORK / 'data' / 'content.db'
    if not db.is_file():
        return True
    db_mtime = db.stat().st_mtime_ns
    watched = [WORK / 'data' / 'schema.sql', *(WORK / 'data' / 'src').rglob('*.json')]
    for extra in ('menus.json', 'region_maps.json', 'emoji_map.json'):
        p = WORK / 'data' / extra
        if p.is_file():
            watched.append(p)
    return any(p.stat().st_mtime_ns > db_mtime for p in watched)


def run_launcher(argv: list[str]) -> int:
    hd = True
    check_only = False
    for arg in argv:
        if arg in ('--classic', '--240'):
            hd = False
        elif arg == '--hd':
            hd = True
        elif arg == '--check-only':
            check_only = True
        elif arg in ('-h', '--help'):
            print('用法: 启动游戏.cmd [--hd | --classic]')
            print('  --hd       320x480 清晰文字模式（默认）')
            print('  --classic  240x320 原版按键尺寸模式')
            return 0
        else:
            fail(f'未知参数：{arg}（支持 --hd 或 --classic）')

    jdk = find_jdk()
    _, microemu = ensure_prerequisites(jdk)

    env = os.environ.copy()
    env['JAVA_HOME'] = str(jdk)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['PYTHONUTF8'] = '1'

    if check_only:
        print(f'[OK] JDK: {jdk}')
        print(f'[OK] Python: {sys.executable}')
        print(f'[OK] MicroEmulator: {microemu}')
        print(f'[OK] Mode: {"--hd (320x480)" if hd else "--classic (240x320)"}')
        return 0

    BUILD.mkdir(parents=True, exist_ok=True)
    local_jar = BUILD / 'kdjl_local.jar'
    if not local_jar.is_file():
        print('[1/4] 正在构建本地客户端补丁 work/build/kdjl_local.jar ...')
        subprocess.run([sys.executable, str(WORK / 'patches' / 'build_local.py')], env=env, check=True)

    if needs_content_rebuild():
        print('[2/4] 正在编译内容数据库 work/data/content.db ...')
        subprocess.run([sys.executable, str(WORK / 'tools' / 'build_data')], env=env, check=True)

    print('[3/4] 正在准备模拟器运行环境 ...')
    wma_jar = build_wma_stub(jdk, microemu)
    rms_home = Path(env.get('RMS_HOME') or (BUILD / 'rms-local')).resolve()
    rms_home.mkdir(parents=True, exist_ok=True)

    runner_src = (WORK / 'tools' / 'emulator' / 'OriginalRunner.java').read_text(encoding='utf-8')
    if hd:
        runner_src = (
            runner_src
            .replace('"240","320"', '"320","480"')
            .replace('frame.getWidth()!=240 || frame.getHeight()!=320',
                     'frame.getWidth()!=320 || frame.getHeight()!=480')
            .replace('kdjl/device.xml', 'kdjl/device_hd.xml')
        )

    temp_classes = Path(tempfile.mkdtemp(prefix='emulator-win.', dir=BUILD))
    server_proc: subprocess.Popen[bytes] | None = None
    log_path = BUILD / 'local-server.log'

    try:
        runner_java = temp_classes / 'OriginalRunner.java'
        runner_java.write_text(runner_src, encoding='utf-8')
        subprocess.run(
            [tool(jdk, 'javac'), '--release', '17', '-encoding', 'UTF-8',
             '-cp', str(microemu), '-d', str(temp_classes), str(runner_java)],
            check=True,
        )

        print('[4/4] 正在启动本地服务端 (127.0.0.1:15926) 与游戏窗口 ...')
        with log_path.open('wb') as log_file:
            server_proc = subprocess.Popen(
                [sys.executable, str(WORK / 'server' / 'local_server.py')],
                cwd=str(WORK),
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )

        ready = False
        for _ in range(80):
            if server_proc.poll() is not None:
                break
            if log_path.is_file() and 'Listening on ' in log_path.read_text(encoding='utf-8', errors='replace'):
                ready = True
                break
            time.sleep(0.1)

        if not ready:
            detail = log_path.read_text(encoding='utf-8', errors='replace') if log_path.is_file() else ''
            fail(f'本地服务端未能在预期时间内就绪。\n{detail}')

        classpath = os.pathsep.join([
            str(microemu),
            str(wma_jar),
            str(temp_classes),
            str(WORK / 'tools' / 'emulator'),
        ])
        mode_label = '320x480 高清文字模式' if hd else '240x320 原版尺寸模式'
        print(f'游戏已启动（{mode_label}）。关闭模拟器窗口后会自动停止本地服务端。')
        result = subprocess.run(
            [
                tool(jdk, 'java'),
                '-Djava.awt.headless=false',
                f'-Duser.home={rms_home}',
                '-Djava.net.useSystemProxies=false',
                '-cp', classpath,
                'OriginalRunner', 'gui', str(local_jar),
            ],
            cwd=str(WORK),
            env=env,
        )
        return result.returncode
    finally:
        if server_proc is not None and server_proc.poll() is None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server_proc.kill()
                server_proc.wait()
        shutil.rmtree(temp_classes, ignore_errors=True)


if __name__ == '__main__':
    try:
        sys.exit(run_launcher(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
    except subprocess.CalledProcessError as exc:
        fail(f'子命令执行失败（退出码 {exc.returncode}）：{exc.cmd}')

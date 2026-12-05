# 口袋精灵之英雄大陆

本地试玩版。使用指定版本的 Java ME 客户端，与本地服务端连接。项目附带闪光镇 9 张地图所需的内联图块。

## 准备依赖

- Python 3.12 和 Pillow。
- 完整的 JDK 17。设置 `JAVA_HOME`，或把 JDK 17 放到 `work/工具/jdk17/`。
- MicroEmulator 2.0.4，放到 `work/工具/microemulator.jar`。
- 从 GitHub Release [下载原版客户端](https://github.com/friosla/koudaijingling/releases/download/client-7dddaaca/suishou-koudai.jar)。下载后把 `suishou-koudai.jar` 改名为 `随手口袋.jar`，放到项目根目录，与 `启动游戏.cmd` 同级。已有原版 JAR 也可直接使用。构建脚本要求 SHA-256 为 `7dddaaca43354863e7d749d1fde7860fa97a8eb3c236eaa1eda5333c99061f2a`。

## Windows

在项目根目录的命令提示符里准备 Python 环境：

```bat
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install Pillow
```

双击 `启动游戏.cmd`，首次启动会自动构建，默认使用 320×480 高清模式。在命令提示符运行 `启动游戏.cmd --classic` 可切换到 240×320。原生 Windows 实机验证待完成。

## macOS

在项目根目录运行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install Pillow
export PATH="$PWD/.venv/bin:$PATH"

python3 work/patches/build_local.py
python3 work/tools/build_data
sh work/run.sh --hd
```

执行 `sh work/run.sh` 可使用 240×320 原版尺寸。

## 操作与存档

方向键或数字键 `2/4/6/8` 移动，`Enter` 或 `5` 确认和交互。左右软键按窗口底栏提示操作。

服务端存档在 `work/data/save.db`，模拟器存档在 `work/build/rms-local/`。备份前先退出游戏，再复制两处存档。

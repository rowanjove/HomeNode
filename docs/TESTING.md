# 测试

后端需要 Linux 或 WSL：

```sh
python3 tools/build.py
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 tools/privacy_check.py
```

浏览器测试需要 Node.js、playwright-core 和已安装的 Chromium/Chrome。可在本机 npm install --no-save playwright-core，node_modules 不进入发布包。设置 CHROMIUM_PATH 为本机浏览器可执行文件；PLAYWRIGHT_CORE 可指定模块路径。

在单独终端运行全新 Mock，再执行：

```sh
HOMENODE_URL=http://127.0.0.1:8180 HOMENODE_MOCK=1 node tests/browser.mjs
HOMENODE_URL=http://127.0.0.1:8180 node tests/activity_refresh.mjs
```

PowerShell 使用 $env:NAME='value' 设置等价变量。测试结果写入 .test-output，不进入发布包。所有测试设备与凭据均为虚构。真实 ARP、无线驱动和路由器仍需使用者在自己的环境验收。

本独立目录已通过 18 项后端及发布检查测试（含真实 CLI 启停与环境变量配置）、6 种视口的完整 Mock 浏览器测试，以及解压后的独立构建和隐私检查。真实硬件集成尚未验证。

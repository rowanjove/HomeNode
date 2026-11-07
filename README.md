# HomeNode

轻量、同源的家庭网络面板。它把局域网设备、节点状态、网卡流量、Wi‑Fi、活动记录和可选服务观测放在一个无需构建前端框架的界面里。

[English](README.en.md) · [部署指南](docs/DEPLOY.md) · [API 文档](docs/API.md) · [隐私与发布边界](PRIVACY.md)

以下界面图来自 Mock 演示数据，仅用于说明布局和交互，不是任何真实环境截图。

![HomeNode 总览（Mock）](docs/images/overview.png)

<details>
<summary>移动端预览（Mock）</summary>

<img src="docs/images/mobile.png" alt="HomeNode 移动端 Mock 预览" width="240">

</details>

## 适合什么场景

- 在家庭服务器或小型 Linux 节点上查看设备发现、在线状态、备注和分类。
- 需要一个能在桌面与手机浏览器使用的局域网工作台，而不是一套重型监控平台。
- 希望数据留在自己的节点上，并且能明确关闭外网探测、归属地查询和可选集成。

## 功能

- 设备：ARP 发现、在线/离线状态、手动 Ping、名称与分类、批量确认和删除记录。
- 节点：CPU、内存、Swap、磁盘、运行时间、网卡速率和累计流量。
- Wi‑Fi：当前链路信息和按需的周边热点扫描。
- 活动：设备、网络、系统、服务和自动化事件，支持分类、设备筛选与游标分页。
- 可选集成：systemd 服务、签到结果、PushPlus 结果摘要、PicoClaw 日志证据以及小米 RA74 路由器快照。
- 访问控制：默认回环监听；可选管理密钥会话、来源校验和有限的旧接口 CORS 兼容。

## 架构与体积

```text
浏览器 ──同源 HTTP──> Python 标准库 HTTP 服务
                         ├─ LAN / ICMP / Wi‑Fi 采集
                         ├─ 本地 JSON 与活动日志
                         └─ 可选 systemd / curl / 路由器适配
```

前端使用 HTML、CSS、原生 JavaScript 和 SVG；后端没有 pip 运行时依赖。当前静态资源构建结果约 35 KB gzip（以 `python3 tools/build.py` 的输出为准），适合低规格节点和 SSH 转发场景。实际采集依赖目标 Linux 的系统命令和权限，不能仅凭静态体积推断整机资源占用。

## 快速开始

演示模式不会扫描真实网络，数据只存在于进程内：

```sh
python3 tools/mock_server.py
```

然后打开 <http://127.0.0.1:8180/>。部署真实采集请阅读 [部署指南](docs/DEPLOY.md)；开始前先运行 `python3 tools/build.py`。

## 安全与隐私

公开目录不包含真实设备库、日志、账号、订阅、Token、密钥、截图或部署历史。运行时状态应放在 `state/` 或外部目录，并由 `.gitignore` 排除。管理密钥应保存在源码目录之外；默认关闭外网探测和 IP 归属地查询。完整边界见 [PRIVACY.md](PRIVACY.md)。

## 开发与发布检查

```sh
python3 tools/build.py
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 tools/privacy_check.py
python3 tools/package.py
```

`package.py` 按固定文件白名单生成 `release/homenode-source.zip`，不会收集运行状态或测试输出。浏览器测试需要额外安装 `playwright-core` 和本机 Chrome/Chromium，详见 [测试说明](docs/TESTING.md)。

## 许可证

HomeNode 0.1.0 以 Apache License 2.0 发布，具体条款见 [LICENSE](LICENSE)。

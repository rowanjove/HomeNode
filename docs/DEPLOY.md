# 部署与配置

本文面向 Debian、Ubuntu 等 Linux 主机。HomeNode 的运行时后端只使用 Python 标准库；系统采集按功能调用 `iproute2`、`arp-scan`、`iputils-ping`、`wpasupplicant`、`systemd` 和 `curl`。未安装某个可选工具时，对应数据会显示不可用。

## 1. 准备目录和依赖

将仓库放到任意临时目录，不要把真实状态文件放入 Git 工作区。下面的示例把代码安装到 `/opt/homenode`，把运行状态放在 `/var/lib/homenode`：

```sh
git clone https://github.com/rowanjove/HomeNode.git homenode
cd homenode
python3 --version                 # 需要 Python 3.9 或更新版本
python3 tools/build.py
sudo install -d -m 0755 /opt/homenode
sudo cp -a backend dist tools /opt/homenode/
sudo cp -a examples /opt/homenode/
```

如果 `/opt/homenode` 已经存在，请先为代码目录做带日期的备份，再执行复制；不要覆盖或删除 `/var/lib/homenode`。发布包也可以解压到临时目录后使用同样的 `cp -a backend dist tools examples /opt/homenode/`，不要把 `state/`、日志或个人配置复制进去。

Debian/Ubuntu 示例（按实际发行版调整包名）：

```sh
sudo apt-get update
sudo apt-get install -y python3 iproute2 arp-scan iputils-ping wpasupplicant curl
```

ARP 发现需要能够读取接口和运行 `arp-scan`；无线扫描需要目标接口、wpa_supplicant 控制接口及相应权限。服务采集依赖 systemd；在容器或非 systemd 系统上可设置 `HOMENODE_SERVICES=0`。

## 2. 先以回环方式验证

默认只监听回环地址，建议先用独立状态目录启动：

```sh
mkdir -p /tmp/homenode-state
HOMENODE_AUTO_SCAN=0 HOMENODE_SERVICES=0 \
  python3 backend/homeradar.py \
  --directory /tmp/homenode-state \
  --web "$PWD/dist" \
  --bind 127.0.0.1 \
  --port 8848 \
  --interface wlan0
```

打开 <http://127.0.0.1:8848/>，确认健康接口和静态资源：

```sh
curl --noproxy '*' http://127.0.0.1:8848/api/health
curl --noproxy '*' -I http://127.0.0.1:8848/js/app.js
```

把 `wlan0` 换成目标网卡。状态目录包含设备库、活动日志和活动设置，权限应限制为服务用户可读写。

## 3. 生产运行参数

生产建议使用独立状态目录和固定静态目录。先创建管理密钥目录和状态目录；密钥命令不会覆盖已有密钥：

```sh
sudo install -d -m 0750 /var/lib/homenode
sudo install -d -m 0700 /etc/homenode
sudo sh -c 'test -e /etc/homenode/management.key || (umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(32))" > /etc/homenode/management.key)'
sudo chmod 0600 /etc/homenode/management.key
sudo python3 /opt/homenode/backend/homeradar.py \
  --directory /var/lib/homenode \
  --web /opt/homenode/dist \
  --bind 127.0.0.1 \
  --port 8848 \
  --interface wlan0 \
  --management-key-file /etc/homenode/management.key
```

密钥文件必须是 24–512 个 ASCII 字符，权限建议 `0600`，且放在仓库之外。通过 SSH 本地转发访问回环端口，不要直接映射公网：

```sh
ssh -N -L 8848:127.0.0.1:8848 user@your-node
```

浏览器访问 <http://127.0.0.1:8848/>。若要允许受信任的本机名或旧客户端来源，分别使用 `HOMENODE_HOSTS` 和 `HOMENODE_CORS_ORIGINS`；Origin 必须包含协议和端口，例如 `http://127.0.0.1:8180`。

## 4. systemd 示例

`examples/homenode.service` 是模板，不会自动安装或修改系统服务。它假定代码已经位于 `/opt/homenode`，状态位于 `/var/lib/homenode`。复制后按目标网卡编辑外部环境文件中的 `HOMENODE_INTERFACE`；服务的 `ExecStart` 不应再写死网卡参数，以便环境文件覆盖：

```sh
sudo install -D -m 0644 examples/homenode.service /etc/systemd/system/homenode.service
# 复制并编辑仓库提供的环境示例；不要在仓库中保存密钥或真实配置
sudo install -m 0600 examples/homenode.env.example /etc/homenode/homenode.env
sudo editor /etc/homenode/homenode.env
sudo systemctl daemon-reload
sudo systemctl enable --now homenode.service
sudo systemctl status homenode.service --no-pager
```

如果此前已安装过版本，请先确认 `/opt/homenode/backend`、`/opt/homenode/dist` 和 `/etc/systemd/system/homenode.service` 均来自同一版本，再执行 `daemon-reload`。服务模板默认使用回环监听、独立状态目录；管理密钥默认为可选。生产使用时，在外部环境文件中取消 `HOMENODE_MANAGEMENT_KEY_FILE=/etc/homenode/management.key` 的注释，以启用上一步生成的密钥。

服务模板默认回环监听、关闭外网探测和 IP 归属查询，并使用 `UMask=0077`。ARP 扫描权限取决于服务用户和主机策略；如果普通服务用户不能执行扫描，应通过最小权限方式解决，不要把端口暴露到公网。

## 5. 可选集成

`HOMENODE_INTERNET=1` 才开启百度和 Cloudflare HTTPS 探测；`HOMENODE_IP_GEO=1` 才查询 IPinfo。PicoClaw 和签到适配只读取部署者通过 `HOMENODE_PICO_CONFIG`、`HOMENODE_CHECKIN_DIR` 指定的现有文件；仓库不提供任何凭据。PushPlus 只记录脱敏的发送结果，不保存 Token 或消息正文。

路由器设置从 SSH 回环入口进入，当前只适配小米 RA74。路由器密码、会话和证书指纹仅在内存保留。首次绑定前确认当前网关是你管理的设备。

## 6. 升级、备份与排错

升级前备份 `/var/lib/homenode`、`/etc/homenode` 和当前 `/opt/homenode` 代码目录；不要把备份放在仓库内。替换代码前停止服务，重新运行 `python3 tools/build.py`，按上面的 `cp -a` 更新 `backend` 与 `dist`，再重启服务并检查 `/api/health`。查看服务日志：

```sh
sudo journalctl -u homenode.service -n 100 --no-pager
```

常见问题：

- 页面能打开但设备为空：检查 `--interface`、`arp-scan` 权限和当前网段。
- Wi‑Fi 扫描不可用：检查 wpa_supplicant 控制接口；扫描可能短暂影响无线链路。
- 服务均显示未知：确认 systemd 环境，或设置 `HOMENODE_SERVICES=0` 停止可选采集（界面仍保留未知状态）。
- 写操作返回 401：使用管理密钥登录，或检查密钥文件格式和会话 Cookie。
- CORS 返回 403：使用同源访问，或仅为明确受信任 Origin 设置 `HOMENODE_CORS_ORIGINS`。

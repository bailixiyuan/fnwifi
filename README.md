# fnwifi — 飞牛 NAS Wi-Fi 热点

把飞牛 NAS 的有线网络变成可管理的共享 Wi-Fi 热点。应用以 `.fpk` 形式安装，在飞牛 App Center 中提供原生入口，包含状态、配置、客户端列表和启停控制。

- GitHub：<https://github.com/bailixiyuan/fnwifi>
- 许可证：MIT

## 功能

- 苹果风格管理界面：浅色玻璃卡片、系统字体、iOS 风格开关与分段控件
- 扫码连接：开启热点后自动生成 `WIFI:` 二维码，iPhone 相机扫码即可加入；支持放大、显示/复制 SSID 与密码
- 硬件自适应：枚举所有无线网卡，读取 `iw`/内核的 AP 与信道能力；多网卡可手动指定，单网卡自动选择
- 2.4GHz / 5GHz 热点：SSID、纯 WPA2-PSK/AES 密码、信道、开机自动启动；5GHz 只列出当前监管域真正允许 AP 的非 DFS 信道
- DHCP 与 DNS：内置 dnsmasq，默认网段 `192.168.12.1/24`
- 有线网络共享：自动识别默认上行，配置 NAT 和 FORWARD 规则；自动排除热点网卡本身
- 客户端列表：读取 dnsmasq 租约，显示主机名、IP、MAC 和租约时间
- 兼容启动：优先 hostapd；镜像没有 hostapd 或驱动拒绝 hostapd 时，回退到 NetworkManager WPA2 AP
- 管理员专用：飞牛统一网关鉴权 + `X-Trim-Isadmin` 校验
- 权限隔离：root helper 管理 hostapd/dnsmasq/iptables；Web 服务降权到应用用户

## 界面截图

截图使用 `Demo-NAS` / `demo-wifi-2026` 演示数据，避免暴露真实 Wi-Fi 密码。

| 桌面端总览 | 扫码连接 |
| --- | --- |
| ![桌面端总览](docs/screenshots/desktop-overview.png) | ![扫码连接](docs/screenshots/qr-connect.png) |

| 移动端总览 | 移动端扫码 |
| --- | --- |
| ![移动端总览](docs/screenshots/mobile-overview.png) | ![移动端扫码](docs/screenshots/mobile-qr.png) |

## 构建

```bash
git clone https://github.com/bailixiyuan/fnwifi.git
cd fnwifi
```

需要 Python 3.12（开发机）和仓库内的 `tools/fnpack`。目标 NAS 推荐安装 `hostapd`，但不是硬依赖：

```bash
# 可选：优先使用 hostapd，兼容 iPhone/macOS 更稳
sudo apt-get install -y hostapd

./tools/fnpack build --nosign fnwifi
```

生成 `fnwifi.fpk`。该包未签名，仅用于本机/内网调试安装；正式分发的签名与开发者信息需要在上架流程中配置。

## 上架飞牛

上架需要开发者账号、有效签名证书和审核材料。完整步骤、当前缺口与审核说明见 [docs/STORE_PUBLISHING.md](docs/STORE_PUBLISHING.md)。

- 飞牛应用开发者中心：<https://developer.fnnas.com/console>
- 应用签名文档：<https://developer.fnnas.com/docs/quick-started/app-signing/>
- 上架应用文档：<https://developer.fnnas.com/docs/quick-started/publish-application/>
- 本应用隐私说明：[PRIVACY.md](PRIVACY.md)

## 安装与打开

1. 飞牛 App Center → 手动安装 → 选择 `fnwifi.fpk`，按提示接受未签名包风险。
2. 安装后启动 `WiFi 热点`，在应用中心打开。
3. 首次启动会生成随机 14 位密码，可在应用界面查看或修改。

命令行安装：

```bash
appcenter-cli install-fpk /path/to/fnwifi.fpk
appcenter-cli start fnwifi
```

## 配置与运行文件

- 配置：`/vol1/@appconf/fnwifi/config.json`（root 600，含 Wi-Fi 密码）
- 运行数据：`/vol1/@appdata/fnwifi/`（dnsmasq 配置、租约、日志、状态）
- 程序：`/vol1/@appcenter/fnwifi/`
- 网关入口：`/app/fnwifi`，Unix socket：`/var/apps/fnwifi/target/app.sock`

默认配置：SSID `fn-hotspot`、2.4GHz、信道 6、`192.168.12.1/24`、DHCP `.10–.254`、开机自动启动。

## 硬件与系统适配

- 网卡按 AP 能力选择，不再假定固定接口名；常见 `wlp*`、`wlan*`、USB 网卡都走同一套发现逻辑。
- 信道来自 `iw phy` 的实际频段表：带 `no IR`、`disabled` 或 `radar detection` 的信道不会提供给 UI。没有 `iw` 时退回 NetworkManager 能力表。
- 5GHz 不是“硬件支持就启用”，而是“当前监管域允许 AP 才启用”。例如 Intel AC 3165 在 `country 00` 下所有 5GHz 信道都是 `no IR`，应用会只提供 2.4GHz。
- 多张无线网卡时，设置页出现“无线网卡”选择；单张时自动选择。
- 上行默认路由会自动排除热点网卡，避免把客户端流量回灌到 AP。
- hostapd 可用时优先使用；缺失或驱动拒绝时，自动尝试 NetworkManager AP 兼容模式。
- `platform=all`，应用侧没有 x86 二进制；仍依赖 fnOS 提供的 `nmcli`、`dnsmasq`、`iptables`，以及可选的 `hostapd`/`iw`。

## 已知限制（本机实测）

本机为 fnOS 1.2.1202、Intel Dual Band Wireless-AC 3165：

- 2.4GHz AP、DHCP、NAT、管理界面均正常。
- 2.4GHz 使用 hostapd 固定 `WPA-PSK + CCMP`，避免 NetworkManager AP 模式同时广播 WPA2/WPA3 导致 iPhone 15 Pro、macOS 无法完成握手。
- 硬件支持 5GHz，但当前系统加载的 Debian `regulatory.db` 签名校验失败，Intel 自管理监管域为 `country 00`，5GHz 信道标记为 `no IR`；应用现在会基于 `iw` 结果自动禁用 5GHz 选项，不再误报可用。
- 应用保留 5GHz 代码路径，并在失败时返回明确提示、自动回滚配置；其他网卡/监管域允许时会正常列出可用信道。
- 如果后续 fnOS 内核/固件修复监管数据库或放开 5GHz AP，可再测试 5GHz 选项。

## 开发验证

已验证：

- 2.4GHz 热点启动/停止/恢复
- DHCP 服务、NAT MASQUERADE、FORWARD 规则
- 管理员 header 鉴权（缺少 header 返回 403）
- 静态资源路径 `/app/fnwifi/style.css`、`/app/fnwifi/app.js`、`/app/fnwifi/qrcode.js` 返回 200
- Wi-Fi 二维码为本地离线生成（`qrcode-generator`，MIT），不请求第三方接口；已用 QR 解码器验证中文 SSID 和特殊字符
- 路径穿越请求返回 404
- 5GHz 启动失败提示与配置回滚，随后 2.4GHz 可恢复
- 新 helper 在 Intel AC 3165 上探测到 `2.4GHz: 1–11`、`5GHz: 无可用 AP 信道`，与 `iw phy` 的 `no IR` 一致

## 架构

```text
App Center / 飞牛网关
        │  /app/fnwifi
        ▼
server.py (fnwifi_app，非 root)
        │  Unix socket RPC
        ▼
helper.py (root)
        ├── 网卡/信道探测：iw + nmcli + sysfs
        ├── hostapd: 首选 WPA2-PSK/AES AP
        ├── NetworkManager AP: hostapd 不可用时的兼容路径
        ├── dnsmasq: DHCP/DNS
        └── iptables: NAT + FORWARD
```

## 开源协议

本项目代码以 MIT License 开源，详见 [LICENSE](LICENSE)。

二维码实现使用 `qrcode-generator`（MIT），来源和声明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。`hostapd`、`dnsmasq`、NetworkManager、`iptables`、`iw` 由系统提供，不随仓库分发。
# 飞牛应用中心上架指引

本文按飞牛应用开放平台当前文档整理，适用于 `fnwifi 1.0.5`。官方入口：

- 开发者中心：<https://developer.fnnas.com/console>
- 应用上架流程：<https://developer.fnnas.com/docs/quick-started/publish-application/>
- 应用签名：<https://developer.fnnas.com/docs/quick-started/app-signing/>
- 上架协议与审核规则：<https://developer.fnnas.com/app-publishing/>

## 当前状态

- 代码仓库：<https://github.com/bailixiyuan/fnwifi>
- 应用 ID / 包名：`fnwifi`
- 版本：`1.0.5`
- 平台：`all`
- 当前安装包：`fnwifi.fpk`，由 `fnpack build --nosign` 生成，**不能直接提交上架**
- 仓库已包含：源码、MIT 许可证、`PRIVACY.md`、`docs/screenshots/` 功能截图
- 当前开发者证书：尚未配置 (`fnpack cert status` 显示 missing)
- 当前唯一明确的阻塞项：开发者账号与签名证书

## 1. 注册并激活开发者账号

1. 打开 <https://developer.fnnas.com/console>。
2. 按页面申请开发者账号，填写开发者名称、邮箱、计划上架应用说明等资料。
3. 通过邮件激活账号，按页面要求完成手机号、身份信息或主体资质验证。
4. 阅读并同意《飞牛应用开发者中心应用上架协议》和审核规则。
5. 确认商店中显示的开发者名称。当前仓库 `manifest` 使用的是 `YG`；如果开发者认证主体是个人，按平台要求保持一致，避免审核时出现主体不一致。

## 2. 申请并导入签名证书

在仓库以外的独立目录执行，私钥不要放进 Git 仓库：

```bash
mkdir -p ~/fnwifi-signing
cd ~/fnwifi-signing
chmod 700 .

openssl req -new -newkey rsa:2048 -nodes \
  -keyout developer.key -out developer.csr \
  -subj "/CN=fnOS Development/O=fnOS/OU=P1"
chmod 600 developer.key
```

1. 只把 `developer.csr` 上传到开发者中心的证书管理页面。
2. 下载平台签发的证书为 `developer.crt`。
3. 回到仓库所在开发机，导入证书：

```bash
cd /Users/mac/Desktop/fnnas-wifi-hotspot
./tools/fnpack cert import -key ~/fnwifi-signing/developer.key -crt ~/fnwifi-signing/developer.crt
./tools/fnpack cert status
```

`fnwifi.fpk` 当前未签名；重新打包前不要删除旧包，确认新包签名状态后再替换。

## 3. 生成最终签名包

```bash
cd /Users/mac/Desktop/fnnas-wifi-hotspot
./tools/fnpack cert status
./tools/fnpack build
shasum -a 256 fnwifi.fpk
```

也可以显式指定签名文件：

```bash
./tools/fnpack build \
  --key ~/fnwifi-signing/developer.key \
  --cert ~/fnwifi-signing/developer.crt
```

注意：

- 提交上架的包必须使用 `fnpack build`，不要继续使用带 `--nosign` 的包。
- 签名包生成后，先在测试设备上安装、升级、卸载并验证，最后再上传。
- 如果之后修改了 `manifest`、代码、静态资源或图标，必须重新打包、重新签名。
- 私钥不要提交到仓库；当前 `.gitignore` 已忽略 `*.key`、`*.crt`、`*.csr` 和 `developer.*`。

## 4. 准备商店材料

### 图标

仓库已有：

- `fnwifi/ICON.PNG`
- `fnwifi/ICON_256.PNG`
- `fnwifi/app/ui/images/icon_64.png`
- `fnwifi/app/ui/images/icon_256.png`

### 截图

仓库 `docs/screenshots/` 已加入四张真实 UI 截图，使用 `Demo-NAS` / `demo-wifi-2026` 演示数据：

- `desktop-overview.png`：桌面端运行状态和配置
- `qr-connect.png`：扫码连接弹层
- `mobile-overview.png`：移动端总览
- `mobile-qr.png`：移动端扫码弹层

上传时先用当前实际界面复核截图，不要把演示 Wi-Fi 密码当成用户真实密码。截图应展示真实应用界面，不使用占位图。

### 商店文案

建议直接使用或按飞牛开发者中心字段调整：

- 名称：`WiFi 热点`
- 简短描述：`把 NAS 的有线网络变成可管理的共享 Wi-Fi 热点`
- 详细介绍：

```text
在飞牛 NAS 上创建和管理共享 Wi-Fi 热点。应用会自动识别无线网卡和当前监管域允许的 AP 信道，支持 2.4GHz/5GHz 热点、WPA2 密码、离线二维码连接、客户端列表、DHCP/DNS 和有线网络共享。

热点配置保存在 NAS 本地，管理入口只对飞牛管理员开放。不同无线网卡的 5GHz AP 能力取决于驱动和监管域；没有可用 5GHz AP 信道时会自动禁用 5GHz 选项。
```

- 版本更新说明：

```text
1.0.5
- 自动探测无线网卡和真实可用 AP 信道
- 多网卡时可在设置中指定无线网卡
- 5GHz 按驱动和监管域能力启用
- 增加离线 Wi-Fi 二维码
- hostapd 不可用时尝试 NetworkManager AP 兼容模式
```

### 隐私政策和支持地址

- 隐私政策：<https://github.com/bailixiyuan/fnwifi/blob/main/PRIVACY.md>
- 支持地址：<https://github.com/bailixiyuan/fnwifi/issues>
- 源码地址：<https://github.com/bailixiyuan/fnwifi>

`PRIVACY.md` 描述的是本地处理：不包含统计、埋点、广告或远程上报。Wi-Fi 密码、客户端租约和本地日志保存在 NAS 上。

## 5. 审核前在测试设备验证

至少在一台干净的 fnOS 测试设备上验证最终签名包：

- 管理员安装、启动、停止、卸载、重新安装、升级。
- 应用入口能打开，页面能读取状态。
- 2.4GHz 热点可启动，客户端能连上并拿到 DHCP 地址，NAT 能访问互联网。
- 二维码可被 iPhone 相机识别，SSID/密码与配置一致。
- 关闭热点后才能修改配置，保存后再次启动生效。
- 多网卡设备能选择网卡；单网卡设备不出现无意义的选择框。
- 5GHz 在支持且监管域允许的网卡上可用；没有可用信道时选项禁用，不误报。
- hostapd 缺失或驱动拒绝时可以回退 NetworkManager AP；失败时给出提示并恢复配置。
- 非管理员打开应用时由飞牛网关鉴权；缺少管理员标记的 API 请求被拒绝。
- 卸载后检查配置、租约和日志目录的处理是否符合预期。
- 查看日志，确认没有异常重启、进程遗留、iptables 规则残留。

当前开发机的实测范围是 fnOS 1.2.1202 + Intel AC 3165：2.4GHz 正常，5GHz 因监管域全部 `no IR` 被禁用。这是硬件/监管域限制，不是截图或功能缺失。

## 6. 在开发者中心提交

1. 登录开发者中心，创建新应用，应用 ID 使用 `fnwifi`。
2. 上传签名后的 `.fpk`。
3. 等待平台解析完成，核对解析出的：
   - 包名：`fnwifi`
   - 版本：`1.0.5`
   - 平台：`all`
   - 最低系统版本：`1.2.0`（以开发者中心解析结果为准）
4. 补充商店介绍、图标、截图、隐私政策、支持地址和审核说明。
5. 提交审核。审核期间按页面状态处理补正；如果需要修改，先撤销或重新提交，不要替换已上传的签名包内容后继续沿用旧审核记录。

### 审核说明模板

```text
fnwifi 是飞牛 NAS 的 Wi-Fi 热点管理应用，管理员通过 fnOS 应用中心入口打开，配置 SSID、WPA2 密码、频段、信道和开机自动启动。

核心验证：
1. 管理员启动应用，查看热点状态、SSID、信道和在线客户端。
2. 开启热点后用手机扫描离线二维码，确认能连接并获取 192.168.12.x 地址，NAS 有线上行能访问互联网。
3. 关闭热点，修改配置并保存，再启动验证生效。
4. 多网卡设备切换无线网卡；不支持 5GHz AP 的设备会自动禁用 5GHz。

依赖和权限：
- 应用包含 root helper，用于配置 hostapd、dnsmasq 和 iptables；管理入口只对 fnOS 管理员开放。
- 优先使用镜像中的 hostapd；缺失或驱动拒绝时尝试 NetworkManager WPA2 AP。
- 需要 python312；hostapd 为可选运行时依赖。
- 不修改 fnOS 系统文件，不联网上报数据；Wi-Fi 配置、客户端租约和日志仅保存在 NAS 本地。
- 当前测试设备 Intel AC 3165 的 5GHz 信道被监管域标记为 no IR，因此该设备仅启用 2.4GHz；其他网卡按实际能力显示。
- 无测试账号，使用 fnOS 管理员会话和统一网关。

隐私说明：https://github.com/bailixiyuan/fnwifi/blob/main/PRIVACY.md
源代码：https://github.com/bailixiyuan/fnwifi
```

## 7. 审核通过后发布

审核通过后版本通常进入待发布状态，还需要在开发者中心点击“发布上线”，才会面向所有用户开放。之后更新版本重复签名、上传、审核和发布流程。

## 上架前待办清单

- [ ] 申请并激活飞牛开发者账号
- [ ] 生成 CSR，上传到开发者中心并下载证书
- [ ] `fnpack cert import`，确认 `fnpack cert status` 正常
- [x] 功能截图已加入仓库
- [x] 隐私说明已加入仓库
- [x] GitHub 仓库地址和源码地址已填写
- [ ] 用签名包在干净测试设备完成安装/升级/卸载测试
- [ ] 在开发者中心填写商店文案、截图、隐私政策、支持地址
- [ ] 填写审核说明并提交
- [ ] 审核通过后点击“发布上线”

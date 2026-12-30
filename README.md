# RustDesk 定制客户端构建管线

基于 GitHub Actions 的 RustDesk 自定义客户端流水线：跟随上游 1.5.x 打补丁、注入配置、编译并发布 Windows / macOS / Linux / Android 安装包。核心目标是通过编译期锁定层强制单向剪贴板与单向文件传输，内嵌自建服务器配置，并让客户端只信任本仓库签发的更新元数据。

本仓库面向当前维护者定制，不是通用模板；Fork 后需按下方清单配置 Secrets 才能产出可用客户端。

## 架构

```
上游 rustdesk/rustdesk 发布新版本
        │ 每日定时检测 (upstream-sync.yml)
        ▼
校验补丁可应用 ──失败──▶ 开 Issue（附冲突 hunk 定位），停止
        │ 通过
        ▼
比对上游构建 pin（只读；有变更开 Issue 人工复核）
        ▼
fast-check 编译门禁（cargo check + dart analyze）
        │ 失败──▶ 开 Issue 附错误摘要，全量构建不启动
        │ 通过
        ▼
并行派发 build-windows / build-macos / build-linux / build-android
        │
        ▼
七类产物齐备后派发 sign-update-metadata（ed25519 签名）
        ▼
已安装客户端校验 .sig 并自动更新
```

## 当前功能

- **强制单向策略**：`one-way-clipboard-redirection = "Y"` 与 `one-way-file-transfer = "Y"` 写入 `config::BUILTIN_SETTINGS`，编译期生效，界面不可见不可改。仅禁止「受控端 → 控制端」方向，控制端到受控端仍可用。上游 1.5.0 以下存在 One-Way File Transfer Bypass 漏洞，因此必须使用 >= 1.5.0。
- **内置服务器与密码**：ID/中继/API 服务器及公钥以单字节 XOR 混淆写入 `src/embedded_config.rs`，通过 `OVERWRITE_SETTINGS` 锁定；预设密码在构建时计算加盐 SHA-256 后写入 `HARD_SETTINGS`，明文不落盘。
- **隐藏网络设置页**：由 `RD_HIDE_NETWORK_UI` 控制（默认隐藏）。
- **自签名自动更新链**：客户端信任的 ed25519 公钥与服务端签名私钥由同一个 `UPDATE_SIGNING_SEED_HEX` 推导，更新元数据与产物 URL 前缀均指向自己的发布仓。

已删除的旧功能：无人值守隐藏连接管理窗口与唤回面板（030-052）、WS 预置地址（070）、注入字段遮蔽（080）、自定义更新验签公钥补丁（120，改由 015 实现）、作者下载站（130）。

## 快速开始

1. 在 **Settings → Secrets and variables → Actions** 配置全部必填 Secrets，尤其是 `RD_ID_SERVER`、`RD_KEY`、`UPDATE_SIGNING_SEED_HEX`。
2. Actions → **Build Windows Custom Client** → Run workflow，`tag` 填 `1.5.5-1`（`upstream_ref` 填上游真实 tag `1.5.5`）。其余平台工作流同理，或使用 **Upstream Sync** 自动派发。
3. 七类产物齐备后运行 **Sign Update Metadata**（或由 sync 自动派发），生成 `rustdesk-update.json` 与 `.sig`。
4. 客户端安装后服务器配置已内置，无需设置。

### 生成 UPDATE_SIGNING_SEED_HEX

在可信机器上执行，输出 64 位十六进制字符串，填入同名 Secret 并离线备份：

```
python3 -c "import secrets; print(secrets.token_hex(32))"
```

`scripts/gen_embedded_config.py` 与 `scripts/sign_update_metadata.py` 都从这枚 seed 推导同一把 ed25519 密钥对。缺失或格式错误时客户端写入全零公钥（fail-closed），签名工作流直接报错。**这枚 seed 一旦发布过客户端就不能更换**，否则旧客户端会拒签后续更新。

### macOS 签名说明

本仓库没有 Apple Developer Program 会员，macOS DMG 使用 **ad-hoc 签名**：对 `RustDesk.app` 内每个 Mach-O 与 DMG 本身执行 `codesign -s - --options runtime`，满足 Apple Silicon 的可执行签名要求，但不通过 Gatekeeper 的开发者身份验证。用户在首次打开（以及每次更新后）需要到「系统设置 → 隐私与安全性 → 安全性」点「仍要打开」并输入密码；受管 Mac 若禁止非已识别开发者应用则无法运行。自动更新的 ed25519 校验与 Apple 代码签名是两套独立机制，不受影响。

若日后取得 Developer ID Application 证书与 App Store Connect API 密钥，可在 `build-macos.yml` 中改用 `MACOS_P12_BASE64`、`MACOS_P12_PASSWORD`、`MACOS_CODESIGN_IDENTITY`、`MACOS_NOTARIZE_JSON` 完成正式签名与公证。

## Secrets 与 Variables

配置位置：仓库 **Settings → Secrets and variables → Actions**。

| Secret | 必填 | 说明 |
|---|---|---|
| `RD_ID_SERVER` | 是 | ID 服务器 `host:port` |
| `RD_KEY` | 是 | 服务端 `id_ed25519.pub` 完整内容 |
| `UPDATE_SIGNING_SEED_HEX` | 是 | 32 字节 ed25519 seed 的 64 位 hex，客户端验签公钥与更新元数据签名共用 |
| `RD_RELAY_SERVER` | 否 | 中继服务器 `host:port`，缺省由客户端推导 |
| `RD_API_SERVER` | 否 | API 服务器 URL |
| `RD_PRESET_PASSWORD` | 否 | 内置无人值守固定密码，构建时加盐哈希后嵌入 |
| `RD_RELEASE_REPO` | 否 | 客户端更新检查指向的 `owner/repo`，默认本仓库 |
| `RD_WEBSOCKET_ID` | 否 | WS 模式完整 `ws://`/`wss://` ID 地址 |
| `RD_WEBSOCKET_RELAY` | 否 | WS 模式完整中继地址 |
| `RD_HIDE_NETWORK_UI` | 否 | 默认 `true` 隐藏网络设置页；设 `false` 显示 |
| `RELEASE_PAT` | 条件 | 仅当 `RELEASE_REPO` 指向外部发布仓时需要，需该仓 Contents:read/write |

| Variable | 必填 | 说明 |
|---|---|---|
| `RELEASE_REPO` | 否 | 安装包发布目标仓，同时作为每日同步检测是否已发布的依据；默认本仓库 |

## 自动更新机制

- 客户端检查发布仓的 `releases/latest`，比对版本号，弹窗后下载对应平台的 `.exe` / `.msi` / `.dmg` / `.deb` / `.rpm` / `.apk`。
- 元数据 `rustdesk-update.json` 与 `.sig` 由 `UPDATE_SIGNING_SEED_HEX` 对应的私钥签发；客户端用 `015-trust-custom-update-key.patch` 编译进的公钥验签，并校验产物 URL 前缀与文件大小、SHA-256。
- tag 即完整版本号（CI 写入 Cargo.toml/Cargo.lock）。建议本地构建加 `-N` 后缀，如 `1.5.5-1`。
- Windows 的 `020-update-source.patch` 把更新检查指向自己的发布仓，`060-changelog-link.patch` 把 Changelog 链接剥离 `-N` 后缀指向上游对应 Release。

## 工作流

| 工作流 | 触发 | 职责 |
|---|---|---|
| `upstream-sync.yml` | 每日 UTC 21:00 / 手动 | 校验补丁、只读比对构建 pin、fast-check 门禁、通过才派发四平台构建与签名 |
| `fast-check.yml` | sync 派发 / 手动 | `cargo check --lib` 与 `dart analyze`，不打包不发布 |
| `build-windows.yml` | sync 派发 / 手动 | Windows x64 exe + msi，失败自动开 Issue |
| `build-macos.yml` | sync 派发 / 手动 | macOS x86_64 + aarch64 ad-hoc 签名 DMG |
| `build-linux.yml` | sync 派发 / 手动 | Linux x86_64 deb + rpm |
| `build-android.yml` | sync 派发 / 手动 | Android arm64-v8a + armeabi-v7a 正式签名 APK，缺签名密钥即失败 |
| `sign-update-metadata.yml` | sync 派发 / 手动 | 等待七类产物齐备后签发更新元数据；不齐则失败 |

权限按最小原则拆分：构建作业均为 `contents: read`，仅各 `publish` 作业与签名工作流具备 `contents: write`。所有第三方 action 固定到 commit SHA，Windows 下载的定制 Flutter 引擎与虚拟显示驱动均校验 SHA-256，Android 签名密钥仅在签名步骤可见。

## 补丁清单

按顺序应用 `patches/*.patch`：

| 补丁 | 覆盖文件 | 作用 |
|---|---|---|
| `010-core-config-hook.patch` | `src/lib.rs`、`src/core_main.rs`、`src/flutter_ffi.rs` | 注册 `embedded_config` 并在启动时调用 `init()`，适配 1.5.5 的 Linux DRM 提前分支 |
| `015-trust-custom-update-key.patch` | `src/update_metadata.rs`、`src/updater/artifact.rs` | 客户端信任公钥与更新产物 URL 前缀改由 `embedded_config` 提供，保留 github.com 纯 HTTPS 限制 |
| `020-update-source.patch` | `src/common.rs` | 更新检查指向自己的发布仓 |
| `060-changelog-link.patch` | `flutter/lib/desktop/pages/desktop_home_page.dart` | Changelog 链接剥离本地 `-N` 后缀 |

`src/embedded_config.rs` 不属于补丁，由 `scripts/gen_embedded_config.py` 在每次构建前按 Secrets 生成。上游升级后若补丁校验失败，只 rebase 报错的那一支，再用全新上游源码树（含 `git submodule update --init --recursive`）按序 `git apply --check` 验证。

## 故障排查

| 症状 | 处置 |
|---|---|
| `Patch validation failed for upstream X` | 看 Issue 中首个失败补丁与冲突 hunk，rebase 对应补丁；门禁会拦下全量构建 |
| `fast-check` 失败 | 补丁能贴上但编译不过，看 Issue 错误摘要或 run 日志 |
| `UPDATE_SIGNING_SEED_HEX is missing or invalid` | Secret 未配置或不是 64 位 hex；客户端写入全零公钥，签名工作流报错 |
| 客户端不提示更新 | 确认 `rustdesk-update.json` 与 `.sig` 已发布、`.sig` 中 `key_id` 为 `2026-custom-ed25519-main`、seed 与编译时一致 |
| macOS 提示「无法验证开发者」 | 预期行为：在「系统设置 → 隐私与安全性 → 安全性」点「仍要打开」；每次更新后需重复 |
| Android 签名失败 | 检查 `ANDROID_SIGNING_KEY` / `ANDROID_ALIAS` / `ANDROID_KEY_STORE_PASSWORD` / `ANDROID_KEY_PASSWORD`，缺任一都会直接失败，不会发布 debug 包 |

## 安全说明

- 服务器地址与公钥经 XOR 混淆，仅提升静态扫描门槛，**可被逆向还原**；不要把它当作保密手段，访问控制应依靠服务端公钥校验与强密码。
- 预设密码采用上游永久密码格式 `SHA256(password || salt)` + `"00"` 的 base64，单轮 SHA-256 无 KDF、盐随二进制公开，弱口令可离线爆破，请使用高强度密码。
- 内置密码即无人值守访问凭证，仅部署在有权管理的设备上；泄露后需发新版本轮换。
- 本仓库为 AGPL-3.0，基于上游 RustDesk 的修改与脚本同样以该许可发布，见 [LICENSE](LICENSE)。

# P0-02 R1 自动化测试与安全审查报告

**日期：** 2026-12-02（Asia/Shanghai）
**状态：** `P0_02_R1_DEPLOYMENT_READY`
**版本：** `0.1.1`
**基线：** Main `53e7c876719f153f837fec83486949b52e506119`
**范围：** 源码、部署合同、脚本、systemd 模板与部署包；没有连接或修改 GCP VM。

## 验证结果

| 项目 | 结果 | 执行证据 |
|---|---|---|
| Python 源码编译 | PASS | `bash scripts/run-tests.sh` 执行 `python3 -m compileall -q qa_runner tests scripts/*.py`，退出码 0 |
| 单元、API 与 TLS 测试 | PASS | `python3 -m unittest discover -s tests -v`：41 项通过、0 项失败；保留原有 25 项并新增 16 项 |
| API/TLS 行为 | PASS | 13 项 API 测试、1 项本地 TLS 集成测试均通过；TLS 测试验证默认不信任时失败、明确 CA 与主机名时成功 |
| ADB 路径、用户协作与设备生命周期 | PASS | 覆盖非标准绝对路径、相对路径拒绝、共享 ADB 不可用时不启动客户端、现有 AVD 复用、启动超时、受控停止和重复启动拒绝/接管 |
| 缺失 SDK/AVD 负向检查 | PASS | SDK root、ADB 二进制和现有 AVD 元数据缺失时均失败关闭 |
| systemd 结构与配置一致性 | PASS | 测试解析 Runner、ADB、Emulator 及 timer unit，检查运行用户、环境文件、loopback listener、启动类型、重启策略、独立生命周期和持久日志路径 |
| Shell 脚本语法 | PASS | `run-tests.sh` 对 `scripts/*.sh` 逐个执行 `bash -n`，退出码 0 |
| 安全静态检查 | PASS | `bash scripts/security-review.sh`：无固定旧 ADB 路径、无 token 字面量、无 TLS 校验绕过；检查 Tailscale bind、loopback ADB、systemd 加固和 ADB 锁 |
| systemd 实际 unit 校验 | BLOCKED | 本地执行 `systemd-analyze verify systemd/qa-runner.service systemd/qa-adb-server.service systemd/qa-emulator.service systemd/qa-runner-cert-refresh.service systemd/qa-runner-cert-refresh.timer systemd/qa-runner-healthcheck.service systemd/qa-runner-healthcheck.timer` 时失败于 `Failed to create directory '/run/systemd/': Read-only file system`，命令退出码 1；这是 Cloud sandbox 的只读运行目录限制，不是 unit parse 错误。仓库静态结构检查通过；GCP Ubuntu 24.04 上的加载验证待授权部署后执行 |
| GCP 部署与 Cloud 连通 | NOT RUN | 按本轮边界没有 SSH、systemd 操作、服务探测或 VM 配置修改；不得视作部署 PASS |

## 新增 16 项回归覆盖

- 非标准 ADB 绝对路径、相对路径拒绝、共享 ADB Server 不可用时拒绝启动 ADB 客户端。
- SDK root、ADB binary 或现有 AVD 元数据缺失时失败关闭。
- Emulator 未运行时使用指定 SDK/AVD 启动，并等待 `sys.boot_completed=1`。
- Android 启动超时后只停止 Runner 管理的目标进程；已有同一 AVD 被接管而不重复启动；ADB 受控停止只发给配置的 Emulator。
- Runner、ADB Server 和 Emulator systemd 生命周期隔离，ADB Server 的端口、用户和持久日志配置符合部署合同。
- 环境默认值合并可重复运行，保留现有 token、自定义 ADB 路径、文件权限；重复 key 不覆盖并失败关闭。
- 安装、升级、验证、诊断和卸载入口引用 Android 环境验证及独立服务，卸载保留 Android 数据与日志。

## 失败记录与回归

1. **默认 serial 造成原有多设备测试回归。** 新增运行时默认后，原有 `test_ambiguous_emulator_is_not_selected` 报告已配置目标，导致其多设备拒绝选择断言失败。根因是 Python `Settings` 的直接构造默认值改变。修复为保留直接构造的 `None` 语义，同时 `Settings.from_env()` 和部署环境仍明确默认到 `emulator-5554`。最终 41 项测试全部通过。
2. **systemd 单元测试解析重复键失败。** Runner unit 允许多条 `Environment=`/`EnvironmentFile=` 和多个 `ReadWritePaths=`；测试最初以严格 `ConfigParser` 读取这些 systemd list 项。修复为以 `strict=False` 检查结构，并对单值字段作值比较。unit 文件结构测试随后通过。
3. **Emulator 接管测试发现进程身份检查重构后的旧引用。** 启动等待仍引用已移除的 `process_alive` 成员。修复为每次等待、监控和发送信号时依据 AVD 名、运行用户及同一 SDK 路径重新确认目标 PID；最终重复启动和受控停止测试通过。
4. **测试断言误把 systemd 字段名当作字段值。** `Restart` 的解析值为 `on-failure`；测试曾要求解析值中包含完整 `Restart=` 字符串。修复为比较字段值，并检查 loopback 参数的真实来源 `scripts/run-adb-server.sh`。回归全部通过。
5. **安全扫描规则自匹配。** 首轮打包回归中，新增“不修改用户组”的规则扫描到了自身包含的 `usermod` 检测模式并报 FAIL。修复为扫描部署脚本时排除 `security-review.sh`；随后重新执行完整安全扫描与 41 项测试通过。
6. **`systemd-analyze verify` 被沙箱运行目录阻止。** 证据是上述明确错误 `/run/systemd/` 只读；没有修改系统目录或尝试 VM 验证。由仓库 unit 结构测试完成可执行的静态回归，实际加载验证列入真实 VM 待验收项。

## 部署包

运行 `bash scripts/package-p0-02-r1.sh` 会重跑完整测试、安全扫描和包内容检查，生成完整 tar.gz、tar 校验文件、安装说明和 ZIP。该脚本连续执行两次后，外部 `SHA256SUMS` 经 `diff -u` 完全一致；ZIP 完整性、内层校验和、tar.gz 内容检查均通过。最终 ZIP/tar SHA-256 与精确 GitHub commit 下载复验记录在 [`P0-02-R1_DEPLOYMENT_COMMANDS.md`](P0-02-R1_DEPLOYMENT_COMMANDS.md)。

## 未执行的真实环境验收

`qa-runner.service`、`qa-adb-server.service`、`qa-emulator.service`、Tailscale 证书、8443 HTTPS、Android API 36 设备、上传/安装/启动、截图、Logcat、录屏、Evidence ZIP，以及 Codex Cloud 到 Tailscale 的连通性都没有在真实 VM 执行。安装、升级和卸载脚本本轮仅执行语法/静态与辅助逻辑测试；运行它们会写入 VM `/etc`、`/opt`、`/var` 并启动服务，需进入之后获授权的部署阶段。

# P0-02 R1 部署命令与 GitHub 包复验

**状态：** `P0_02_R1_DEPLOYMENT_READY`
**包版本：** `0.1.1`
**部署包所在精确 GitHub commit：** `1834cae49be34798a3d61b84eb91b4298cb3ca61`
**该 commit 的分支：** `main`

## GitHub 精确 commit 下载复验

部署 ZIP 的精确下载地址：

<https://raw.githubusercontent.com/pan277942135/YuJian-Android-QA-Platform/1834cae49be34798a3d61b84eb91b4298cb3ca61/artifacts/p0-02-r1/qa-runner-deployment.zip>

| 文件 | SHA-256 |
|---|---|
| `qa-runner-deployment.zip` | `3d9b2140b524d43e8156288bc5ee8ccbe5da36dfe8ed507c661ec3777f1fcb71` |
| `qa-runner-0.1.1.tar.gz` | `25215145e90fbaa63765bcec1ee7c747bd22eaf6d70d17e25594c1e5c54afb14` |

验证证据：通过普通 HTTPS `curl` 从上面的完整 commit URL 重新下载 ZIP、tar.gz、tar 校验文件、安装说明和 `SHA256SUMS`；`sha256sum --check SHA256SUMS` 的 4 项均为 OK，tar 校验文件为 OK，`unzip -t` 的 4 个成员均为 OK，下载的 ZIP 与 tar.gz 均通过 `cmp -s` 和本地制品逐字节相同。整个过程使用正常 TLS 证书验证。

ZIP 包含完整 tar.gz、tar.gz SHA256 文件、包内 SHA256 清单和 `INSTALL.md`。仓库中的 `artifacts/p0-02-r1/SHA256SUMS` 另校验 ZIP、tar.gz、tar 校验文件和安装说明。

## 可在目标 GCP VM 执行的安装命令

在 VM 维护窗口通过控制台或已授权的管理通道执行。命令会从固定 commit 下载包，验证外层 ZIP 和内层文件，然后安装并先验证 API liveness，再最多等待 7 分 30 秒验证 Android 设备就绪：

```bash
set -Eeuo pipefail
WORK_DIR="$(mktemp -d /tmp/qa-runner-p0-02-r1.XXXXXX)"
cd "$WORK_DIR"

curl --fail --location --silent --show-error \
  'https://raw.githubusercontent.com/pan277942135/YuJian-Android-QA-Platform/1834cae49be34798a3d61b84eb91b4298cb3ca61/artifacts/p0-02-r1/qa-runner-deployment.zip' \
  --output qa-runner-deployment.zip
printf '%s  %s\n' \
  '3d9b2140b524d43e8156288bc5ee8ccbe5da36dfe8ed507c661ec3777f1fcb71' \
  'qa-runner-deployment.zip' | sha256sum --check -

unzip -t qa-runner-deployment.zip
unzip -q qa-runner-deployment.zip
sha256sum --check SHA256SUMS
tar -xzf qa-runner-0.1.1.tar.gz
cd "$WORK_DIR/qa-runner-0.1.1"

sudo bash scripts/install-gcp-runner.sh
sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh --health-only

ANDROID_READY=0
for attempt in {1..90}; do
  if sudo bash /opt/qa-runner/current/scripts/verify-gcp-runner.sh; then
    ANDROID_READY=1
    break
  fi
  sleep 5
done
if [[ "$ANDROID_READY" -ne 1 ]]; then
  sudo bash /opt/qa-runner/current/scripts/diagnose-gcp-runner.sh
  exit 1
fi
```

安装前置检查会验证现有 `/opt/android-sdk`、ADB/Emulator 二进制、`cggmumu` 的 AVD 文件所有权和 `/dev/kvm` 访问权；不创建 SDK/AVD、不更改用户组/设备权限/防火墙/ACL。若本地配置与现有 token、TLS 文件或 systemd unit 不一致，脚本会停止并保留既有内容。

## 尚待真实 VM 验收

当前没有在 GCP VM 执行上面的命令，也没有声称部署或 Cloud 到 VM 连通通过。授权部署后需记录 systemd 加载与服务状态、`100.67.72.66:8443` 的 TLS/认证、API 36 Emulator 发现、APK 上传/安装/启动、截图、Logcat、录屏和 Evidence ZIP 结果；同时确认访问只经过 Tailscale，公网 22/8443 未开放。完整验收证据另行补记，当前状态保持 `P0_02_R1_DEPLOYMENT_READY`。

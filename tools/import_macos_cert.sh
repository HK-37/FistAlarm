#!/usr/bin/env bash
# 把 GitHub Actions 密钥里的自签名代码签名证书导入临时钥匙串。
#
# 后续打包步骤通过 FISTALARM_CODESIGN_IDENTITY 指定证书名,PyInstaller 就会用它签名。
# 需要环境变量:
#   MACOS_CERT_P12_BASE64  证书 + 私钥的 p12 文件,base64 编码
#   MACOS_CERT_PASSWORD    p12 的导出密码
#   RUNNER_TEMP            由 GitHub Actions 提供
set -euo pipefail

: "${MACOS_CERT_P12_BASE64:?缺少 MACOS_CERT_P12_BASE64}"
: "${MACOS_CERT_PASSWORD:?缺少 MACOS_CERT_PASSWORD}"

work_dir="${RUNNER_TEMP:-/tmp}"
keychain="$work_dir/fistalarm-signing.keychain-db"
p12="$work_dir/fistalarm-cert.p12"
keychain_password="$(openssl rand -base64 24)"

printf '%s' "$MACOS_CERT_P12_BASE64" | openssl base64 -d -A > "$p12"
chmod 600 "$p12"

rm -f "$keychain"
security create-keychain -p "$keychain_password" "$keychain"
security set-keychain-settings -lut 21600 "$keychain"
security unlock-keychain -p "$keychain_password" "$keychain"
security import "$p12" -P "$MACOS_CERT_PASSWORD" -A -t cert -f pkcs12 -k "$keychain"
security set-key-partition-list \
    -S apple-tool:,apple:,codesign: -s -k "$keychain_password" "$keychain" > /dev/null

# 把临时钥匙串加入搜索列表(保留原有钥匙串),codesign 才能找到证书
existing="$(security list-keychains -d user | tr -d '"')"
security list-keychains -d user -s "$keychain" $existing

rm -f "$p12"
echo "签名证书已导入临时钥匙串：$keychain"

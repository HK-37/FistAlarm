"""macOS 代码签名配置。

CI 打包用自签名证书签名,让屏幕录制授权在升级后保留:macOS 的 TCC 按代码签名
的「指定要求」记录授权,ad-hoc 签名每次构建 cdhash 都变,系统会当成另一个应用。
用同一张固定证书签名后,指定要求变成「bundle id + 证书指纹」,跨版本不变。
本地没配证书时返回 None,PyInstaller 仍走 ad-hoc 签名。
"""
from __future__ import annotations

import os
from pathlib import Path

# 环境变量:签名证书的 Common Name。CI 里设置;本地不设。
IDENTITY_ENV = "FISTALARM_CODESIGN_IDENTITY"

# 用证书签名时需要的权限。自签名证书没有 Team ID,强化运行时(hardened runtime)
# 的库校验会拒绝加载包内 Python 动态库,必须关掉库校验。
ENTITLEMENTS_FILE = Path(__file__).resolve().parents[1] / "FistAlarm.entitlements"


def codesign_identity(environ: dict[str, str] | None = None) -> str | None:
    """返回签名证书名(Common Name);未配置返回 None(ad-hoc 签名)。"""
    source = os.environ if environ is None else environ
    value = (source.get(IDENTITY_ENV) or "").strip()
    return value or None


def entitlements_file(identity: str | None) -> str | None:
    """用证书签名时返回 entitlements 文件路径;ad-hoc 签名不需要。"""
    if not identity:
        return None
    return str(ENTITLEMENTS_FILE)

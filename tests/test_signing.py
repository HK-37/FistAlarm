"""macOS 代码签名配置的测试。

CI 用自签名证书签名,让屏幕录制授权跨版本保留;本地没配证书时仍走 ad-hoc 签名。
"""
from __future__ import annotations

import plistlib
from pathlib import Path

from fistalarm import signing


def test_identity_none_without_env() -> None:
    assert signing.codesign_identity({}) is None


def test_identity_from_env() -> None:
    assert (
        signing.codesign_identity({signing.IDENTITY_ENV: "FistAlarm Code Signing"})
        == "FistAlarm Code Signing"
    )


def test_identity_blank_is_none() -> None:
    assert signing.codesign_identity({signing.IDENTITY_ENV: "   "}) is None


def test_entitlements_none_for_adhoc() -> None:
    assert signing.entitlements_file(None) is None


def test_entitlements_path_when_signed() -> None:
    path = signing.entitlements_file("FistAlarm Code Signing")
    assert path == str(signing.ENTITLEMENTS_FILE)
    assert Path(path).is_file()


def test_entitlements_disable_library_validation() -> None:
    """自签名证书没有 Team ID,强化运行时会拦 Python 动态库,必须关掉库校验。"""
    with signing.ENTITLEMENTS_FILE.open("rb") as handle:
        data = plistlib.load(handle)
    assert data["com.apple.security.cs.disable-library-validation"] is True

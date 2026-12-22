"""检查并下载更新:问 GitHub「最新正式版是哪个」,和本地版本比较,再把新版 exe 下下来。

替换 exe 的动作不在这里(见 installer.py):Windows 上运行中的 exe 不能覆盖自己,
必须由新版 exe 另起一个进程,等旧进程退出后再换。

取最新版本走网页跳转而不是 GitHub API:
    GET https://github.com/<repo>/releases/latest
    → 302 跳到 .../releases/tag/v0.2.0   (有正式版)
    → 302 跳到 .../releases              (一个版本都没发过)
API 匿名调用按出口 IP 限每小时 60 次,公司网络出口 IP 是共用的,
实测早被用光(返回 rate limit exceeded);网页跳转不受这个限制。
预发布(Pre-release)版本不会被 GitHub 当成 latest,所以不会被提醒。

下载同理走 `releases/latest/download/<资产名>`,这个地址由 GitHub 直接跳转到
最新正式版的同名资产,不用知道 tag,也不受 API 限流。
"""
from __future__ import annotations

import os
import platform as platform_module
import re
import ssl
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable
from urllib.parse import unquote

from . import __version__

REPO = "HK-37/FistAlarm"
RELEASES_URL = f"https://github.com/{REPO}/releases"
LATEST_URL = f"{RELEASES_URL}/latest"

# Windows 的资产名(老版本客户端只认这个名字,不能改)。
ASSET_NAME = "FistAlarm.exe"
LATEST_ASSET_URL = f"{RELEASES_URL}/latest/download/{ASSET_NAME}"

# 真实安装包几十 MB;比这还小的一定不是安装包(比如 GitHub 的 404 页面)。
MIN_EXE_BYTES = 1 << 20


def asset_name(
    platform: str | None = None, machine: str | None = None
) -> str:
    """当前平台对应的发布资产名。

    Windows: FistAlarm.exe(与历史版本一致,不能改名)
    macOS:   FistAlarm-macOS-arm64.zip / FistAlarm-macOS-x64.zip(按 CPU 架构分)
    """
    plat = platform or sys.platform
    if plat == "darwin":
        arch = machine or platform_module.machine()
        if arch in ("arm64", "aarch64"):
            return "FistAlarm-macOS-arm64.zip"
        return "FistAlarm-macOS-x64.zip"
    return ASSET_NAME


def latest_asset_url(name: str | None = None) -> str:
    return f"{RELEASES_URL}/latest/download/{name or asset_name()}"

_TAG_RE = re.compile(r"/releases/tag/([^/?#]+)$")
_VERSION_RE = re.compile(r"v?(\d+(?:\.\d+)*)")


class UpdateError(Exception):
    """下载/校验失败。消息会原样显示给用户,所以要写得能看懂。"""


@dataclass
class CheckResult:
    """一次检查的结果。

    status:
        "update"  有比本地新的正式版,url 指向它的下载页
        "latest"  本地已是最新(或线上还没有任何发布)
        "error"   检查失败(断网、超时等),error 里是原因
    """

    status: str
    latest: str | None = None
    url: str = RELEASES_URL
    error: str | None = None


def parse_version(text: str | None) -> tuple[int, ...] | None:
    """"v0.1.10" → (0, 1, 10)。认不出(含 -beta 等后缀)返回 None。"""
    if not text:
        return None
    m = _VERSION_RE.fullmatch(text.strip())
    if not m:
        return None
    return tuple(int(part) for part in m.group(1).split("."))


def tag_from_location(location: str | None) -> str | None:
    """从跳转地址里取 tag;跳到的不是某个 tag(还没发过版)返回 None。"""
    if not location:
        return None
    m = _TAG_RE.search(location)
    return unquote(m.group(1)) if m else None


def _padded(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """补零到等长,让 0.2 和 0.2.0 相等(元组直接比较时 (0,2) < (0,2,0))。"""
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)), b + (0,) * (n - len(b))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随跳转:我们要的就是跳转地址本身。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


# macOS 系统自带的根证书文件(由系统持续更新)。
SYSTEM_CA_BUNDLE = "/etc/ssl/cert.pem"


def choose_ca_fallback(
    default_cafile: str | None,
    default_capath: str | None,
    *,
    exists: Callable[[str], bool] = os.path.exists,
) -> str | None:
    """默认根证书路径不可用时,挑一个备用证书文件;返回 None 表示不用回退。

    实际踩过:v0.7.1 的 Apple Silicon 包由 GitHub Actions 用 python.org 官方版
    Python 打包,它的 OpenSSL 被编译成去 /Library/Frameworks/Python.framework/.../
    etc/openssl/cert.pem 找根证书。构建机上有这个文件,用户机器上没有,
    所有 HTTPS 请求都报 CERTIFICATE_VERIFY_FAILED。这时退回系统自带的
    /etc/ssl/cert.pem。Windows 上用系统证书库,paths 里没有 cafile/capath,
    系统也没有 /etc/ssl/cert.pem,自然不回退。
    """
    if default_cafile and exists(default_cafile):
        return None
    if default_capath and exists(default_capath):
        return None
    if exists(SYSTEM_CA_BUNDLE):
        return SYSTEM_CA_BUNDLE
    return None


def build_ssl_context() -> ssl.SSLContext:
    """HTTPS 请求用的证书上下文:默认根证书不可用时退回系统证书。"""
    context = ssl.create_default_context()
    paths = ssl.get_default_verify_paths()
    fallback = choose_ca_fallback(paths.cafile, paths.capath)
    if fallback is not None:
        context.load_verify_locations(cafile=fallback)
    return context


def _https_opener() -> urllib.request.OpenerDirector:
    """不跟随跳转、带上正确证书上下文的 opener。"""
    return urllib.request.build_opener(
        _NoRedirect,
        urllib.request.HTTPSHandler(context=build_ssl_context()),
    )


def fetch_latest_location(timeout: float = 10.0) -> str:
    """请求 releases/latest,返回 GitHub 给的跳转地址。网络问题直接抛异常。"""
    opener = _https_opener()
    req = urllib.request.Request(
        LATEST_URL, method="HEAD", headers={"User-Agent": f"FistAlarm/{__version__}"}
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            # 没有跳转(GitHub 改了行为),退化为返回最终地址
            return resp.geturl()
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302, 303, 307, 308):
            location = exc.headers.get("Location")
            if location:
                return location
        raise


def asset_url_for(tag: str, name: str | None = None) -> str:
    """某个版本里本平台安装包的下载地址(按 tag 定位,不受 latest 变动影响)。"""
    return f"{RELEASES_URL}/download/{tag}/{name or asset_name()}"


def asset_exists(url: str, timeout: float = 10.0) -> bool:
    """HEAD 一下安装包地址:跳转到下载服务器 = 存在,404 = 不存在。

    其它网络异常一律当作存在(fail open):这里只是防「某个平台晚发」的保险,
    不能因为一次网络抖动把真实的更新藏起来;真下载时还有文件头校验兜底。
    """
    opener = _https_opener()
    req = urllib.request.Request(
        url, method="HEAD", headers={"User-Agent": f"FistAlarm/{__version__}"}
    )
    try:
        with opener.open(req, timeout=timeout):
            return True
    except urllib.error.HTTPError as exc:
        return exc.code != 404
    except Exception:
        return True


def check_for_update(
    current: str = __version__,
    fetch: Callable[[], str] = fetch_latest_location,
    asset_check: Callable[[str], bool] | None = None,
) -> CheckResult:
    """比较线上最新正式版与本地版本。任何网络异常都归为 status="error"。

    线上更新时还要确认新版本里有**本平台**的安装包;没有(某个平台晚发)就当作
    已是最新——否则用户会看到一个永远下载失败的更新提示。
    """
    try:
        location = fetch()
    except Exception as exc:  # 断网/超时/证书等,统一当"检查失败"
        return CheckResult("error", error=str(exc) or exc.__class__.__name__)

    tag = tag_from_location(location)
    if tag is None:
        return CheckResult("latest")

    remote, local = parse_version(tag), parse_version(current)
    if remote is None or local is None:
        return CheckResult("error", error=f"无法识别的版本号：{tag}")

    remote, local = _padded(remote, local)
    if remote > local:
        check = asset_check or asset_exists
        if not check(asset_url_for(tag)):
            return CheckResult("latest", latest=tag)
        return CheckResult("update", latest=tag, url=location)
    return CheckResult("latest", latest=tag)


# ------------------------------ 下载 ------------------------------

def _open_stream(url: str, timeout: float) -> BinaryIO:
    """打开一个可读的字节流。单独拿出来,测试里换成 BytesIO。"""
    req = urllib.request.Request(
        url, method="GET", headers={"User-Agent": f"FistAlarm/{__version__}"}
    )
    return urllib.request.urlopen(req, timeout=timeout, context=build_ssl_context())


def looks_like_exe(head: bytes, size: int) -> bool:
    """MZ 头 + 大小够大,才算拿到的是 Windows 安装包。

    没有签名,校验不了内容;这里只挡"下载到的是错误页/半截文件"这类事故。
    """
    return head[:2] == b"MZ" and size >= MIN_EXE_BYTES


def looks_like_installer(head: bytes, size: int, name: str) -> bool:
    """按资产类型校验下载到的文件:Windows 是 PE(exe),macOS 是 zip。"""
    if size < MIN_EXE_BYTES:
        return False
    if name.lower().endswith(".zip"):
        return head[:4] == b"PK\x03\x04"
    return head[:2] == b"MZ"


def download_update(
    dest_dir: Path,
    *,
    asset: str | None = None,
    open_stream: Callable[[str, float], BinaryIO] | None = None,
    timeout: float = 120.0,
    chunk_size: int = 1 << 16,
) -> Path:
    """把最新正式版的安装包下载到 dest_dir,返回文件路径。失败抛 UpdateError。

    先写 `<名字>.part`,校验通过再改名——中途断网/被掐断不会留下一个
    "看起来像安装包"的半成品。
    """
    opener = open_stream or _open_stream
    name = asset or asset_name()
    url = latest_asset_url(name)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / name
    part = dest.with_name(dest.name + ".part")

    head = b""
    total = 0
    try:
        with opener(url, timeout) as resp, part.open("wb") as out:
            while chunk := resp.read(chunk_size):
                if len(head) < 4:
                    head += chunk[: 4 - len(head)]
                out.write(chunk)
                total += len(chunk)
    except Exception as exc:
        part.unlink(missing_ok=True)
        raise UpdateError(str(exc) or exc.__class__.__name__) from exc

    if not looks_like_installer(head, total, name):
        part.unlink(missing_ok=True)
        raise UpdateError("下载到的不是有效的安装包")

    part.replace(dest)
    return dest


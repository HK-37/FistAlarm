#!/usr/bin/env python3
"""提交/推送/合并前的敏感内容检查(Claude Code PreToolUse hook)。

为什么挂在钩子上:规范写在 CLAUDE.md 里靠人记,漏一次就可能把本机路径、
令牌、公司信息推进公开仓库——而 git 历史一旦推上去就删不干净。钩子是确定性的:
每次 Bash 调 git commit / git push / git merge 之前都会跑。

检查什么:
    1. 本次要写进历史的**新增行**(只看 + 行,不翻旧账)
    2. 要提交的文件名(日志、运行数据、密钥文件这类根本不该进仓库)

命中就 exit 2 拦住这次命令,把位置和类别告诉 AI/人;改完再提交即可。
确认是误报时,在命令前加 `FISTALARM_SKIP_SENSITIVE_CHECK=1` 放行。

仓库内的源文件就在 `tools/claude-hooks/`;装到本机 `.claude/hooks/` 运行
`python tools/claude-hooks/install.py`。改完这里记得重跑一次安装。

设计约束(和项目其他钩子一致):
    - 零依赖、快:纯正则,不联网,不读大文件
    - 误报要能一键绕过,不能把人卡死
    - 只查「本次新增」,老内容不追责
"""
from __future__ import annotations

import getpass
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass

ROOT = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
SKIP_ENV = "FISTALARM_SKIP_SENSITIVE_CHECK"
MAX_DIFF_BYTES = 2 * 1024 * 1024  # 超过 2MB 的 diff 只看文件名,不逐行扫

# 每次 commit / push / merge 都要过一遍。
# 允许 `git -c user.name=x commit` 这种带配置参数的形式(-c 后跟一个值)。
_COMMAND_RE = re.compile(
    r"(?:^|[;&|]\s*|\s)git\s+(?:-\S+\s+(?:\S+\s+)?)*?(commit|push|merge)\b"
)


@dataclass
class Finding:
    category: str
    where: str
    preview: str

    def render(self) -> str:
        return f"  - {self.where} [{self.category}] {self.preview}"


def _username_variants() -> set[str]:
    """本机用户名。命中本机用户名通常意味着整条路径会被公开。"""
    names = set()
    for candidate in (os.environ.get("USERNAME"), os.environ.get("USER"), getpass.getuser()):
        if candidate and len(candidate) >= 3:
            names.add(candidate)
    return names


def _patterns() -> list[tuple[str, re.Pattern[str], bool]]:
    """(类别, 正则, 是否隐去命中内容)。

    隐去只对"值本身就是秘密"的类别做;路径和公司信息要原样显示,
    否则人找不到该改哪儿。
    """
    patterns: list[tuple[str, re.Pattern[str], bool]] = [
        ("本机绝对路径", re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"']+"), False),
        ("本机绝对路径", re.compile(r"/[A-Za-z]/Users/[^/\s\"']+"), False),
        ("本机绝对路径", re.compile(r"/(?:home|Users)/[^/\s\"']+"), False),
        ("GitHub 令牌", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), True),
        ("API 密钥", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), True),
        ("API 密钥", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), True),
        ("私钥", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), True),
        ("疑似口令", re.compile(r"(?i)\b(?:password|passwd|pwd|secret|token|api[_-]?key)\b\s*[:=]\s*[\"'][^\"']{6,}[\"']"), True),
        ("公司信息", re.compile(r"(?i)@example\.com|\.example\.com|internal-platform"), False),
        ("内网地址", re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"), False),
    ]
    for name in _username_variants():
        patterns.append(("本机用户名", re.compile(rf"(?i)\b{re.escape(name)}\b"), False))
    return patterns


# 这些文件/目录不该进公开仓库(运行时数据、打包产物、密钥)
# 注意:不拦图片/视频扩展名——仓库里的 fistalarm/ui/assets/fist.png 是正常资源
_FORBIDDEN_DIR_RE = re.compile(r"(?i)(?:^|/)(?:shots|media|dist|build)/")
_FORBIDDEN_FILE_RE = re.compile(
    r"(?i)(?:^|/)(?:.*\.log|alarms\.json|\.env(?:\..*)?|"
    r".*\.(?:pem|key|pfx|p12)|id_rsa|credentials(?:\.json)?)$"
)


def _redact(line: str, match: re.Match[str]) -> str:
    """把命中片段换成占位符,避免日志/对话里二次泄露。"""
    start, end = match.span()
    return line[:start] + "<已隐去>" + line[end:]


def scan_line(category: str, line: str, match: re.Match[str], where: str, redact: bool) -> Finding:
    preview = _redact(line, match) if redact else line.strip()
    return Finding(category, where, preview[:220])


def scan_diff(diff_text: str) -> list[Finding]:
    """只扫新增行。where 形如 `path:行号`。"""
    findings: list[Finding] = []
    patterns = _patterns()
    current_file = "<未知文件>"
    lineno = 0
    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            current_file = raw[4:].strip()
            if current_file.startswith("b/"):
                current_file = current_file[2:]
            continue
        if raw.startswith("@@"):
            head = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", raw)
            if head:
                lineno = int(head.group(1))
            continue
        if raw.startswith("+"):
            added = raw[1:]
            where = f"{current_file}:{lineno}"
            for category, pattern, redact in patterns:
                for match in pattern.finditer(added):
                    findings.append(scan_line(category, added, match, where, redact))
            lineno += 1
        elif not raw.startswith(("-", "\\")):
            lineno += 1
    return findings


def scan_paths(paths: list[str]) -> list[Finding]:
    """检查这次要提交的文件名。"""
    findings = []
    for path in paths:
        if _FORBIDDEN_DIR_RE.search(path) or _FORBIDDEN_FILE_RE.search(path):
            findings.append(Finding("不该入库的文件", path, "运行数据/打包产物/密钥文件不应提交"))
    return findings


def needs_check(command: str) -> bool:
    """只有 git commit / push / merge 需要拦;其他命令放行。"""
    return bool(_COMMAND_RE.search(command))


def _git(*args: str) -> str:
    """跑一条 git 命令。输出一律按 UTF-8 解码——Windows 上 Python 默认用 GBK,
    遇到中文 diff 会直接抛 UnicodeDecodeError(实测踩到过)。"""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except Exception:
        return ""
    return (proc.stdout or "") if proc.returncode == 0 else ""


def _diff_for(kind: str, command: str) -> str:
    """取这次操作真正会带进历史的 diff。"""
    if kind == "commit":
        if re.search(r"\s-(?:a|am|all)\b|--all\b", command):
            return _git("diff", "HEAD")
        return _git("diff", "--cached")
    if kind == "push":
        diff = _git("diff", "@{u}..HEAD")
        if diff or _git("rev-parse", "--verify", "@{u}"):
            return diff
        # 新分支还没设上游:退回到和远端默认分支比
        return _git("diff", "origin/master..HEAD") or _git("diff", "origin/main..HEAD")
    if kind == "merge":
        merged = _git("diff", "--cached")
        if merged:
            return merged
        return _git("diff", "HEAD...MERGE_HEAD")
    return ""


def _names_for(kind: str, command: str) -> list[str]:
    if kind == "commit":
        args = ("diff", "--name-only", "HEAD") if re.search(r"\s-(?:a|am|all)\b|--all\b", command) else ("diff", "--name-only", "--cached")
        return [p for p in _git(*args).splitlines() if p.strip()]
    if kind == "push":
        names = _git("diff", "--name-only", "@{u}..HEAD")
        return [p for p in names.splitlines() if p.strip()]
    return []


def collect_findings(command: str) -> list[Finding]:
    match = _COMMAND_RE.search(command)
    if not match:
        return []
    kind = match.group(1)
    diff = _diff_for(kind, command) or ""
    findings: list[Finding] = []
    if len(diff.encode("utf-8", "ignore")) <= MAX_DIFF_BYTES:
        findings.extend(scan_diff(diff))
    findings.extend(scan_paths(_names_for(kind, command)))
    return findings


def _block(findings: list[Finding]) -> int:
    lines = [
        f"[敏感内容检查] {len(findings)} 处内容会随本次操作公开,已拦截:",
    ]
    lines.extend(f.render() for f in findings)
    lines.extend(
        [
            "",
            "处理:换成占位符、移到 %APPDATA%/.claude 这类本地位置,或加进 .gitignore。",
            f"确认是误报:在命令前加 {SKIP_ENV}=1 重试。",
        ]
    )
    print("\n".join(lines), file=sys.stderr)
    return 2


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if os.environ.get(SKIP_ENV):
        return 0

    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0

    if payload.get("tool_name") != "Bash":
        return 0
    command = str((payload.get("tool_input") or {}).get("command") or "")
    if not needs_check(command):
        return 0

    findings = collect_findings(command)
    if not findings:
        return 0

    # 同一行同一类别只报一次,避免一个文件刷屏
    seen: set[tuple[str, str, str]] = set()
    unique = []
    for finding in findings:
        key = (finding.category, finding.where, finding.preview)
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return _block(unique[:30])


if __name__ == "__main__":
    raise SystemExit(main())

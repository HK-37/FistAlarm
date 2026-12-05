#!/usr/bin/env python3
"""把敏感内容检查钩子安装到本机 `.claude/`。

用法:
    python tools/claude-hooks/install.py

为什么有这个脚本:`.claude/` 不随仓库分发(里面还有个人权限和 skills),
但钩子本身应该可恢复——旧机器拿不到时,新机器跑这一条命令就能装回来。

做什么:
    1. 复制 sensitive_check.py 和它的单测到 .claude/hooks/
    2. 在 .claude/settings.json 的 PreToolUse 里补上钩子(已存在则跳过)
    3. settings.json 不存在时,按 settings.example.json 建一份最小配置

幂等:重复运行不会重复添加;只动 PreToolUse 这一段,其他设置原样保留。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = Path(__file__).resolve().parent
HOOK_DIR = ROOT / ".claude" / "hooks"
SETTINGS = ROOT / ".claude" / "settings.json"
EXAMPLE = SRC / "settings.example.json"
COMMAND = 'python "$CLAUDE_PROJECT_DIR/.claude/hooks/sensitive_check.py"'

FILES = ["sensitive_check.py", "test_sensitive_check.py"]


def copy_files() -> list[str]:
    HOOK_DIR.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        shutil.copy2(SRC / name, HOOK_DIR / name)
    return list(FILES)


def load_settings() -> dict:
    if SETTINGS.exists():
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def has_hook(settings: dict) -> bool:
    """已经挂过就不再重复挂(幂等)。"""
    for group in settings.get("hooks", {}).get("PreToolUse", []):
        for hook in group.get("hooks", []):
            if "sensitive_check.py" in str(hook.get("command", "")):
                return True
    return False


def add_hook(settings: dict) -> bool:
    if has_hook(settings):
        return False
    pre = settings.setdefault("hooks", {}).setdefault("PreToolUse", [])
    pre.append(
        {
            "matcher": "Bash",
            "hooks": [
                {
                    "command": COMMAND,
                    "type": "command",
                    "timeout": 30,
                    "statusMessage": "检查本次提交/推送的敏感内容…",
                }
            ],
        }
    )
    return True


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    copied = copy_files()
    settings = load_settings()
    changed = add_hook(settings)
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    if changed or not SETTINGS.exists():
        SETTINGS.write_text(
            json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    print(f"已安装:{', '.join(copied)} → {HOOK_DIR.relative_to(ROOT)}")
    print(
        "钩子挂载:已更新 .claude/settings.json"
        if changed
        else "钩子挂载:已存在,未重复添加"
    )
    print("提示:已经开着的会话需要打开一次 /hooks 或重启,才会加载新钩子。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

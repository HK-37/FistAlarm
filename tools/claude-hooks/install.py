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
    4. sensitive-rules.json 不存在时建个空模板(公司域名等私有规则写这里)

为什么规则要单独一个文件:仓库是公开的,规则里要匹配的字串(公司域名、
内部系统名)本身就是秘密,写进 sensitive_check.py 等于直接公开。这个文件
落在 .claude/ 下,已被 .gitignore 排除。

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
RULES = ROOT / ".claude" / "sensitive-rules.json"
EXAMPLE = SRC / "settings.example.json"
COMMAND = 'python "$CLAUDE_PROJECT_DIR/.claude/hooks/sensitive_check.py"'
# 同一份 settings 也可能被 CLI(Bash)和 IDE 扩展(PowerShell)共用,两个都要挂
MATCHER = "Bash|PowerShell"

FILES = ["sensitive_check.py", "test_sensitive_check.py"]

# 空模板:只有格式说明,不含任何真实公司信息(本文件随仓库公开)
RULES_TEMPLATE = {
    "_说明": (
        "本机私有规则,不进仓库。每条形如 "
        '{"category": "公司信息", "regex": "@example\\\\.com", "redact": false}'
    ),
    "patterns": [],
}


def copy_files() -> list[str]:
    HOOK_DIR.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        shutil.copy2(SRC / name, HOOK_DIR / name)
    return list(FILES)


def load_settings() -> dict:
    if SETTINGS.exists():
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def _mounted_groups(settings: dict) -> list[dict]:
    return [
        group
        for group in settings.get("hooks", {}).get("PreToolUse", [])
        if any("sensitive_check.py" in str(h.get("command", "")) for h in group.get("hooks", []))
    ]


def add_hook(settings: dict) -> bool:
    """挂上钩子;已挂过就只纠正 matcher,不重复添加。返回设置是否被改动。"""
    groups = _mounted_groups(settings)
    if groups:
        changed = False
        for group in groups:
            if group.get("matcher") != MATCHER:
                group["matcher"] = MATCHER
                changed = True
        return changed
    pre = settings.setdefault("hooks", {}).setdefault("PreToolUse", [])
    pre.append(
        {
            "matcher": MATCHER,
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


def ensure_rules_file() -> bool:
    """私有规则文件缺失时建个空模板;已存在就原样留着,不覆盖用户写的规则。"""
    if RULES.exists():
        return False
    RULES.parent.mkdir(parents=True, exist_ok=True)
    RULES.write_text(
        json.dumps(RULES_TEMPLATE, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return True


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    copied = copy_files()
    had_settings = SETTINGS.exists()
    settings = load_settings()
    changed = add_hook(settings)
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    if changed or not had_settings:
        SETTINGS.write_text(
            json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    created_rules = ensure_rules_file()

    print(f"已安装:{', '.join(copied)} → {HOOK_DIR.relative_to(ROOT)}")
    if not had_settings:
        mount = "钩子挂载:已新建 .claude/settings.json"
    elif changed:
        mount = "钩子挂载:已更新 .claude/settings.json"
    else:
        mount = "钩子挂载:已存在,未改动"
    print(mount)
    print(
        "私有规则:已建空模板 .claude/sensitive-rules.json(公司域名等写这里,不进仓库)"
        if created_rules
        else "私有规则:已存在,未改动"
    )
    print("提示:已经开着的会话需要打开一次 /hooks 或重启,才会加载新钩子。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

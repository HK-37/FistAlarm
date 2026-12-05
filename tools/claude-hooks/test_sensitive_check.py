"""sensitive_check 纯函数的单测(本地文件,.claude 不随仓库分发)。

运行:python -m pytest .claude/hooks/test_sensitive_check.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sensitive_check as sc  # noqa: E402


# ------------------------------ 命令识别 ------------------------------


def test_needs_check_matches_commit_push_merge() -> None:
    assert sc.needs_check("git commit -m 'x'")
    assert sc.needs_check("cd repo && git push origin master")
    assert sc.needs_check("git -c user.name=x commit")
    assert sc.needs_check("git merge --no-ff feature")


def test_needs_check_ignores_other_git_commands() -> None:
    assert not sc.needs_check("git status")
    assert not sc.needs_check("git log --oneline")
    assert not sc.needs_check("ls")


# ------------------------------ diff 扫描 ------------------------------


def _diff(path: str, added: list[str], removed: list[str] | None = None) -> str:
    lines = [f"diff --git a/{path} b/{path}", "index 111..222 100644", f"--- a/{path}", f"+++ b/{path}",
             f"@@ -1,2 +1,{len(added)} @@"]
    for item in removed or []:
        lines.append("-" + item)
    lines.extend("+" + item for item in added)
    return "\n".join(lines)


def test_flags_windows_user_path() -> None:
    diff = _diff("notes.md", ["截图在 C:\\Users\\alice\\Pictures\\a.png 里"])
    findings = sc.scan_diff(diff)
    assert any(f.category == "本机绝对路径" for f in findings)


def test_flags_github_token_and_redacts_it() -> None:
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    findings = sc.scan_diff(_diff("config.py", [f"TOKEN = '{token}'"]))
    assert any(f.category == "GitHub 令牌" for f in findings)
    rendered = " ".join(f.render() for f in findings)
    assert token not in rendered, "命中内容必须在提示里隐去"
    assert "<已隐去>" in rendered


def test_flags_company_info_and_internal_ip() -> None:
    findings = sc.scan_diff(
        _diff("a.md", ["联系 zhang@example.com", "内网 10.20.30.40"])
    )
    cats = {f.category for f in findings}
    assert "公司信息" in cats
    assert "内网地址" in cats


def test_flags_private_key_header() -> None:
    findings = sc.scan_diff(_diff("id.txt", ["-----BEGIN RSA PRIVATE KEY-----"]))
    assert any(f.category == "私钥" for f in findings)


def test_ignores_removed_lines_and_old_context() -> None:
    """只查这次新加的行——老代码里的东西不该被翻旧账。"""
    diff = _diff(
        "a.md",
        ["新增的普通说明"],
        ["旧的 C:\\Users\\alice\\secret.txt"],
    )
    assert sc.scan_diff(diff) == []


def test_reports_file_and_line_number() -> None:
    diff = _diff("docs/x.md", ["第一行", "第二行有 token ghp_" + "A" * 30])
    findings = sc.scan_diff(diff)
    assert findings and findings[0].where == "docs/x.md:2"


# ------------------------------ 文件名扫描 ------------------------------


def test_scan_paths_flags_runtime_and_secret_files() -> None:
    cats = {f.category for f in sc.scan_paths(
        ["player.log", "alarms.json", ".env", "certs/server.pem", "dist/FistAlarm.exe"]
    )}
    assert cats == {"不该入库的文件"}


def test_scan_paths_allows_normal_repo_files() -> None:
    assert sc.scan_paths(
        ["README.md", "fistalarm/ui/assets/fist.png", "tests/test_plan.py"]
    ) == []


# ------------------------------ 端到端(不联网、不碰仓库) ------------------------------


def test_collect_findings_on_non_git_command_is_empty() -> None:
    assert sc.collect_findings("ls -la") == []


def test_skip_env_short_circuits(monkeypatch) -> None:
    """确认是误报时,环境变量能一键放行。"""
    import io

    monkeypatch.setenv(sc.SKIP_ENV, "1")
    monkeypatch.setattr(
        sys, "stdin",
        io.StringIO('{"tool_name":"Bash","tool_input":{"command":"git commit"}}'),
    )
    assert sc.main() == 0

#!/usr/bin/env python3
"""Validate PR title and Markdown body hygiene before opening a Pull Request."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

CONVENTIONAL_TITLE_RE = re.compile(
    r"^(?:feat|fix|refactor|docs|chore|test|perf|build|ci)"
    r"(?:\([a-z0-9]+(?:-[a-z0-9]+)*(?:,[a-z0-9]+(?:-[a-z0-9]+)*)*\))?[!:][ ：]?\S",
    re.UNICODE,
)

LOCAL_PATH_PATTERNS = [
    (re.compile(r"file:///[^\s)\"']+"), "包含 file:// 本地文件协议链接"),
    (re.compile(r"(?<![A-Za-z0-9_])/(?:Users|home)/[A-Za-z0-9._-]+/[^\s)\"'`]+"), "包含本机绝对路径 (/Users/... 或 /home/...)"),
    (re.compile(r"\b[A-Za-z]:\\Users\\[^\s)\"'`]+"), "包含 Windows 本机绝对路径"),
]

SECRET_PATTERNS = [
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "疑似 GitHub Token"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "疑似 AWS Access Key ID"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "疑似 API Secret Key"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b"), "疑似 Slack/Bot Token"),
    (re.compile(r"(?:postgres|postgresql|mysql|mongodb(?:\+srv)?)://[^/\s:@]+:[^@\s<>{}]+@"), "疑似带明文口令的数据库连接串"),
]

AI_ATTRIBUTION_PATTERNS = [
    (re.compile(r"Co-Authored-By:\s*.*(?:Claude|Anthropic|Gemini|OpenAI|Copilot|Codex|Cursor)", re.I), "包含 AI Co-Authored-By 署名"),
    (re.compile(r"Generated (?:with|by) (?:Claude|Claude Code|Gemini|Codex|Copilot|Cursor)", re.I), "包含 Generated with AI 模板签名"),
    (re.compile(r"🤖\s*Generated with", re.I), "包含机器人生成签名"),
]


def check_repo_title_script(repo_dir: Path, title: str) -> list[str]:
    errors: list[str] = []
    title_script = repo_dir / "scripts/ci/check-pr-title.mjs"
    if title_script.is_file():
        env = dict(os.environ)
        env["PR_TITLE"] = title
        proc = subprocess.run(
            ["node", str(title_script)],
            cwd=str(repo_dir),
            env=env,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            errors.append(f"仓库 scripts/ci/check-pr-title.mjs 校验未通过:\n{detail}")
    return errors


def validate(title: str, body: str, repo_dir: Path | None) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    clean_title = title.strip()
    if not clean_title:
        errors.append("PR 标题为空")
    elif "\n" in clean_title or "\r" in clean_title:
        errors.append("PR 标题不能包含换行")
    elif clean_title.endswith(("。", ".")):
        warnings.append("PR 标题末尾建议去掉句号")

    if clean_title and not CONVENTIONAL_TITLE_RE.match(clean_title):
        errors.append(
            f"PR 标题不符合 `<type>(<scope>): <摘要>` 约定: {clean_title!r}"
        )

    if repo_dir is not None and clean_title:
        errors.extend(check_repo_title_script(repo_dir, clean_title))

    combined = f"{clean_title}\n{body}"

    for regex, reason in LOCAL_PATH_PATTERNS:
        match = regex.search(combined)
        if match:
            errors.append(f"{reason}: {match.group(0)}")

    for regex, reason in SECRET_PATTERNS:
        match = regex.search(combined)
        if match:
            errors.append(f"{reason}: {match.group(0)[:24]}...")

    for regex, reason in AI_ATTRIBUTION_PATTERNS:
        match = regex.search(combined)
        if match:
            errors.append(f"{reason}: {match.group(0)}")

    if not body.strip():
        errors.append("PR 正文为空")
    else:
        if not re.search(r"^##+\s*(?:验证|验证与证据|测试|Verification|Testing)", body, re.M | re.I):
            errors.append("PR 正文缺少「## 验证」或「## Verification」章节")
        if not re.search(r"^##+\s*(?:背景|意图|做了什么|变更|Summary|Background|What Changed)", body, re.M | re.I):
            warnings.append("PR 正文建议包含「## 背景与意图」和「## 做了什么」章节")

    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="Check PR title and body hygiene.")
    parser.add_argument("--title", required=True, help="PR title string")
    parser.add_argument("--body", required=True, help="Path to Markdown file containing PR body")
    parser.add_argument("--repo", default=None, help="Optional target git repository path")
    args = parser.parse_args()

    body_path = Path(args.body)
    if not body_path.is_file():
        print(f"[check-pr-hygiene] 错误: 找不到正文文件 {body_path}", file=sys.stderr)
        return 2

    body_text = body_path.read_text(encoding="utf-8")
    repo_dir = Path(args.repo).resolve() if args.repo else None

    errors, warnings = validate(args.title, body_text, repo_dir)
    for warn in warnings:
        print(f"[check-pr-hygiene] 提示: {warn}", file=sys.stderr)

    if errors:
        for err in errors:
            print(f"[check-pr-hygiene] 拦截: {err}", file=sys.stderr)
        return 1

    print("[check-pr-hygiene] 通过: 标题、净变更结构、脱敏与路径检查均无问题")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

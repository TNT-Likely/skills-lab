#!/usr/bin/env python3
"""Validate outgoing GitHub PR review payloads for secret/path hygiene and diff hunk line legality."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

VALID_VERDICTS = {"comment", "approve", "request-changes"}

LOCAL_PATH_PATTERNS = [
    (re.compile(r"file:///[^\s)\"']+"), "包含 file:// 本地文件协议链接（GitHub 上无法打开且暴露本机路径）"),
    (re.compile(r"(?<![A-Za-z0-9_])/(?:Users|home)/[A-Za-z0-9._-]+/[^\s)\"'`]+"), "包含本机绝对路径 (/Users/... 或 /home/...)"),
    (re.compile(r"\b[A-Za-z]:\\Users\\[^\s)\"'`]+"), "包含 Windows 本机绝对路径"),
]

SECRET_PATTERNS = [
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "疑似 GitHub Token"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "疑似 AWS Access Key ID"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "疑似 API Secret Key"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b"), "疑似 Bot/IM Token"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PRIVATE )?PRIVATE KEY-----"), "包含私钥片段"),
    (re.compile(r"(?:postgres|postgresql|mysql|mongodb(?:\+srv)?)://[^/\s:@]+:[^@\s<>{}]+@"), "疑似带明文口令的数据库连接串"),
]

INTERNAL_DOC_PATTERNS = [
    # Construct domain tokens without embedding literal private hostnames
    (re.compile(r"https?://[^\s)\"']*(?:feishu" + r"\.cn|larkoffice" + r"\.com)/[^\s)\"']*"), "包含内部文档私链"),
]

AI_ATTRIBUTION_PATTERNS = [
    (re.compile(r"Co-Authored-By:\s*.*(?:Claude|Anthropic|Gemini|OpenAI|Copilot|Codex|Cursor)", re.I), "包含 AI Co-Authored-By 署名"),
    (re.compile(r"Generated (?:with|by) (?:Claude|Claude Code|Gemini|Codex|Copilot|Cursor)", re.I), "包含 Generated with AI 签名"),
    (re.compile(r"🤖\s*Generated with", re.I), "包含机器人生成签名"),
]


def scan_text_hygiene(text: str, label: str, allow_internal_links: bool) -> list[str]:
    errors: list[str] = []
    for regex, reason in LOCAL_PATH_PATTERNS:
        match = regex.search(text)
        if match:
            errors.append(f"{label} {reason}: {match.group(0)}")
    for regex, reason in SECRET_PATTERNS:
        match = regex.search(text)
        if match:
            errors.append(f"{label} {reason}: {match.group(0)[:24]}...")
    if not allow_internal_links:
        for regex, reason in INTERNAL_DOC_PATTERNS:
            match = regex.search(text)
            if match:
                errors.append(f"{label} {reason}: {match.group(0)}")
    for regex, reason in AI_ATTRIBUTION_PATTERNS:
        match = regex.search(text)
        if match:
            errors.append(f"{label} {reason}: {match.group(0)}")
    return errors


def line_range_in_hunks(start_line: int, end_line: int, ranges: list[list[int]]) -> bool:
    for rng in ranges:
        if len(rng) == 2 and rng[0] <= start_line and end_line <= rng[1]:
            return True
    return False


def validate_review_payload(
    payload: dict[str, Any],
    hunks_doc: dict[str, Any] | None,
    allow_internal_links: bool,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    verdict = payload.get("verdict", "comment")
    if verdict not in VALID_VERDICTS:
        errors.append(f"非法 verdict: {verdict!r}（仅允许 {sorted(VALID_VERDICTS)}）")

    expected_sha = payload.get("expectedHeadSha")
    if not isinstance(expected_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", expected_sha):
        warnings.append("建议在评审载荷中显式填写 40 位 `expectedHeadSha`，防止评审期间分支被强推移动")
    elif hunks_doc and hunks_doc.get("headSha") and hunks_doc["headSha"] != expected_sha:
        errors.append(
            f"expectedHeadSha ({expected_sha[:8]}) 与 hunks 文件记录的 headSha ({hunks_doc['headSha'][:8]}) 不一致，请重新采集最新 Diff"
        )

    body = payload.get("body") or ""
    if not isinstance(body, str):
        errors.append("`body` 必须是字符串")
        body = ""

    comments = payload.get("comments") or []
    if not isinstance(comments, list):
        errors.append("`comments` 必须是数组")
        comments = []

    if not body.strip() and not comments:
        errors.append("评审正文 `body` 与行级批注 `comments` 不能同时为空")

    if body.strip():
        errors.extend(scan_text_hygiene(body, "Review 正文", allow_internal_links))

    files_map: dict[str, dict[str, list[list[int]]]] = (
        hunks_doc.get("files", {}) if isinstance(hunks_doc, dict) else {}
    )

    for idx, comment in enumerate(comments, start=1):
        label = f"行级批注 #{idx}"
        if not isinstance(comment, dict):
            errors.append(f"{label} 不是对象")
            continue
        path = comment.get("path")
        line = comment.get("line")
        start_line = comment.get("startLine")
        side = comment.get("side", "new")
        cbody = comment.get("body")

        if not isinstance(path, str) or not path.strip():
            errors.append(f"{label} 缺少非空 `path`")
            continue
        if path.startswith("/") or path.startswith("./"):
            errors.append(f"{label} `path` 必须是无前导斜杠的仓库相对路径: {path!r}")
        if side not in ("new", "old"):
            errors.append(f"{label} `side` 只能为 'new' 或 'old': {side!r}")
            continue
        if not isinstance(line, int) or line < 1:
            errors.append(f"{label} ({path}) `line` 必须是正整数: {line!r}")
            continue
        eff_start = line
        if start_line is not None:
            if not isinstance(start_line, int) or start_line < 1:
                errors.append(f"{label} ({path}) `startLine` 必须是正整数: {start_line!r}")
                continue
            if start_line > line:
                errors.append(f"{label} ({path}) `startLine` ({start_line}) 不能大于 `line` ({line})")
                continue
            eff_start = start_line

        if not isinstance(cbody, str) or not cbody.strip():
            errors.append(f"{label} ({path}:{line}) `body` 为空")
        else:
            errors.extend(scan_text_hygiene(cbody, f"{label} ({path}:{line})", allow_internal_links))

        if hunks_doc is not None:
            if path not in files_map:
                errors.append(
                    f"{label} 目标文件 `{path}` 不在本次 PR 的净变更 Diff 中（GitHub API 会拒绝非 Diff 文件的行级批注，请移入顶层 Review 正文）"
                )
            else:
                valid_ranges = files_map[path].get(side, [])
                if not line_range_in_hunks(eff_start, line, valid_ranges):
                    errors.append(
                        f"{label} `{path}` ({side} 行 {eff_start}..{line}) 不在单一连续 Diff Hunk 范围内；合法区间为 {valid_ranges}"
                    )

    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="Check outgoing PR review payload hygiene and diff hunk legality.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--review-json", help="Path to JSON file containing {verdict, expectedHeadSha, body, comments}")
    group.add_argument("--body", help="Path to Markdown file containing a standalone PR comment / review body")
    parser.add_argument("--hunks", default=None, help="Optional hunks JSON produced by collect-pr-context.py --hunks-out")
    parser.add_argument("--allow-internal-links", action="store_true", help="Allow internal doc links when explicitly desired")
    args = parser.parse_args()

    if args.review_json:
        json_path = Path(args.review_json)
        if not json_path.is_file():
            print(f"[check-review-hygiene] 错误: 找不到评审 JSON 文件 {json_path}", file=sys.stderr)
            return 2
        payload = json.loads(json_path.read_text(encoding="utf-8"))
    else:
        body_path = Path(args.body)
        if not body_path.is_file():
            print(f"[check-review-hygiene] 错误: 找不到评论正文文件 {body_path}", file=sys.stderr)
            return 2
        payload = {"verdict": "comment", "body": body_path.read_text(encoding="utf-8"), "comments": []}

    hunks_doc = None
    if args.hunks:
        hunks_path = Path(args.hunks)
        if not hunks_path.is_file():
            print(f"[check-review-hygiene] 错误: 找不到 hunks 文件 {hunks_path}", file=sys.stderr)
            return 2
        hunks_doc = json.loads(hunks_path.read_text(encoding="utf-8"))

    errors, warnings = validate_review_payload(payload, hunks_doc, args.allow_internal_links)
    for warn in warnings:
        print(f"[check-review-hygiene] 提示: {warn}", file=sys.stderr)

    if errors:
        for err in errors:
            print(f"[check-review-hygiene] 拦截: {err}", file=sys.stderr)
        return 1

    comment_count = len(payload.get("comments") or [])
    print(f"[check-review-hygiene] 通过: 脱敏校验与 {comment_count} 条行级批注区间均合法")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Zero-pollution PR context collector, charter-hash profile manager, blast-radius scanner, and diff hunk mapper."""
from __future__ import annotations

import argparse
from collections import defaultdict
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

CHARTER_CANDIDATES = (
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    "CONTRIBUTING.md",
    ".agents/review.md",
    ".github/pr-review.md",
)

MANIFEST_CANDIDATES = (
    "package.json",
    "pnpm-workspace.yaml",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "Makefile",
)

HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
ENV_ACCESS_RE = re.compile(
    r"(?:\benv\.([A-Z][A-Z0-9_]{2,})\b"
    r"|\benv\[['\"]([A-Z][A-Z0-9_]{2,})['\"]\]"
    r"|\benviron(?:\.get)?\(?\[?['\"]([A-Z][A-Z0-9_]{2,})['\"]"
    r"|\$\{?([A-Z][A-Z0-9]{2,}(?:_[A-Z0-9]+)+)\}?)"
)
EXPORT_SYMBOL_RE = re.compile(
    r"\bexport\s+(?:async\s+)?(?:function|const|class|type|interface|enum)\s+([A-Za-z_][A-Za-z0-9_]{3,})\b"
)
PY_DEF_RE = re.compile(r"^(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]{3,})\b")
BACKTICK_PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+(?:/[A-Za-z0-9_./-]+|\.[A-Za-z0-9]+))`")
FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n*", re.S)

COMMON_ENV_STOPWORDS = {
    "NODE_ENV",
    "PATH",
    "HOME",
    "USER",
    "SHELL",
    "PORT",
    "HOST",
    "CI",
    "TZ",
    "LANG",
    "LC_ALL",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "GITHUB_ACTIONS",
    "GITHUB_TOKEN",
    "RUNNER_TEMP",
}

AI_COMMIT_RE = re.compile(
    r"(?:Co-Authored-By:\s*.*(?:Claude|Anthropic|Gemini|OpenAI|Copilot|Codex|Cursor)"
    r"|Generated (?:with|by) (?:Claude|Gemini|Codex|Copilot|Cursor))",
    re.I,
)


def default_profiles_dir() -> Path:
    override = os.environ.get("PR_REVIEW_PROFILES_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".config" / "pr-review" / "profiles"


def run_git(repo: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(proc.stderr or proc.stdout).strip()}")
    return proc


def git_blob_text(repo: Path, rev: str, rel_path: str) -> str | None:
    proc = run_git(repo, ["show", f"{rev}:{rel_path}"], check=False)
    if proc.returncode != 0:
        return None
    return proc.stdout


def git_tree_files(repo: Path, rev: str, prefix: str = "") -> list[str]:
    args = ["ls-tree", "-r", "--name-only", rev]
    if prefix:
        args.append(prefix)
    proc = run_git(repo, args, check=False)
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def parse_owner_repo(repo: Path) -> str | None:
    proc = run_git(repo, ["remote", "get-url", "origin"], check=False)
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    match = re.search(r"[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", raw)
    if not match:
        return None
    return f"{match.group(1)}/{match.group(2)}"


def resolve_default_base(repo: Path) -> str:
    sym = run_git(repo, ["symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"], check=False)
    if sym.returncode == 0 and sym.stdout.strip():
        return sym.stdout.strip()
    for candidate in ("origin/main", "origin/dev", "origin/master", "HEAD"):
        if run_git(repo, ["rev-parse", "--verify", "-q", candidate], check=False).returncode == 0:
            return candidate
    return "HEAD"


def parse_profile_frontmatter(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}
    meta: dict[str, Any] = {}
    for line in match.group(1).splitlines():
        key, sep, val = line.partition(":")
        if not sep:
            continue
        k = key.strip()
        v = val.strip()
        if v.startswith(("{", "[")):
            try:
                meta[k] = json.loads(v)
                continue
            except json.JSONDecodeError:
                pass
        meta[k] = v
    return meta


def compute_charter_fingerprint(repo: Path, base_sha: str) -> tuple[str, list[str]]:
    """Compute a deterministic SHA-256 fingerprint over root/sub-package charters, rules, manifests, and CI workflows."""
    tracked_paths: list[str] = []
    for rel in (*CHARTER_CANDIDATES, *MANIFEST_CANDIDATES):
        if git_blob_text(repo, base_sha, rel) is not None:
            tracked_paths.append(rel)
    for extra_dir in (".agents/rules", "docs/decisions", ".github/workflows"):
        for f in sorted(git_tree_files(repo, base_sha, extra_dir)):
            if f not in tracked_paths:
                tracked_paths.append(f)
    for f in sorted(git_tree_files(repo, base_sha)):
        if f.startswith((".repos/", "vendor/", "node_modules/")):
            continue
        parts = f.split("/")
        if 2 <= len(parts) <= 3 and parts[-1] in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
            if f not in tracked_paths:
                tracked_paths.append(f)

    hasher = hashlib.sha256()
    for rel in sorted(tracked_paths):
        blob_sha_proc = run_git(repo, ["rev-parse", f"{base_sha}:{rel}"], check=False)
        blob_id = blob_sha_proc.stdout.strip() if blob_sha_proc.returncode == 0 else "missing"
        hasher.update(f"{rel}\0{blob_id}\n".encode("utf-8"))
    return hasher.hexdigest(), tracked_paths


def match_path_glob(path: str, pattern: str) -> bool:
    clean_pat = pattern.strip()
    if clean_pat.endswith("/**"):
        prefix = clean_pat[:-3].rstrip("/") + "/"
        return path.startswith(prefix)
    return fnmatchcase(path, clean_pat)


def evaluate_branch_scopes(
    repo: Path,
    base_ref: str,
    base_sha: str,
    head_sha: str,
    net_changed_files: set[str],
    branch_scopes: dict[str, Any],
) -> list[dict[str, Any]]:
    """Verify branch-to-directory boundaries while excluding commits merged from declared `sync_from` branches."""
    if not isinstance(branch_scopes, dict) or not branch_scopes:
        return []
    short_base = base_ref[len("origin/") :] if base_ref.startswith("origin/") else base_ref
    violations: list[dict[str, Any]] = []

    for rule_branch, spec in branch_scopes.items():
        if not isinstance(spec, dict):
            continue
        clean_rule = rule_branch[len("origin/") :] if rule_branch.startswith("origin/") else rule_branch
        applies = short_base == clean_rule
        if not applies:
            rule_ref = f"origin/{clean_rule}"
            if run_git(repo, ["rev-parse", "--verify", "-q", rule_ref], check=False).returncode == 0:
                # Stacked branch off a scoped long-lived trunk (e.g. stacked off origin/feat/mfg-app)
                is_anc = run_git(repo, ["merge-base", "--is-ancestor", rule_ref, base_sha], check=False).returncode == 0
                if is_anc:
                    applies = True
        if not applies:
            continue

        allow_patterns = [str(p) for p in (spec.get("allow") or []) if str(p).strip()]
        deny_patterns = [str(p) for p in (spec.get("deny") or []) if str(p).strip()]
        sync_from = [str(r) for r in (spec.get("sync_from") or []) if str(r).strip()]

        not_refs: list[str] = []
        for sref in sync_from:
            cand = sref if sref.startswith("origin/") else f"origin/{sref}"
            for try_ref in (sref, cand):
                if run_git(repo, ["rev-parse", "--verify", "-q", try_ref], check=False).returncode == 0:
                    not_refs.append(try_ref)
                    break

        log_args = ["log", "--no-merges", "--format=", "--name-only", f"{base_sha}..{head_sha}"]
        if not_refs:
            log_args.extend(["--not", *not_refs])
        own_proc = run_git(repo, log_args, check=False)
        own_touched = {
            line.strip() for line in own_proc.stdout.splitlines() if line.strip()
        } & net_changed_files

        out_of_scope: list[str] = []
        for fpath in sorted(own_touched):
            if allow_patterns and not any(match_path_glob(fpath, pat) for pat in allow_patterns):
                out_of_scope.append(fpath)
            elif deny_patterns and any(match_path_glob(fpath, pat) for pat in deny_patterns):
                out_of_scope.append(fpath)

        if out_of_scope:
            violations.append(
                {
                    "ruleBranch": clean_rule,
                    "allow": allow_patterns,
                    "deny": deny_patterns,
                    "syncFrom": sync_from,
                    "violatingFiles": out_of_scope,
                }
            )
    return violations


def classify_file(path: str) -> set[str]:
    lower = path.lower()
    buckets: set[str] = set()
    if any(k in lower for k in ("/migrations/", "/migration/", "schema.prisma", ".dbml", ".tbls.json", "/seeds/")):
        buckets.add("schema_migration")
    if any(k in lower for k in ("openapi", "swagger", "/routes/", "/controllers/", "/endpoints/", "contract", ".proto")):
        buckets.add("api_contract")
    if any(k in lower for k in ("auth", "session", "permission", "role", "secret", "crypto", "token", "oauth", "jwt")):
        buckets.add("auth_security")
    if lower.endswith((".tsx", ".jsx", ".vue", ".svelte", ".css", ".scss")) or any(
        k in lower for k in ("/client/", "/components/", "/pages/", "/screens/", "apps/console", "apps/demo")
    ):
        buckets.add("ui_client")
    if any(
        k in lower
        for k in ("llm", "prompt", "subagent", "evals/", "/eval", "rag", "embedding", "mcp", "openai", "anthropic", "genai")
    ):
        buckets.add("agent_llm")
    if any(k in lower for k in ("ble", "bluetooth", "uds", "ota", "mqtt", "appsync", "can", "serial", "firmware", "flash")):
        buckets.add("protocol_iot")
    if any(k in lower for k in ("packages/", "/sdk/", "web-sdk", "/cli/", "cli/")):
        buckets.add("sdk_shared")
    if any(
        k in lower
        for k in (
            "deploy/",
            "iac/",
            "docker",
            ".service",
            ".github/workflows/",
            ".github/scripts/",
            ".githooks/",
            "terraform",
            "pulumi",
        )
    ):
        buckets.add("deploy_ci_iac")
    if lower.startswith("docs/") or lower.endswith((".md", ".mdx")):
        buckets.add("docs")
    if any(k in lower for k in ("test", "spec", "__tests__", "journeys/")):
        buckets.add("tests")
    if not buckets:
        buckets.add("core_source")
    return buckets


def recommend_lenses(bucket_counts: dict[str, int], manifests: dict[str, str]) -> list[dict[str, str]]:
    pkg_text = manifests.get("package.json", "").lower()
    lenses: list[dict[str, str]] = []

    if bucket_counts.get("ui_client") or any(k in pkg_text for k in ('"react"', '"react-native"', '"expo"', '"vue"')):
        if bucket_counts.get("ui_client"):
            lenses.append({"id": "L1-ui-client", "reason": "变更触及前端/移动端视图、组件或交互状态"})
    if (
        bucket_counts.get("api_contract")
        or bucket_counts.get("schema_migration")
        or bucket_counts.get("auth_security")
    ):
        lenses.append({"id": "L2-backend-data", "reason": "变更触及服务端路由、认证鉴权、数据库迁移或业务契约"})
    if bucket_counts.get("agent_llm"):
        lenses.append({"id": "L3-ai-agent", "reason": "变更触及 Agent/LLM 运行时、Provider、Prompt、工具或评测"})
    if bucket_counts.get("protocol_iot"):
        lenses.append({"id": "L4-hardware-protocol", "reason": "变更触及蓝牙/UDS/OTA/MQTT/固件等硬件与实时通信链路"})
    if bucket_counts.get("sdk_shared"):
        lenses.append({"id": "L5-sdk-library", "reason": "变更触及 packages/* 共享包、SDK、契约层或 CLI"})
    if bucket_counts.get("deploy_ci_iac"):
        lenses.append({"id": "L6-infra-deploy", "reason": "变更触及部署脚本、systemd/Docker、IaC 或 CI 门禁工作流"})

    if not lenses:
        lenses.append({"id": "L2-backend-data", "reason": "通用核心源码变更，默认核查状态边界与错误处理"})
    return lenses


def parse_diff_hunks_and_removed_tokens(
    diff_text: str,
) -> tuple[dict[str, dict[str, list[list[int]]]], set[str], set[str], set[str]]:
    """Parse unified diff for valid GitHub review line ranges, removed/new env vars, and removed exported symbols."""
    hunks: dict[str, dict[str, list[list[int]]]] = {}
    removed_envs: set[str] = set()
    added_envs: set[str] = set()
    removed_symbols: set[str] = set()
    added_symbols: set[str] = set()

    current_file: str | None = None
    in_source_file = False
    old_line = 0
    new_line = 0
    cur_old_segment: list[int] = []
    cur_new_segment: list[int] = []

    def flush_segments() -> None:
        nonlocal cur_old_segment, cur_new_segment
        if current_file and cur_old_segment:
            hunks[current_file]["old"].append([cur_old_segment[0], cur_old_segment[-1]])
        if current_file and cur_new_segment:
            hunks[current_file]["new"].append([cur_new_segment[0], cur_new_segment[-1]])
        cur_old_segment = []
        cur_new_segment = []

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            flush_segments()
            current_file = None
            in_source_file = False
            continue
        if raw_line.startswith("+++ "):
            target = raw_line[4:].strip()
            if target == "/dev/null":
                current_file = None
                in_source_file = False
            else:
                current_file = target[2:] if target.startswith("b/") else target
                hunks.setdefault(current_file, {"new": [], "old": []})
                lower = current_file.lower()
                in_source_file = not (
                    lower.startswith("docs/")
                    or lower.endswith((".md", ".json", ".lock", ".yaml"))
                    or "test" in lower
                )
            continue
        if current_file is None:
            continue

        header_match = HUNK_HEADER_RE.match(raw_line)
        if header_match:
            flush_segments()
            old_line = int(header_match.group(1))
            new_line = int(header_match.group(3))
            continue

        if not cur_old_segment and not cur_new_segment and not raw_line.startswith(("+", "-", " ")):
            continue

        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            cur_new_segment.append(new_line)
            new_line += 1
            if in_source_file:
                content = raw_line[1:]
                for groups in ENV_ACCESS_RE.findall(content):
                    env_name = next((g for g in groups if g), "")
                    if env_name and env_name not in COMMON_ENV_STOPWORDS:
                        added_envs.add(env_name)
                for sym in EXPORT_SYMBOL_RE.findall(content) + PY_DEF_RE.findall(content):
                    added_symbols.add(sym)
        elif raw_line.startswith("-") and not raw_line.startswith("---"):
            cur_old_segment.append(old_line)
            old_line += 1
            if in_source_file:
                content = raw_line[1:]
                for groups in ENV_ACCESS_RE.findall(content):
                    env_name = next((g for g in groups if g), "")
                    if env_name and env_name not in COMMON_ENV_STOPWORDS:
                        removed_envs.add(env_name)
                for sym in EXPORT_SYMBOL_RE.findall(content) + PY_DEF_RE.findall(content):
                    removed_symbols.add(sym)
        elif raw_line.startswith(" "):
            cur_old_segment.append(old_line)
            cur_new_segment.append(new_line)
            old_line += 1
            new_line += 1

    flush_segments()

    env_like_new = added_envs - removed_envs
    touched_config_envs = removed_envs | added_envs
    return hunks, touched_config_envs, env_like_new, (removed_symbols - added_symbols)


def scan_untouched_references(
    repo: Path,
    head_rev: str,
    changed_files: set[str],
    candidates: list[str],
    max_candidates: int = 16,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for token in sorted(candidates)[:max_candidates]:
        proc = run_git(repo, ["grep", "-n", "-F", "-w", token, head_rev], check=False)
        if proc.returncode != 0 or not proc.stdout.strip():
            continue
        untouched_hits: list[str] = []
        prefix = f"{head_rev}:"
        for line in proc.stdout.splitlines():
            body = line[len(prefix) :] if line.startswith(prefix) else line
            parts = body.split(":", 2)
            if len(parts) < 2:
                continue
            file_path, line_no = parts[0], parts[1]
            if file_path in changed_files:
                continue
            if file_path.endswith(("pnpm-lock.yaml", "package-lock.json", "Cargo.lock")):
                continue
            untouched_hits.append(f"{file_path}:{line_no}")
        if untouched_hits:
            high_priority = [
                h
                for h in untouched_hits
                if h.startswith(("deploy/", "iac/", "scripts/", ".github/", "server/", "client/", "packages/"))
            ]
            findings.append(
                {
                    "token": token,
                    "untouchedHitCount": len(untouched_hits),
                    "sampleLocations": (high_priority + [h for h in untouched_hits if h not in high_priority])[:8],
                }
            )
    return findings


def check_merge_tree(repo: Path, left: str, right: str) -> dict[str, Any]:
    proc = run_git(repo, ["merge-tree", "--write-tree", left, right], check=False)
    clean = proc.returncode == 0
    conflict_files: list[str] = []
    if not clean:
        for line in (proc.stdout + "\n" + proc.stderr).splitlines():
            if "CONFLICT" in line:
                conflict_files.append(line.strip())
    return {
        "left": left,
        "right": right,
        "mergeable": clean,
        "conflicts": conflict_files[:10],
    }


def check_profile_staleness(repo: Path, ref_revs: list[str], profile_text: str) -> list[str]:
    stale: list[str] = []
    seen: set[str] = set()
    active_revs = [r for r in ref_revs if r]
    if not active_revs:
        return []
    for candidate in BACKTICK_PATH_RE.findall(profile_text):
        clean = candidate.split("#", 1)[0].split(":", 1)[0].rstrip("/")
        if not clean or clean in seen or clean.startswith(("http://", "https://", "<", "~")):
            continue
        if "*" in clean or " " in clean or "->" in clean:
            continue
        seen.add(clean)
        top_dir = clean.split("/", 1)[0]
        if "/" in clean and "." not in clean.split("/")[-1]:
            if not any(
                run_git(repo, ["cat-file", "-e", f"{rev}:{top_dir}"], check=False).returncode == 0
                for rev in active_revs
            ):
                continue
        elif "/" not in clean:
            if not clean.endswith((".md", ".json", ".yml", ".yaml", ".toml", ".ts", ".js", ".py", ".sh")):
                continue
        if not any(
            run_git(repo, ["cat-file", "-e", f"{rev}:{clean}"], check=False).returncode == 0
            for rev in active_revs
        ):
            stale.append(clean)
    return stale


def extract_gate_scripts(pkg_json_text: str | None) -> list[str]:
    if not pkg_json_text:
        return []
    try:
        data = json.loads(pkg_json_text)
    except json.JSONDecodeError:
        return []
    scripts = data.get("scripts")
    if not isinstance(scripts, dict):
        return []
    interesting = []
    for key in sorted(scripts.keys()):
        if any(
            k in key
            for k in ("check", "lint", "typecheck", "test", "contract", "arch", "doc", "verify", "audit", "smoke")
        ):
            interesting.append(key)
    return interesting[:20]


def collect_context(args: argparse.Namespace) -> dict[str, Any]:
    repo = Path(args.repo).resolve()
    if not (repo / ".git").exists() and run_git(repo, ["rev-parse", "--git-dir"], check=False).returncode != 0:
        raise SystemExit(f"[collect-pr-context] 错误: {repo} 不是有效的 Git 仓库")

    if args.fetch:
        run_git(repo, ["fetch", "origin", "--prune"], check=True)

    effective_base_ref = args.base or resolve_default_base(repo)
    base_sha = run_git(repo, ["rev-parse", effective_base_ref]).stdout.strip()
    head_sha = run_git(repo, ["rev-parse", args.head]).stdout.strip()
    merge_base = run_git(repo, ["merge-base", base_sha, head_sha]).stdout.strip()
    behind_ahead = run_git(repo, ["rev-list", "--left-right", "--count", f"{base_sha}...{head_sha}"]).stdout.strip()
    behind_str, ahead_str = (behind_ahead.split() + ["0", "0"])[:2]

    owner_repo = parse_owner_repo(repo)
    slug = (owner_repo or repo.name).replace("/", "__")

    # 1. Commit list & commit hygiene
    log_proc = run_git(repo, ["log", "--format=%h|%s|%b<<<END>>>", f"{base_sha}..{head_sha}"])
    commits: list[dict[str, Any]] = []
    commit_hygiene_alerts: list[str] = []
    for chunk in log_proc.stdout.split("<<<END>>>"):
        item = chunk.strip()
        if not item:
            continue
        first_line, _, rest = item.partition("\n")
        sha_short, _, subject = first_line.partition("|")
        subject_clean, _, inline_body = subject.partition("|")
        full_msg = f"{subject_clean}\n{inline_body}\n{rest}".strip()
        commits.append({"sha": sha_short, "subject": subject_clean})
        if AI_COMMIT_RE.search(full_msg):
            commit_hygiene_alerts.append(f"{sha_short}: 提交信息包含 AI 工具署名")

    # 2. Charter fingerprint & Two-Zone Profile lookup (~/.config/pr-review/profiles/<slug>.md + optional in-repo overlay)
    charter_hash, charters_on_base = compute_charter_fingerprint(repo, base_sha)
    profile_file = default_profiles_dir() / f"{slug}.md"
    cached_profile_text = profile_file.read_text(encoding="utf-8") if profile_file.is_file() else None
    fm_meta = parse_profile_frontmatter(cached_profile_text)
    cached_hash = str(fm_meta.get("charter_hash") or "") or None
    charter_hashes_map: dict[str, str] = (
        {str(k): str(v) for k, v in fm_meta["charter_hashes"].items()}
        if isinstance(fm_meta.get("charter_hashes"), dict)
        else {}
    )
    branch_scopes_cfg: dict[str, Any] = (
        fm_meta["branch_scopes"] if isinstance(fm_meta.get("branch_scopes"), dict) else {}
    )

    short_base_key = (
        effective_base_ref[len("origin/") :] if effective_base_ref.startswith("origin/") else effective_base_ref
    )
    expected_for_base = (
        charter_hashes_map.get(effective_base_ref)
        or charter_hashes_map.get(f"origin/{short_base_key}")
        or charter_hashes_map.get(short_base_key)
    )
    known_hashes = set(charter_hashes_map.values()) | ({cached_hash} if cached_hash else set())

    if cached_profile_text is None:
        synthesis_status = "MISSING"
    elif expected_for_base is not None:
        synthesis_status = "HIT" if expected_for_base == charter_hash else "STALE_CHARTER"
    elif charter_hash in known_hashes:
        synthesis_status = "HIT"
    else:
        synthesis_status = "STALE_CHARTER"

    in_repo_profile = git_blob_text(repo, base_sha, ".agents/review.md") or git_blob_text(
        repo, base_sha, ".github/pr-review.md"
    )
    head_in_repo_profile = git_blob_text(repo, head_sha, ".agents/review.md")
    base_in_repo_raw = git_blob_text(repo, base_sha, ".agents/review.md")
    in_repo_profile_modified = head_in_repo_profile != base_in_repo_raw

    staleness_revs = [base_sha]
    for recorded_ref in charter_hashes_map.keys():
        r_proc = run_git(repo, ["rev-parse", "--verify", "-q", recorded_ref], check=False)
        if r_proc.returncode == 0:
            r_sha = r_proc.stdout.strip()
            if r_sha not in staleness_revs:
                staleness_revs.append(r_sha)

    combined_profile_for_staleness = "\n".join(
        part for part in (cached_profile_text, in_repo_profile) if part
    )
    stale_profile_paths = (
        check_profile_staleness(repo, staleness_revs, combined_profile_for_staleness)
        if combined_profile_for_staleness
        else []
    )

    manifests: dict[str, str] = {}
    for mf in MANIFEST_CANDIDATES:
        txt = git_blob_text(repo, head_sha, mf)
        if txt is not None:
            manifests[mf] = txt

    gate_scripts = extract_gate_scripts(manifests.get("package.json"))

    # 3. Changed files & categorization
    numstat_proc = run_git(repo, ["diff", "--numstat", f"{base_sha}...{head_sha}"])
    changed_files: list[dict[str, Any]] = []
    changed_set: set[str] = set()
    bucket_counts: dict[str, int] = defaultdict(int)
    high_risk_files: list[str] = []

    for line in numstat_proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added_raw, deleted_raw, path = parts[0], parts[1], parts[2]
        if " => " in path:
            path = re.sub(r"\{[^{}]* => ([^{}]*)\}", r"\1", path)
            if " => " in path:
                path = path.split(" => ")[-1]
        added = int(added_raw) if added_raw.isdigit() else 0
        deleted = int(deleted_raw) if deleted_raw.isdigit() else 0
        buckets = sorted(classify_file(path))
        for b in buckets:
            bucket_counts[b] += 1
        changed_files.append({"path": path, "added": added, "deleted": deleted, "buckets": buckets})
        changed_set.add(path)
        if any(
            k in path.lower()
            for k in ("auth", "session", "migration", "middleware", "app.ts", "openapi", "deploy/", "workflows/")
        ):
            high_risk_files.append(path)

    recommended_lenses = recommend_lenses(bucket_counts, manifests)
    branch_scope_violations = evaluate_branch_scopes(
        repo, effective_base_ref, base_sha, head_sha, changed_set, branch_scopes_cfg
    )

    # 4. Unified diff -> hunk map + blast-radius reverse scan
    diff_proc = run_git(repo, ["diff", "-U3", f"{base_sha}...{head_sha}"])
    hunks, touched_config_envs, new_config_envs, removed_symbols = parse_diff_hunks_and_removed_tokens(
        diff_proc.stdout
    )

    if args.hunks_out:
        out_path = Path(args.hunks_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(
                {
                    "repository": owner_repo or repo.name,
                    "baseSha": base_sha,
                    "headSha": head_sha,
                    "mergeBase": merge_base,
                    "files": hunks,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    untouched_env_refs = [
        hit
        for hit in scan_untouched_references(repo, head_sha, changed_set, sorted(touched_config_envs))
        if any(
            loc.startswith(("deploy/", "iac/", "scripts/", ".github/", "config", "Dockerfile", "docs/deploy"))
            for loc in hit["sampleLocations"]
        )
    ]
    deploy_files_on_head = (
        git_tree_files(repo, head_sha, "deploy")
        + git_tree_files(repo, head_sha, "iac")
        + [
            f
            for f in ("Dockerfile", "config.example.yml", ".env.example", "docs/deploy-runbook.md")
            if git_blob_text(repo, head_sha, f) is not None
        ]
    )
    touched_deploy_files = [f for f in deploy_files_on_head if f in changed_set]
    unwired_new_envs = (
        sorted(new_config_envs) if (new_config_envs and deploy_files_on_head and not touched_deploy_files) else []
    )
    untouched_symbol_refs = scan_untouched_references(repo, head_sha, changed_set, sorted(removed_symbols))

    # 5. Incremental diff (Mode C)
    incremental: dict[str, Any] | None = None
    if args.prev_head:
        prev_sha = run_git(repo, ["rev-parse", args.prev_head]).stdout.strip()
        inc_stat = run_git(repo, ["diff", "--stat", f"{prev_sha}..{head_sha}"]).stdout.strip()
        inc_commits_raw = run_git(repo, ["log", "--oneline", f"{prev_sha}..{head_sha}"]).stdout.strip()
        incremental = {
            "prevHeadSha": prev_sha,
            "commits": [c for c in inc_commits_raw.splitlines() if c.strip()],
            "stat": inc_stat,
        }

    # 6. Merge-tree conflict matrix
    conflicts = [check_merge_tree(repo, effective_base_ref, args.head)]
    if args.peers:
        for peer in [p.strip() for p in args.peers.split(",") if p.strip()]:
            conflicts.append(check_merge_tree(repo, args.head, peer))

    # 7. Sibling local repositories discovery
    sibling_repos: list[str] = []
    parent_dir = repo.parent
    if parent_dir.is_dir():
        for child in sorted(parent_dir.iterdir()):
            if child == repo or not child.is_dir():
                continue
            if (child / ".git").exists():
                sibling_repos.append(child.name)

    return {
        "repository": owner_repo or repo.name,
        "slug": slug,
        "base": {"ref": effective_base_ref, "sha": base_sha},
        "head": {"ref": args.head, "sha": head_sha},
        "mergeBase": merge_base,
        "behindBaseBy": int(behind_str),
        "aheadOfBaseBy": int(ahead_str),
        "commits": commits,
        "commitHygieneAlerts": commit_hygiene_alerts,
        "branchScopeViolations": branch_scope_violations,
        "profile": {
            "fileName": f"{slug}.md",
            "synthesisStatus": synthesis_status,
            "currentCharterHash": charter_hash,
            "cachedCharterHash": expected_for_base or cached_hash,
            "cachedCharterHashes": charter_hashes_map,
            "cachedContent": cached_profile_text,
            "inRepoContent": in_repo_profile,
            "inRepoModifiedInPr": in_repo_profile_modified,
            "staleReferencedPaths": stale_profile_paths,
        },
        "charterFilesOnBase": charters_on_base,
        "detectedGateScripts": gate_scripts,
        "recommendedLenses": recommended_lenses,
        "changedFileCount": len(changed_files),
        "bucketCounts": dict(sorted(bucket_counts.items())),
        "highBlastRadiusFiles": high_risk_files[:20],
        "untouchedReferencesToRemovedEnvs": untouched_env_refs,
        "unwiredNewEnvsInDeploy": unwired_new_envs,
        "untouchedDeployFiles": deploy_files_on_head[:10] if unwired_new_envs else [],
        "untouchedReferencesToRemovedSymbols": untouched_symbol_refs,
        "mergeMatrix": conflicts,
        "incrementalSincePrevHead": incremental,
        "localSiblingRepos": sibling_repos[:15],
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    prof = report["profile"]
    lines.append(f"# PR Context Report — `{report['repository']}`")
    lines.append("")
    lines.append(
        f"- **Base**: `{report['base']['ref']}` (`{report['base']['sha'][:8]}`) | "
        f"**Head**: `{report['head']['ref']}` (`{report['head']['sha'][:8]}`) | "
        f"**Ahead/Behind**: `+{report['aheadOfBaseBy']} / -{report['behindBaseBy']}` | "
        f"**Changed files**: `{report['changedFileCount']}`"
    )
    lines.append(
        f"- **Profile Cache (`~/.config/pr-review/profiles/{prof['fileName']}`)**: "
        f"**`{prof['synthesisStatus']}`** (current `charter_hash`: `{prof['currentCharterHash'][:16]}`)"
    )
    if prof["synthesisStatus"] == "MISSING":
        lines.append(
            "  - `[PROFILE_NEEDS_SYNTHESIS]` 首次审阅该仓：请精读下方仓库宪章文件，提炼 30–50 行上半区并通过 `update-review-profile.py --upper-file ... --charter-hash "
            + prof["currentCharterHash"]
            + "` 写入缓存。"
        )
    elif prof["synthesisStatus"] == "STALE_CHARTER":
        lines.append(
            f"  - `[PROFILE_NEEDS_SYNTHESIS]` 仓库宪章/门禁已变更（缓存 hash `{(prof['cachedCharterHash'] or 'none')[:16]}` != 当前 `{prof['currentCharterHash'][:16]}`）：请重读变更宪章并用 `update-review-profile.py --upper-file ... --charter-hash {prof['currentCharterHash']}` 刷新上半区（下半区暗坑账本会自动保留）。"
        )
    else:
        lines.append("  - 宪章指纹命中缓存：可直接使用下方已合成的项目画像，无需重复通读全仓长文档。")

    if prof["inRepoModifiedInPr"]:
        lines.append("  - ⚠️ **警告：本 PR 新增或修改了仓内 `.agents/review.md`，请人工重点核对评审规则变更！**")
    if prof["staleReferencedPaths"]:
        stale_joined = ", ".join(f"`{p}`" for p in prof["staleReferencedPaths"])
        lines.append(
            f"  - ⚠️ **档案过期引用提醒**：档案中引用的以下路径在所有已登记基线分支上均已不存在（可用 `update-review-profile.py --prune-stale` 清理）：{stale_joined}"
        )

    if report.get("branchScopeViolations"):
        lines.append("")
        lines.append("## 🚨 0. 分支目录边界越界告警（Branch Scope Guard）")
        for v in report["branchScopeViolations"]:
            allow_str = ", ".join(f"`{a}`" for a in v["allow"]) if v["allow"] else "无"
            sync_str = ", ".join(f"`{s}`" for s in v["syncFrom"]) if v["syncFrom"] else "主开发分支"
            files_str = ", ".join(f"`{f}`" for f in v["violatingFiles"][:15])
            extra = f" 等共 {len(v['violatingFiles'])} 个文件" if len(v["violatingFiles"]) > 15 else ""
            lines.append(
                f"- **【P0/P1 · 跨目录越界】目标主线 `{v['ruleBranch']}` 仅允许直接修改 {allow_str}**（其他目录改动须先合入 {sync_str} 再同步合并过来），检出非同步越界改动：{files_str}{extra}"
            )

    lines.append("")
    lines.append("## 1. 推荐激活的领域透镜（Domain Lenses）")
    for lens in report["recommendedLenses"]:
        lines.append(f"- **`{lens['id']}`**：{lens['reason']}")

    lines.append("")
    lines.append("## 2. 项目画像与仓库宪章（以 `<base>` 为准）")
    if report["charterFilesOnBase"]:
        lines.append("- **宪章/工作流文件**：" + ", ".join(f"`{f}`" for f in report["charterFilesOnBase"][:18]))
    if report["detectedGateScripts"]:
        lines.append("- **构建/门禁脚本**：" + ", ".join(f"`{s}`" for s in report["detectedGateScripts"]))
    if report["localSiblingRepos"]:
        lines.append("- **同级目录可交叉对账的本地仓库**：" + ", ".join(f"`{r}`" for r in report["localSiblingRepos"]))

    if prof["cachedContent"]:
        lines.append("")
        lines.append(f"### 已缓存的双区项目评审档案（`{prof['fileName']}`）")
        lines.append("```markdown")
        lines.append(prof["cachedContent"].strip())
        lines.append("```")

    if prof["inRepoContent"]:
        lines.append("")
        lines.append("### 仓内附加评审规范（`<base>:.agents/review.md`）")
        lines.append("```markdown")
        lines.append(prof["inRepoContent"].strip())
        lines.append("```")

    lines.append("")
    lines.append("## 3. 冲突预演矩阵（`git merge-tree`）")
    for item in report["mergeMatrix"]:
        status = "无冲突 (mergeable)" if item["mergeable"] else f"存在冲突 ({'; '.join(item['conflicts'])})"
        lines.append(f"- `{item['left']}` × `{item['right']}`：{status}")

    lines.append("")
    lines.append("## 4. 跳出 Diff 反向断层扫描（部署配置闭环与未改动文件残留引用）")
    env_hits = report["untouchedReferencesToRemovedEnvs"]
    unwired_envs = report.get("unwiredNewEnvsInDeploy") or []
    sym_hits = report["untouchedReferencesToRemovedSymbols"]
    if not env_hits and not unwired_envs and not sym_hits:
        lines.append("- 未检出环境变量部署断层或被删改导出符号在未改动文件中的残留引用。")
    else:
        if unwired_envs:
            envs_str = ", ".join(f"`{e}`" for e in unwired_envs)
            dep_str = ", ".join(f"`{d}`" for d in report.get("untouchedDeployFiles", [])[:6])
            lines.append(
                f"- **[新配置未接通部署层] 新增配置键 {envs_str}**，但仓库部署/基础设施文件（{dep_str}）在本次 PR 中均未同步更新！"
            )
        for hit in env_hits:
            locs = ", ".join(f"`{loc}`" for loc in hit["sampleLocations"])
            lines.append(
                f"- **[关联配置在未改部署/脚本文件中存在引用] `{hit['token']}`** 仍在未改动文件中出现（请核查是否需同步切换）：{locs}"
            )
        for hit in sym_hits:
            locs = ", ".join(f"`{loc}`" for loc in hit["sampleLocations"])
            lines.append(
                f"- **[导出符号调用链] `{hit['token']}`** 在本次修改的源码中被移除/改名，但仍在 {hit['untouchedHitCount']} 处未改动文件中出现：{locs}"
            )

    if report["highBlastRadiusFiles"]:
        lines.append("")
        lines.append("## 5. 高爆炸半径变更文件（需追踪底层框架与未改动调用方）")
        for path in report["highBlastRadiusFiles"]:
            lines.append(f"- `{path}`")

    if report["commitHygieneAlerts"]:
        lines.append("")
        lines.append("## 6. 提交信息合规告警")
        for alert in report["commitHygieneAlerts"]:
            lines.append(f"- ⚠️ {alert}")

    if report["incrementalSincePrevHead"]:
        inc = report["incrementalSincePrevHead"]
        lines.append("")
        lines.append(f"## 7. Mode C 增量复审范围（`{inc['prevHeadSha'][:8]}..{report['head']['sha'][:8]}`）")
        for c in inc["commits"]:
            lines.append(f"- `{c}`")
        if inc["stat"]:
            lines.append("```text")
            lines.append(inc["stat"])
            lines.append("```")

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Zero-pollution PR context collector, charter-hash profile cache reader, and blast-radius scanner."
    )
    parser.add_argument("--repo", required=True, help="Path to local git repository")
    parser.add_argument(
        "--base",
        default=None,
        help="PR target base branch ref, e.g. origin/<pr.baseBranch> (auto-detects origin/HEAD or origin/dev if omitted)",
    )
    parser.add_argument("--head", required=True, help="PR head branch or commit ref")
    parser.add_argument("--prev-head", default=None, help="Optional previous head SHA for incremental re-review")
    parser.add_argument("--peers", default=None, help="Optional comma-separated peer branch refs for conflict matrix")
    parser.add_argument("--hunks-out", default=None, help="Optional JSON output path for valid inline-comment diff hunks")
    parser.add_argument("--fetch", action="store_true", help="Run `git fetch origin --prune` before inspecting")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown", help="Output format")
    args = parser.parse_args()

    report = collect_context(args)
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

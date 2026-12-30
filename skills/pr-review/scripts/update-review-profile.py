#!/usr/bin/env python3
"""Manage Two-Zone PR review profiles in `~/.config/pr-review/profiles/<owner>__<repo>.md`."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

UPPER_BEGIN = "<!-- BEGIN AUTO-SYNTHESIZED -->"
UPPER_END = "<!-- END AUTO-SYNTHESIZED -->"
LOWER_HEADING = "## 实战暗坑账本（Review Gotchas）"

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

BACKTICK_PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+(?:/[A-Za-z0-9_./-]+|\.[A-Za-z0-9]+))`")
FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n*", re.S)


def default_profiles_dir() -> Path:
    override = os.environ.get("PR_REVIEW_PROFILES_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".config" / "pr-review" / "profiles"


def run_git(repo: Path, args: list[str], check: bool = False) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(proc.stderr or proc.stdout).strip()}")
    return proc


def parse_owner_repo(repo: Path) -> str:
    proc = run_git(repo, ["remote", "get-url", "origin"])
    if proc.returncode == 0:
        match = re.search(r"[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", proc.stdout.strip())
        if match:
            return f"{match.group(1)}/{match.group(2)}"
    return repo.name


def compute_charter_hash(repo: Path, base_ref: str) -> str:
    base_proc = run_git(repo, ["rev-parse", base_ref])
    base_sha = base_proc.stdout.strip() if base_proc.returncode == 0 else "HEAD"
    tracked: list[str] = []
    for rel in (*CHARTER_CANDIDATES, *MANIFEST_CANDIDATES):
        if run_git(repo, ["cat-file", "-e", f"{base_sha}:{rel}"]).returncode == 0:
            tracked.append(rel)
    for extra_dir in (".agents/rules", "docs/decisions", ".github/workflows"):
        ls_proc = run_git(repo, ["ls-tree", "-r", "--name-only", base_sha, extra_dir])
        if ls_proc.returncode == 0:
            for line in ls_proc.stdout.splitlines():
                clean = line.strip()
                if clean and clean not in tracked:
                    tracked.append(clean)
    all_proc = run_git(repo, ["ls-tree", "-r", "--name-only", base_sha])
    if all_proc.returncode == 0:
        for line in all_proc.stdout.splitlines():
            clean = line.strip()
            if not clean or clean.startswith((".repos/", "vendor/", "node_modules/")):
                continue
            parts = clean.split("/")
            if 2 <= len(parts) <= 3 and parts[-1] in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
                if clean not in tracked:
                    tracked.append(clean)
    hasher = hashlib.sha256()
    for rel in sorted(tracked):
        blob_proc = run_git(repo, ["rev-parse", f"{base_sha}:{rel}"])
        blob_id = blob_proc.stdout.strip() if blob_proc.returncode == 0 else "missing"
        hasher.update(f"{rel}\0{blob_id}\n".encode("utf-8"))
    return hasher.hexdigest()


def fallback_upper_zone(repo: Path, base_ref: str) -> str:
    lenses: list[str] = []
    gates: list[str] = []
    pkg_proc = run_git(repo, ["show", f"{base_ref}:package.json"])
    if pkg_proc.returncode == 0:
        try:
            pkg = json.loads(pkg_proc.stdout)
        except json.JSONDecodeError:
            pkg = {}
        scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}
        runner = (
            "pnpm"
            if run_git(repo, ["cat-file", "-e", f"{base_ref}:pnpm-lock.yaml"]).returncode == 0
            else "bun run"
            if run_git(repo, ["cat-file", "-e", f"{base_ref}:bun.lock"]).returncode == 0
            or run_git(repo, ["cat-file", "-e", f"{base_ref}:bun.lockb"]).returncode == 0
            else "npm run"
        )
        for name in sorted(scripts.keys()):
            if any(k in name for k in ("check", "typecheck", "lint", "contract", "arch", "doc", "test")):
                gates.append(f"{runner} {name}")
        deps_blob = json.dumps({**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}).lower()
        if any(k in deps_blob for k in ("react", "expo", "vue", "svelte")):
            lenses.append("L1-ui-client")
        if any(k in deps_blob for k in ("hono", "express", "fastify", "pg", "knex", "prisma", "drizzle", "@nocobase/db")):
            lenses.append("L2-backend-data")
        if any(k in deps_blob for k in ("openai", "@anthropic-ai", "@google/genai", "@opentelemetry")):
            lenses.append("L3-ai-agent")
    if run_git(repo, ["ls-tree", "-d", base_ref, "packages"]).stdout.strip():
        lenses.append("L5-sdk-library")
    if (
        run_git(repo, ["ls-tree", "-d", base_ref, "deploy"]).stdout.strip()
        or run_git(repo, ["ls-tree", "-d", base_ref, "iac"]).stdout.strip()
    ):
        lenses.append("L6-infra-deploy")
    if not lenses:
        lenses.append("L2-backend-data")

    lens_str = "、".join(f"`{x}`" for x in lenses[:4])
    gate_str = "、".join(f"`{g}`" for g in gates[:8]) if gates else "以仓库 CI workflow 必跑项为准"
    return f"""## 1. 项目极性开关（Polarity Switches）

- **协议与接口兼容性**：遵循仓库宪章与契约文档（对外接口严守兼容，内部未冻结联调契约净替换）
- **存储与 Schema 演进**：遵循仓库迁移目录规范与 CI 升级门禁
- **分层与依赖红线**：遵循仓库架构检查脚本与子包边界约定
- **故障容错与降级**：鉴权/计费/写一致性边界 Fail-Closed；非核心遥测/辅助查询优雅降级且记录原因（禁空 `catch`）

## 2. 常驻透镜、门禁与跨仓拓扑

- **常驻领域透镜**：{lens_str}
- **必过硬门禁**：{gate_str}
- **核心咽喉路径与跨仓拓扑**：按仓库依赖声明与上下游契约核对"""


def parse_existing_profile(text: str) -> tuple[dict[str, object], str | None, list[str]]:
    meta: dict[str, object] = {}
    body = text
    fm_match = FRONTMATTER_RE.match(text)
    if fm_match:
        for line in fm_match.group(1).splitlines():
            key, sep, val = line.partition(":")
            if sep:
                k = key.strip()
                v = val.strip()
                if v.startswith(("{", "[")):
                    try:
                        meta[k] = json.loads(v)
                        continue
                    except json.JSONDecodeError:
                        pass
                meta[k] = v
        body = text[fm_match.end() :]

    upper: str | None = None
    if UPPER_BEGIN in body and UPPER_END in body:
        u_start = body.index(UPPER_BEGIN) + len(UPPER_BEGIN)
        u_end = body.index(UPPER_END)
        upper = body[u_start:u_end].strip()

    gotchas: list[str] = []
    if LOWER_HEADING in body:
        lower_part = body.split(LOWER_HEADING, 1)[1]
        for line in lower_part.splitlines():
            stripped = line.strip()
            if stripped.startswith("- "):
                gotchas.append(stripped[2:].strip())
    return meta, upper, gotchas


def path_exists_on_ref(repo: Path, ref_rev: str, clean_path: str) -> bool:
    proc = run_git(repo, ["ls-tree", ref_rev, "--", clean_path])
    return proc.returncode == 0 and bool(proc.stdout.strip())


def prune_stale_gotchas(repo: Path, ref_revs: list[str], gotchas: list[str]) -> tuple[list[str], list[str]]:
    kept: list[str] = []
    removed: list[str] = []
    for item in gotchas:
        candidates = BACKTICK_PATH_RE.findall(item)
        checked_paths: list[str] = []
        missing_paths: list[str] = []
        for raw in candidates:
            clean = raw.split("#", 1)[0].split(":", 1)[0].rstrip("/")
            if not clean or clean.startswith(("http://", "https://", "<", "~")) or "*" in clean or " " in clean:
                continue
            top_dir = clean.split("/", 1)[0]
            is_repo_path = False
            if "/" in clean:
                top_exists = any(path_exists_on_ref(repo, r, top_dir) for r in ref_revs)
                if top_exists or (
                    "." in clean.split("/")[-1]
                    and top_dir
                    in (
                        "apps",
                        "server",
                        "client",
                        "packages",
                        "scripts",
                        "deploy",
                        "iac",
                        "docs",
                        "shared",
                        "tests",
                        "database",
                        ".github",
                        ".agents",
                    )
                ):
                    is_repo_path = True
            if is_repo_path:
                checked_paths.append(clean)
                if not any(path_exists_on_ref(repo, r, clean) for r in ref_revs):
                    missing_paths.append(clean)
        if checked_paths and len(missing_paths) == len(checked_paths):
            removed.append(f"{item} (路径已不存在: {', '.join(missing_paths)})")
        else:
            kept.append(item)
    return kept, removed


def assemble_profile(
    repo_name: str,
    charter_hash: str,
    charter_hashes: dict[str, str],
    branch_scopes: dict[str, object] | None,
    upper_zone: str,
    gotchas: list[str],
) -> str:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    gotcha_lines = [f"- {g}" for g in gotchas] if gotchas else ["- （暂无实战暗坑记录，将在审出跨文件断层或框架钩子问题后自动追加）"]
    gotcha_block = "\n".join(gotcha_lines)
    extra_fm = ""
    if len(charter_hashes) > 1:
        extra_fm += f"\ncharter_hashes: {json.dumps(charter_hashes, ensure_ascii=False, sort_keys=True)}"
    if branch_scopes:
        extra_fm += f"\nbranch_scopes: {json.dumps(branch_scopes, ensure_ascii=False, sort_keys=True)}"
    return f"""---
repo: {repo_name}
charter_hash: {charter_hash}{extra_fm}
updated_at: {now_iso}
---

# PR Review Profile — `{repo_name}`

{UPPER_BEGIN}
{upper_zone.strip()}
{UPPER_END}

{LOWER_HEADING}

{gotcha_block}
"""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Synthesize and incrementally maintain Two-Zone PR review profiles in `~/.config/pr-review/profiles/`."
    )
    parser.add_argument("--repo", required=True, help="Local path to target git repository")
    parser.add_argument("--base", default="origin/main", help="Primary base git ref (e.g. origin/main or origin/feat/mfg-app)")
    parser.add_argument(
        "--extra-base",
        action="append",
        default=[],
        help="Additional active trunk refs in multi-trunk repos (e.g. --extra-base origin/dev) to cache multi-branch charter_hashes",
    )
    parser.add_argument(
        "--branch-scopes-json",
        default=None,
        help='Optional JSON string declaring branch directory boundaries, e.g. \'{"feat/app":{"allow":["apps/app/**"],"sync_from":["origin/dev"]}}\'',
    )
    parser.add_argument("--upper-file", default=None, help="Path to Markdown file containing newly synthesized Upper Zone")
    parser.add_argument("--charter-hash", default=None, help="Explicit charter_hash (defaults to computing from --base)")
    parser.add_argument("--add-gotcha", action="append", default=[], help="Idempotently append a review gotcha to Lower Zone")
    parser.add_argument("--prune-stale", action="store_true", help="Prune Lower Zone gotchas whose referenced files no longer exist on --base")
    parser.add_argument("--max-gotchas", type=int, default=20, help="Maximum Lower Zone entries to retain (default: 20)")
    parser.add_argument("--output", default=None, help="Custom output path (defaults to ~/.config/pr-review/profiles/<owner>__<repo>.md)")
    parser.add_argument("--dry-run", action="store_true", help="Print resulting profile without writing to disk")
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(f"[update-review-profile] 错误: 仓库目录不存在 {repo}", file=sys.stderr)
        return 2

    repo_name = parse_owner_repo(repo)
    slug = repo_name.replace("/", "__")
    target_path = Path(args.output).expanduser().resolve() if args.output else (default_profiles_dir() / f"{slug}.md")

    existed = target_path.is_file()
    existing_text = target_path.read_text(encoding="utf-8") if existed else ""
    meta, existing_upper, gotchas = parse_existing_profile(existing_text) if existed else ({}, None, [])

    computed_hash = args.charter_hash or compute_charter_hash(repo, args.base)
    charter_hashes: dict[str, str] = (
        {str(k): str(v) for k, v in meta["charter_hashes"].items()}
        if isinstance(meta.get("charter_hashes"), dict)
        else {}
    )
    branch_scopes: dict[str, object] | None = (
        json.loads(args.branch_scopes_json)
        if args.branch_scopes_json
        else (meta["branch_scopes"] if isinstance(meta.get("branch_scopes"), dict) else None)
    )

    if args.upper_file:
        uf = Path(args.upper_file)
        if not uf.is_file():
            print(f"[update-review-profile] 错误: 找不到上半区文件 {uf}", file=sys.stderr)
            return 2
        upper_zone = uf.read_text(encoding="utf-8").strip()
        effective_hash = computed_hash
        charter_hashes[args.base] = effective_hash
        for eb in args.extra_base:
            charter_hashes[eb] = compute_charter_hash(repo, eb)
    elif existing_upper:
        upper_zone = existing_upper
        effective_hash = args.charter_hash or str(meta.get("charter_hash") or computed_hash)
        if args.charter_hash or args.base not in charter_hashes:
            charter_hashes[args.base] = computed_hash
        for eb in args.extra_base:
            charter_hashes[eb] = compute_charter_hash(repo, eb)
    else:
        upper_zone = fallback_upper_zone(repo, args.base)
        effective_hash = computed_hash
        charter_hashes[args.base] = effective_hash
        for eb in args.extra_base:
            charter_hashes[eb] = compute_charter_hash(repo, eb)

    all_active_refs = list(dict.fromkeys([args.base, *args.extra_base, *charter_hashes.keys()]))
    pruned: list[str] = []
    if args.prune_stale and gotchas:
        gotchas, pruned = prune_stale_gotchas(repo, all_active_refs, gotchas)

    added: list[str] = []
    existing_norm = {g.lower() for g in gotchas}
    for raw in args.add_gotcha:
        clean = raw.strip().lstrip("-").strip()
        if not clean or clean.startswith("（暂无实战暗坑"):
            continue
        if clean.lower() in existing_norm:
            continue
        gotchas.append(clean)
        existing_norm.add(clean.lower())
        added.append(clean)

    gotchas = [g for g in gotchas if not g.startswith("（暂无实战暗坑")]

    trimmed_overflow = 0
    if args.max_gotchas > 0 and len(gotchas) > args.max_gotchas:
        trimmed_overflow = len(gotchas) - args.max_gotchas
        gotchas = gotchas[-args.max_gotchas :]

    rendered = assemble_profile(repo_name, effective_hash, charter_hashes, branch_scopes, upper_zone, gotchas)

    if args.dry_run:
        print(f"[update-review-profile] Dry-run -> {target_path}")
        print(rendered)
        return 0

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(rendered, encoding="utf-8")
    os.chmod(target_path, 0o600)

    summary = [f"charter_hash={effective_hash[:16]}"]
    if args.upper_file or not existed:
        summary.append("已刷新上半区")
    if added:
        summary.append(f"新增 {len(added)} 条暗坑")
    if pruned:
        summary.append(f"清理 {len(pruned)} 条过期引用")
    if trimmed_overflow:
        summary.append(f"滚动淘汰最早 {trimmed_overflow} 条（建议将高频通用红线晋升至项目 AGENTS.md）")
    print(f"[update-review-profile] 已写入 {target_path}（{', '.join(summary)}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env bash
# 将 PR 实测截图 / GIF / MP4 零污染上传到目标仓库的孤立分支 origin/pr-assets/<slug>，
# 输出锁定 commit SHA 的 GitHub ?raw=true 链接与双列 HTML 表格片段。
# 不会触碰当前工作区文件，也不会触发主仓的 pre-commit / pre-push 钩子。
set -euo pipefail

REPO_DIR="."
SLUG=""
REMOTE="origin"
BRANCH_PREFIX="pr-assets"
IMG_WIDTH="280"
SPECS=()

usage() {
  cat <<'EOF'
用法:
  upload-pr-assets.sh --slug <name> [--repo <dir>] [--remote origin] [--width 280] <file[=标题说明]>...

参数:
  --repo <dir>     目标 Git 仓库路径（默认当前目录）
  --slug <name>    资产分支后缀，推送到 <remote>/pr-assets/<slug>
  --remote <name>  远端名称（默认 origin）
  --width <px>     HTML 表格中图片显示宽度（默认 280）
  <file[=说明]>    本地媒体文件路径，可选用 `=` 附带表格标题说明（支持 .png/.jpg/.jpeg/.webp/.gif/.mp4/.mov）

示例:
  upload-pr-assets.sh --repo ./app-repo --slug auth-refactor-42 \
    "/tmp/shot1.png=1. 登录态核验通过" \
    "/tmp/shot2.png=2. 权限拦截生效"
EOF
}

die() {
  printf '[upload-pr-assets] 错误: %s\n' "$*" >&2
  exit 1
}

while [ $# -gt 0 ]; do
  case "$1" in
    --repo)
      [ $# -ge 2 ] || die "--repo 需要目录参数"
      REPO_DIR="$2"
      shift 2
      ;;
    --slug)
      [ $# -ge 2 ] || die "--slug 需要名称参数"
      SLUG="$2"
      shift 2
      ;;
    --remote)
      [ $# -ge 2 ] || die "--remote 需要远端名称"
      REMOTE="$2"
      shift 2
      ;;
    --width)
      [ $# -ge 2 ] || die "--width 需要像素数字"
      IMG_WIDTH="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      while [ $# -gt 0 ]; do
        SPECS+=("$1")
        shift
      done
      ;;
    -*)
      die "未知参数: $1（使用 --help 查看用法）"
      ;;
    *)
      SPECS+=("$1")
      shift
      ;;
  esac
done

[ -n "$SLUG" ] || die "必须指定 --slug <name>"
[[ "$SLUG" =~ ^[A-Za-z0-9._-]+$ ]] || die "--slug 只能包含字母、数字、点、下划线与连字符: $SLUG"
[ ${#SPECS[@]} -gt 0 ] || die "至少需要提供 1 个媒体文件"

REPO_ROOT=$(git -C "$REPO_DIR" rev-parse --show-toplevel 2>/dev/null) \
  || die "不是有效的 Git 仓库: $REPO_DIR"
REMOTE_URL=$(git -C "$REPO_ROOT" remote get-url "$REMOTE" 2>/dev/null) \
  || die "未找到远端 $REMOTE"

# 解析 GitHub host 与 owner/repo（支持 git@host:owner/repo.git 与 https://host/owner/repo.git）
GH_BASE=""
if [[ "$REMOTE_URL" =~ ^git@([^:]+):([^/]+/[^/]+)(\.git)?$ ]]; then
  HOST="${BASH_REMATCH[1]}"
  OWNER_REPO="${BASH_REMATCH[2]%.git}"
  GH_BASE="https://${HOST}/${OWNER_REPO}"
elif [[ "$REMOTE_URL" =~ ^https?://([^/]+)/([^/]+/[^/]+)(\.git)?$ ]]; then
  HOST="${BASH_REMATCH[1]}"
  OWNER_REPO="${BASH_REMATCH[2]%.git}"
  GH_BASE="https://${HOST}/${OWNER_REPO}"
else
  die "暂无法从远端地址解析 GitHub 仓库 URL: $REMOTE_URL"
fi

ASSET_BRANCH="${BRANCH_PREFIX}/${SLUG}"
TMP_WORK=$(mktemp -d "${TMPDIR:-/tmp}/pr-assets-${SLUG}.XXXXXX")

cleanup() {
  git -C "$REPO_ROOT" worktree remove --force "$TMP_WORK" >/dev/null 2>&1 || rm -rf "$TMP_WORK"
  git -C "$REPO_ROOT" branch -D "$ASSET_BRANCH" >/dev/null 2>&1 || true
}
trap cleanup EXIT

# 若本地残留同名临时分支先清理
git -C "$REPO_ROOT" branch -D "$ASSET_BRANCH" >/dev/null 2>&1 || true
git -C "$REPO_ROOT" worktree add --orphan -b "$ASSET_BRANCH" "$TMP_WORK" >/dev/null 2>&1

FILES=()
CAPTIONS=()
INDEX=0
for spec in "${SPECS[@]}"; do
  INDEX=$((INDEX + 1))
  if [[ "$spec" == *"="* ]]; then
    src_path="${spec%%=*}"
    caption="${spec#*=}"
  else
    src_path="$spec"
    caption="$(basename "$src_path")"
  fi
  [ -f "$src_path" ] || die "文件不存在: $src_path"

  base_name=$(basename "$src_path")
  # 统一转为安全文件名，加序号避免不同目录下同名文件互相覆盖
  safe_name=$(printf '%02d-%s' "$INDEX" "$base_name" | tr ' ' '-' | tr -cd 'A-Za-z0-9._-')
  cp "$src_path" "$TMP_WORK/$safe_name"
  FILES+=("$safe_name")
  CAPTIONS+=("$caption")
done

git -C "$TMP_WORK" add -- .
git -C "$TMP_WORK" commit --no-verify -m "chore(pr-assets): upload verification media for ${SLUG}" >/dev/null
SHA=$(git -C "$TMP_WORK" rev-parse HEAD)
git -C "$TMP_WORK" push --no-verify --force "$REMOTE" "$ASSET_BRANCH" >/dev/null 2>&1

printf '# Branch: %s @ %s\n' "$ASSET_BRANCH" "$SHA"
for i in "${!FILES[@]}"; do
  fname="${FILES[$i]}"
  cap="${CAPTIONS[$i]}"
  printf '# [%d] %s -> %s/blob/%s/%s?raw=true\n' "$((i + 1))" "$cap" "$GH_BASE" "$SHA" "$fname"
done

printf '\n<table>\n'
total=${#FILES[@]}
i=0
while [ "$i" -lt "$total" ]; do
  f1="${FILES[$i]}"
  c1="${CAPTIONS[$i]}"
  u1="${GH_BASE}/blob/${SHA}/${f1}?raw=true"

  if [ $((i + 1)) -lt "$total" ]; then
    f2="${FILES[$((i + 1))]}"
    c2="${CAPTIONS[$((i + 1))]}"
    u2="${GH_BASE}/blob/${SHA}/${f2}?raw=true"
    printf '  <thead>\n    <tr>\n      <th align="center" width="50%%">%s</th>\n      <th align="center" width="50%%">%s</th>\n    </tr>\n  </thead>\n' "$c1" "$c2"
    printf '  <tbody>\n    <tr>\n      <td align="center">\n'
    if [[ "$f1" =~ \.(mp4|mov|webm)$ ]]; then
      printf '        <a href="%s">▶ 查看录屏 %s</a>\n' "$u1" "$f1"
    else
      printf '        <img src="%s" width="%s" alt="%s" />\n' "$u1" "$IMG_WIDTH" "$c1"
    fi
    printf '      </td>\n      <td align="center">\n'
    if [[ "$f2" =~ \.(mp4|mov|webm)$ ]]; then
      printf '        <a href="%s">▶ 查看录屏 %s</a>\n' "$u2" "$f2"
    else
      printf '        <img src="%s" width="%s" alt="%s" />\n' "$u2" "$IMG_WIDTH" "$c2"
    fi
    printf '      </td>\n    </tr>\n  </tbody>\n'
  else
    printf '  <thead>\n    <tr>\n      <th align="center" colspan="2">%s</th>\n    </tr>\n  </thead>\n' "$c1"
    printf '  <tbody>\n    <tr>\n      <td align="center" colspan="2">\n'
    if [[ "$f1" =~ \.(mp4|mov|webm)$ ]]; then
      printf '        <a href="%s">▶ 查看录屏 %s</a>\n' "$u1" "$f1"
    else
      printf '        <img src="%s" width="%s" alt="%s" />\n' "$u1" "$IMG_WIDTH" "$c1"
    fi
    printf '      </td>\n    </tr>\n  </tbody>\n'
  fi
  i=$((i + 2))
done
printf '</table>\n'

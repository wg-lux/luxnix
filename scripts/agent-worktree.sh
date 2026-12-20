#!/usr/bin/env bash
# Create a Git worktree for one agent or contributor session and write the
# local .env that Devenv's secretspec provider needs before `devenv shell`
# can start there. See docs/agent_context.md#one-worktree-per-session.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: agent-worktree <branch> [--base <ref>] [--path <directory>]

Creates a new Git worktree for <branch> and writes its .env with HOME_DIR and
WORKING_DIR pointing at that worktree, so `devenv shell` works there at once.

  <branch>          Branch to check out. Created from --base when it does not
                    exist yet; an existing branch is checked out as is.
  --base <ref>      Start point for a new branch (default: origin/prototype).
                    Run `git fetch origin` first if it should be current.
  --path <dir>      Worktree directory (default: <checkout-parent>/luxnix-worktrees/<branch>
                    with "/" in the branch name replaced by "-").

The directory must not exist yet and must not be below /tmp: deployment
sources must be durable checkouts (docs/deployment-guide.md).
Remove a finished worktree with `git worktree remove <dir>`.
EOF
}

die() {
  printf 'agent-worktree: %s\n' "$1" >&2
  exit 1
}

branch=""
base="origin/prototype"
target=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    -h | --help)
      usage
      exit 0
      ;;
    --base)
      [ "$#" -ge 2 ] || die "--base needs a ref"
      base="$2"
      shift 2
      ;;
    --path)
      [ "$#" -ge 2 ] || die "--path needs a directory"
      target="$2"
      shift 2
      ;;
    -*)
      die "unknown option: $1 (see --help)"
      ;;
    *)
      [ -z "$branch" ] || die "only one branch name is accepted"
      branch="$1"
      shift
      ;;
  esac
done

[ -n "$branch" ] || {
  usage >&2
  exit 2
}
git check-ref-format --branch "$branch" >/dev/null 2>&1 || die "invalid branch name: $branch"

# The main checkout owns the worktree list, even when called from a worktree.
common_dir=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) ||
  die "run this inside a LuxNix checkout"
main_checkout=$(dirname "$common_dir")

if [ -z "$target" ]; then
  target="$(dirname "$main_checkout")/luxnix-worktrees/${branch//\//-}"
fi

target_abs=$(realpath -m "$target")
[ ! -e "$target_abs" ] || die "$target_abs already exists; choose another --path or remove it first"

case "$target_abs/" in
  /tmp/* | /var/tmp/*)
    die "refusing $target_abs: worktrees below /tmp must not become deployment sources"
    ;;
esac
mkdir -p "$(dirname "$target_abs")"

if git -C "$main_checkout" show-ref --verify --quiet "refs/heads/$branch"; then
  git -C "$main_checkout" worktree add "$target_abs" "$branch"
else
  git -C "$main_checkout" rev-parse --verify --quiet "$base^{commit}" >/dev/null ||
    die "base ref not found: $base (run git fetch origin?)"
  git -C "$main_checkout" worktree add -b "$branch" "$target_abs" "$base"
fi

# Same two keys the devenv.nix enterShell hook writes; the file is git-ignored.
(
  umask 077
  printf 'HOME_DIR=%s\nWORKING_DIR=%s\n' "$HOME" "$target_abs" >"$target_abs/.env"
)

cat <<EOF

Worktree ready: $target_abs (branch $branch)
Wrote $target_abs/.env with HOME_DIR and WORKING_DIR.

Next steps:
  cd $target_abs
  devenv shell              # agents: SECRETSPEC_REASON="<why>" devenv shell ...

When the session is finished:
  git -C $main_checkout worktree remove $target_abs
EOF

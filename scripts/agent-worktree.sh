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

[ -n "${HOME:-}" ] || die "HOME is not set; it is needed for the worktree's .env"

target_abs=$(realpath -m "$target")
[ ! -e "$target_abs" ] || die "$target_abs already exists; choose another --path or remove it first"

# Check the path as given and with symlinks resolved, also where /tmp itself
# is a symlink (for example /private/tmp on macOS).
tmp_roots=(/tmp /var/tmp)
for root in /tmp /var/tmp; do
  tmp_roots+=("$(realpath -m "$root")")
done
for candidate in "$(realpath -ms "$target")" "$target_abs"; do
  for root in "${tmp_roots[@]}"; do
    case "$candidate/" in
      "$root"/*)
        die "refusing $candidate: worktrees below /tmp must not become deployment sources"
        ;;
    esac
  done
done

if git -C "$main_checkout" show-ref --verify --quiet "refs/heads/$branch"; then
  start_ref="refs/heads/$branch"
else
  git -C "$main_checkout" rev-parse --verify --quiet "$base^{commit}" >/dev/null ||
    die "base ref not found: $base (run git fetch origin?)"
  start_ref="$base"
fi
start_oid=$(git -C "$main_checkout" rev-parse --verify "$start_ref^{commit}")
# The helper owns .env in the new worktree; never overwrite a committed one.
if git -C "$main_checkout" cat-file -e "$start_ref:.env" 2>/dev/null; then
  die "$start_ref tracks a .env file; refusing to overwrite it"
fi

mkdir -p "$(dirname "$target_abs")"
if [ "$start_ref" = "refs/heads/$branch" ]; then
  git -C "$main_checkout" worktree add "$target_abs" "$branch"
else
  git -C "$main_checkout" worktree add -b "$branch" "$target_abs" "$base"
fi

# Same two keys the devenv.nix enterShell hook writes; the file is git-ignored.
if ! (
  umask 077
  printf 'HOME_DIR=%s\nWORKING_DIR=%s\n' "$HOME" "$target_abs" >"$target_abs/.env"
); then
  git -C "$main_checkout" worktree remove --force "$target_abs" ||
    printf 'agent-worktree: also failed to remove %s; remove it by hand\n' "$target_abs" >&2
  if [ "$start_ref" != "refs/heads/$branch" ]; then
    # This run created the branch; drop it so a retry honours --base, but
    # only while it still points at the start commit (never lose commits).
    git -C "$main_checkout" update-ref -d "refs/heads/$branch" "$start_oid" ||
      printf 'agent-worktree: also failed to delete branch %s; delete it by hand\n' "$branch" >&2
  fi
  die "failed to write $target_abs/.env; removed the new worktree"
fi

printf '\nWorktree ready: %s (branch %s)\n' "$target_abs" "$branch"
printf 'Wrote %s/.env with HOME_DIR and WORKING_DIR.\n\n' "$target_abs"
printf 'Next steps:\n  cd %q\n' "$target_abs"
printf '  devenv shell              # agents: SECRETSPEC_REASON="<why>" devenv shell ...\n\n'
printf 'When the session is finished:\n  git -C %q worktree remove %q\n' "$main_checkout" "$target_abs"

# Executed as the application account, never as root. The activation watchdog
# retains both Nix closures. Only mutable package state needs a local copy.
set -euo pipefail
umask 077
root=$1
venv=$2
action=$3
id=$4
[[ $id =~ ^[0-9a-f]{24}$ ]] || exit 2
stamp=$root/.wheel-install.sha256
backup=$venv.rollback-$id
exec 9>"$root/.wheel-install.lock"
flock -w 90 9
case "$action" in
  save)
    mkdir -m 700 -- "$backup"
    trap 'rm -rf -- "$backup"' ERR
    test -s "$stamp"
    cp -- "$stamp" "$backup/stamp"
    if ! grep -q '^store:/' "$stamp"; then
      grep -Eq '^[0-9a-f]{64}$' "$stamp"
      test -x "$venv/bin/python"
      test ! -L "$venv"
      cp -a --reflink=auto -- "$venv" "$backup/runtime"
    fi
    touch "$backup/ready"
    trap - ERR
    ;;
  restore)
    test -f "$backup/ready"
    if [[ -d $backup/runtime ]]; then
      if [[ -e $venv ]]; then
        mv -T -- "$venv" "$backup/failed"
      fi
      mv -T -- "$backup/runtime" "$venv"
    fi
    cp -- "$backup/stamp" "$stamp.$id"
    mv -T -- "$stamp.$id" "$stamp"
    ;;
  discard)
    rm -rf -- "$backup"
    ;;
  *) exit 2 ;;
esac

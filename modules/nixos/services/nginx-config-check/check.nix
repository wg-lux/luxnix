# Build-time `nginx -t` for a rendered nginx configuration.
#
# Returns a derivation that builds only if the given nginx binary accepts the
# configuration in test mode. Used by ./default.nix (per host, through
# `system.checks`) and by tests/nixtest/nginx_config_check.nix.
#
# Runtime resources that cannot exist in the build sandbox are replaced:
#   * file-path *arguments* of TLS directives point at throwaway material;
#   * writable runtime paths (pid, logs, temp/cache dirs) move below a
#     scratch root, and the compiled-in /var/log/nginx is redirected there;
#   * bind()/listen() are no-ops, because the sandbox user cannot bind
#     privileged ports or host addresses and sockets are not configuration.
# Structure is never rewritten, so syntax errors are never masked and the
# line numbers nginx reports match the original configuration file.
{ pkgs }:
let
  rewriteScript = pkgs.writeText "nginx-config-check-rewrite.pl" ''
    # Usage: perl rewrite.pl FIXTURE_DIR RUNTIME_ROOT < nginx.conf > out.conf
    use strict;
    use warnings;
    my ($fx, $root) = @ARGV;
    # A path argument this check may substitute: absolute and outside the store.
    my $p = qr{(?!/nix/store/)/[^;\s'"]+};
    # Directive name boundary: not preceded by a name character.
    my $b = qr{(?<![\w-])};
    my $tls = qr{(?:proxy_|grpc_|uwsgi_)?};
    while (my $line = <STDIN>) {
      $line =~ s{$b(''${tls}ssl_certificate_key)(\s+)$p}{$1$2$fx/key.pem}g;
      $line =~ s{$b(''${tls}ssl_certificate)(\s+)$p}{$1$2$fx/cert.pem}g;
      $line =~ s{$b(ssl_client_certificate|''${tls}ssl_trusted_certificate)(\s+)$p}{$1$2$fx/cert.pem}g;
      $line =~ s{$b(''${tls}ssl_crl)(\s+)$p}{$1$2$fx/crl.pem}g;
      # Writable runtime paths are relocated below RUNTIME_ROOT.
      $line =~ s{$b(pid|error_log|access_log|\w+_temp_path|\w+_cache_path)(\s+)($p)}{$1$2$root$3}g;
      print $line;
    }
  '';

  noBindShim = pkgs.runCommandCC "nginx-config-check-nobind" { } ''
    cat > nobind.c <<'EOF'
    #include <sys/socket.h>
    int bind(int fd, const struct sockaddr *addr, socklen_t len) { (void)fd; (void)addr; (void)len; return 0; }
    int listen(int fd, int backlog) { (void)fd; (void)backlog; return 0; }
    EOF
    mkdir -p "$out/lib"
    $CC -shared -fPIC -o "$out/lib/libnobind.so" nobind.c
  '';
in
{
  # Identifies the configuration in the derivation name and failure message.
  name,
  # Path of the nginx executable that will run the configuration.
  nginx,
  # The rendered configuration file. Alternatively pass `execStart`, the
  # nginx.service ExecStart string containing `-c '<file>'`.
  configFile ? null,
  execStart ? null,
}:
assert (configFile == null) != (execStart == null);
pkgs.runCommandLocal "nginx-config-check-${name}"
  {
    nativeBuildInputs = [
      pkgs.openssl
      pkgs.perl
    ];
    inherit nginx;
    checkName = name;
    configFile = if configFile == null then "" else configFile;
    execStart = if execStart == null then "" else execStart;
  }
  ''
    set -euo pipefail

    if [ -z "$configFile" ]; then
      configFile=$(printf '%s\n' "$execStart" | sed -n "s/.* -c '\([^']*\)'.*/\1/p")
    fi
    if [ -z "$configFile" ] || [ ! -f "$configFile" ]; then
      echo "nginx-config-check: cannot locate the rendered nginx.conf (ExecStart: $execStart)" >&2
      exit 1
    fi

    work=$TMPDIR/nginx-config-check
    fx=$work/fixtures
    root=$work/root
    mkdir -p "$fx" "$root/var/log/nginx"

    # Throwaway TLS material standing in for host secrets and certificates.
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
      -subj /CN=nginx-config-check -days 1 \
      -keyout "$fx/key.pem" -out "$fx/cert.pem" 2>/dev/null
    : > "$fx/index.txt"
    cat > "$fx/ca.cnf" <<EOF
    [ ca ]
    default_ca = check
    [ check ]
    database = $fx/index.txt
    default_md = sha256
    default_crl_days = 1
    EOF
    openssl ca -batch -gencrl -config "$fx/ca.cnf" \
      -keyfile "$fx/key.pem" -cert "$fx/cert.pem" -out "$fx/crl.pem" 2>/dev/null

    perl ${rewriteScript} "$fx" "$root" < "$configFile" > "$work/nginx.conf"

    # Create parent directories for relocated runtime paths.
    grep -oE "$root/[^;[:space:]'\"]+" "$work/nginx.conf" | sort -u | while read -r path; do
      case "$path" in
        */) mkdir -p "$path" ;;
        *) mkdir -p "$(dirname "$path")" ;;
      esac
    done

    if ! LD_PRELOAD="${pkgs.libredirect}/lib/libredirect.so ${noBindShim}/lib/libnobind.so" \
      NIX_REDIRECTS="/var/log/nginx/=$root/var/log/nginx/" \
      "$nginx" -t -q -p "$root/" -e "$root/var/log/nginx/error.log" -c "$work/nginx.conf"; then
      {
        echo
        echo "nginx-config-check: 'nginx -t' rejected the nginx configuration of $checkName."
        echo "Line numbers refer to $configFile (only file-path arguments were substituted)."
        echo "Activating this configuration would leave nginx.service failed."
      } >&2
      exit 1
    fi

    touch "$out"
  ''

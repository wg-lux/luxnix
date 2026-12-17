# Regression test for modules/nixos/services/nginx-config-check.
#
# Exposed as the `nginx-config-check` flake check. Not named *_test.nix, so
# the eval-only nixtest autodiscovery does not import it: both cases build
# derivations.
#
#   valid       uses every runtime resource the check substitutes (TLS files,
#               CRL, logs, pid, temp paths, privileged and host-specific
#               listens) and must build.
#   brokenQuote reproduces the 2026-12-04 gc-02 activation failure: an
#               lx-annotate `/index.html` location whose `#` commented out the
#               rest of the line. gixy accepted it; the check must reject it
#               with nginx's own parse error.
{ pkgs, repoRoot }:
let
  mkNginxConfigCheck = import (repoRoot + "/modules/nixos/services/nginx-config-check/check.nix") {
    inherit pkgs;
  };
  nginx = "${pkgs.nginx}/bin/nginx";

  mkConfig =
    name: indexLocation:
    pkgs.writeText "${name}-nginx.conf" ''
      pid /run/nginx/nginx.pid;
      error_log stderr;
      daemon off;
      events {
      }
      http {
        access_log /var/log/nginx/access-custom.log;
        client_body_temp_path /var/cache/nginx/client_body;
        server {
          listen 0.0.0.0:80;
          listen 10.255.0.1:8080;
          server_name example.invalid;
          return 301 https://$host$request_uri;
        }
        server {
          listen 0.0.0.0:443 ssl;
          listen [::0]:443 ssl;
          server_name example.invalid;
          ssl_certificate /var/lib/example-ssl/server.crt;
          ssl_certificate_key /var/lib/example-ssl/server.key;
          ssl_client_certificate /var/lib/example-ssl/client-ca.crt;
          ssl_crl /var/lib/example-ssl/client.crl;
          ssl_verify_client optional;
          location / {
            proxy_pass http://127.0.0.1:8117;
          }
          location /index.html {
            ${indexLocation}
          }
        }
      }
    '';

  valid = mkNginxConfigCheck {
    name = "test-valid";
    inherit nginx;
    configFile = mkConfig "valid" ''expires 0; add_header Cache-Control "no-cache, must-revalidate";'';
  };

  brokenQuote = pkgs.testers.testBuildFailure (mkNginxConfigCheck {
    name = "test-broken-quote";
    inherit nginx;
    configFile = mkConfig "broken-quote" "expires 0; add_header Cache-Control #no-cache,must-revalidate';";
  });
in
pkgs.runCommandLocal "nginx-config-check-tests" { } ''
  set -euo pipefail
  test -e ${valid}
  grep -F 'unexpected "}"' ${brokenQuote}/testBuildFailure.log
  grep -F "'nginx -t' rejected the nginx configuration of test-broken-quote" ${brokenQuote}/testBuildFailure.log
  touch "$out"
''

# Value of options.luxnix.vault; defaults derive from the shared context.
{
  lib,
  config,
  ctx,
  ...
}:
with lib;
with lib.luxnix;
let
  inherit (ctx)
    adminName
    runtimeEnvironmentFile
    runtimeTokenFile
    runtimeStatusFile
    serverCfg
    vaultCli
    serverUnit
    serverStoragePath
    hubSecretFetch
    ;
  sensitiveGroup = config.luxnix.generic-settings.sensitiveServiceGroupName;
  siteFqdn = config.luxnix.vault.client.hubPki.commonName;
in
{
  enable = mkEnableOption "the LuxNix secrets client and server configuration (backend: Vault or OpenBao)";
  backend = mkOption {
    type = types.enum [
      "vault"
      "openbao"
    ];
    default = "vault";
    description = ''
      Secrets server product behind this module; a supported configuration choice,
      not a transitional state. "vault" runs HashiCorp Vault; "openbao" runs the hub
      server as luxnix.openbao (separate /var/lib/openbao state). Every client and
      hub tool calls the selected product only through the central handles
      clientPackage, serverUnit, serverStoragePath and client.fetchSecretScript;
      options, file handles, client unit names and the VAULT_* runtime contract are
      identical for both. A hub and its sites always use the same backend, endpoint
      and CA pin; only one server is authoritative (docs/openbao.md).
    '';
  };
  clientPackage = mkOption {
    type = types.package;
    default = vaultCli;
    readOnly = true;
    description = "Package whose bin/vault is the client CLI of the selected backend. Consumers must use this instead of naming a product package.";
  };
  serverStoragePath = mkOption {
    type = types.str;
    default = serverStoragePath;
    readOnly = true;
    description = "State directory of the hub secrets server for the selected backend.";
  };
  serverUnit = mkOption {
    type = types.str;
    default = serverUnit;
    readOnly = true;
    description = "systemd unit of the hub secrets server for the selected backend.";
  };
  dir = mkOption {
    default = "${config.luxnix.generic-settings.secretDir}/vault";
    type = types.str;
    description = "The directory where local secret files of this module are stored";
  };

  adminPasswordFile = mkOption {
    default = "${config.luxnix.vault.dir}/SCRT_local_password_${adminName}_password";
    type = types.str;
    description = "The path to the admin password file";
  };

  adminPasswordHashedFile = mkOption {
    default = "${config.luxnix.vault.adminPasswordFile}_hash";
    type = types.str;
    description = "The path to the admin password hashed file";
  };

  key = mkOption {
    default = "${config.luxnix.generic-settings.secretDir}/.key";
    type = types.str;
    description = "The path to the key file";
  };

  psk = mkOption {
    default = "${config.luxnix.generic-settings.secretDir}/.psk";
    type = types.str;
    description = "The path to the psk file";
  };

  client = mkOption {
    type = types.submodule {
      options = {
        enable = mkOption {
          type = types.bool;
          default = true;
          description = "Enable runtime secrets-client bootstrap for systemd services.";
        };

        allowOffline = mkOption {
          type = types.bool;
          default = false;
          description = ''
            Allow activation to continue when the secrets server is temporarily unreachable.
            Services may reuse already deployed secret files, but initial
            provisioning still fails when a required local secret is absent.
          '';
        };

        address = mkOption {
          type = types.nullOr types.str;
          default = null;
          description = "Secrets server address exported as VAULT_ADDR (read by both backends).";
        };

        caCertFile = mkOption {
          type = types.nullOr types.path;
          default = null;
          description = "Optional CA certificate exported as VAULT_CACERT.";
        };

        environmentFile = mkOption {
          type = types.nullOr types.path;
          default = null;
          description = "Optional existing environment file loaded before secrets-server auth bootstrap.";
        };

        runtimeEnvironmentFile = mkOption {
          type = types.str;
          default = runtimeEnvironmentFile;
          readOnly = true;
          description = "Generated runtime environment file containing VAULT_ADDR and VAULT_TOKEN.";
        };

        runtimeTokenFile = mkOption {
          type = types.str;
          default = runtimeTokenFile;
          readOnly = true;
          description = "Generated runtime token file used by LuxNix systemd services.";
        };

        runtimeStatusFile = mkOption {
          type = types.str;
          default = runtimeStatusFile;
          readOnly = true;
          description = "Generated non-secret secrets-client status file used for operator diagnostics.";
        };

        auth = mkOption {
          type = types.submodule {
            options = {
              method = mkOption {
                type = types.enum [
                  "none"
                  "tokenFile"
                  "approle"
                ];
                default = "none";
                description = "Secrets-server auth method used for system services.";
              };

              tokenFile = mkOption {
                type = types.nullOr types.path;
                default = null;
                description = "Root-readable file containing a secrets-server token.";
              };

              roleIdFile = mkOption {
                type = types.nullOr types.path;
                default = null;
                description = "Root-readable file containing an AppRole role_id.";
              };

              secretIdFile = mkOption {
                type = types.nullOr types.path;
                default = null;
                description = "Root-readable file containing an AppRole secret_id.";
              };

              deferUntilProvisioned = mkOption {
                type = types.bool;
                default = false;
                description = ''
                  Temporarily skip vault-auth-setup without failing system
                  activation while initial AppRole enrollment is incomplete.
                  This does not let lx-annotate start without its secrets.
                  Disable this option after the first successful login so
                  subsequent authentication failures remain strict.
                '';
              };
            };
          };
          default = { };
          description = "Secrets-server authentication bootstrap for LuxNix systemd services.";
        };
        hubSite = mkOption {
          type = types.submodule {
            options = {
              enable = mkEnableOption "the standard hub-site client settings (address, CA pin, credential files, hub PKI)";
              address = mkOption {
                type = types.strMatching "https://.+";
                default = "https://vault.endo-reg.net:8200";
                description = "Hub secrets server endpoint; becomes client.address.";
              };
              auth = mkOption {
                type = types.enum [
                  "approle"
                  "token"
                ];
                default = "approle";
                description = ''
                  approle: enrollment bundle from luxnix-vault-enroll-hub-site; every fetch logs
                  in for a short-lived token. token: one renewable per-host token from
                  luxnix-vault-issue-site-token, installed with luxnix-vault-install-site-token.
                '';
              };
              credentialDirectory = mkOption {
                type = types.strMatching "/[^[:space:]]+";
                default = "/etc/secrets/vault/hub-pki";
                description = "Protected directory holding the CA pin and this host's hub credentials.";
              };
            };
          };
          default = { };
          description = ''
            One-switch site configuration. Sets defaults only; any explicit
            luxnix.vault.client.* value still wins.
          '';
        };
        secrets = mkOption {
          type = types.attrsOf (
            types.submodule (
              { name, config, ... }:
              {
                options = {
                  scope = mkOption {
                    type = types.enum [
                      "shared"
                      "host"
                    ];
                    default = "shared";
                    description = "shared: one record for every enrolled host. host: a record only this host may read.";
                  };
                  kvPath = mkOption {
                    type = types.strMatching "[A-Za-z0-9_-]+(/[A-Za-z0-9_.-]+)*";
                    default = if config.scope == "host" then "hosts/${siteFqdn}/${name}" else "shared/${name}";
                    description = "Path below hubPki.kvMountPath; the default is what enrolled site policies grant.";
                  };
                  field = mkOption {
                    type = types.strMatching "[A-Za-z0-9_.-]+";
                    default = "value";
                    description = "KV field holding the secret.";
                  };
                  path = mkOption {
                    type = types.strMatching "/[^[:space:]]+";
                    default = "/etc/secrets/vault/hub/${name}";
                    description = "Deployed file handle consumers reference (for example a secretspec *_FILE variable).";
                  };
                  owner = mkOption {
                    type = types.str;
                    default = "root";
                    description = "File owner.";
                  };
                  group = mkOption {
                    type = types.str;
                    default = sensitiveGroup;
                    description = "File group.";
                  };
                  mode = mkOption {
                    type = types.strMatching "0[0-7]{3}";
                    default = "0640";
                    description = "File mode.";
                  };
                  stripNewlines = mkOption {
                    type = types.bool;
                    default = true;
                    description = "Remove newlines (single-line secrets). Disable for PEM or multi-line content.";
                  };
                  required = mkOption {
                    type = types.bool;
                    default = true;
                    description = "Fail delivery while the hub holds no such record. Optional secrets are skipped until published.";
                  };
                  restartUnits = mkOption {
                    type = types.listOf (types.strMatching "[A-Za-z0-9@_.:-]+\\.(service|target)");
                    default = [ ];
                    description = "Units restarted (only if active) after a changed value was deployed; they are ordered after first delivery.";
                  };
                };
              }
            )
          );
          default = { };
          example = {
            smtp_password.restartUnits = [ "postfix.service" ];
          };
          description = ''
            Secrets this host fetches from the hub KV with its own scoped token. Publish
            them on the hub with luxnix-vault-publish-secret. The last accepted value
            stays deployed while the hub is unreachable or sealed.
          '';
        };
        fetchSecretScript = mkOption {
          type = types.functionTo types.str;
          default = hubSecretFetch;
          readOnly = true;
          description = ''
            Builds a roles.managed-secrets customScript generator that fetches one hub KV
            field ({ name, kvPath, field, stripNewlines ? false, emptyWhenUnavailable ? false })
            with the selected backend's client and last-accepted-value handling.
          '';
        };
        refreshInterval = mkOption {
          type = types.str;
          default = "15min";
          description = "How often declared hub secrets are re-fetched (systemd time span).";
        };
        hubPki = mkOption {
          type = types.submodule {
            options = {
              enable = mkOption {
                type = types.bool;
                default = false;
                description = "Issue and renew this site's hub-transfer client identity from the hub secrets server.";
              };
              mountPath = mkOption {
                type = types.strMatching "[A-Za-z0-9_-]+";
                default = "lx-hub-pki";
                description = "Hub PKI mount containing the enrolled site role.";
              };
              roleName = mkOption {
                type = types.strMatching "[A-Za-z0-9_-]+";
                default = "site-${
                  lib.replaceStrings [ "." "-" ] [ "_" "_" ] "${config.networking.hostName}.intern"
                }";
                description = "Per-site hub PKI role created by luxnix-vault-enroll-hub-site.";
              };
              commonName = mkOption {
                type = types.str;
                default = "${config.networking.hostName}.intern";
                description = "Exact DNS identity requested for the site-node client certificate.";
              };
              ttl = mkOption {
                type = types.str;
                default = "720h";
                description = "Requested client-certificate lifetime.";
              };
              renewBeforeSeconds = mkOption {
                type = types.ints.positive;
                default = 7 * 24 * 60 * 60;
                description = "Renew the client certificate when less than this lifetime remains.";
              };
              certificateFile = mkOption {
                type = types.str;
                default = "/var/lib/lx-annotate/hub-pki/client.crt";
                description = "Atomic runtime path for the issued client certificate.";
              };
              keyFile = mkOption {
                type = types.str;
                default = "/var/lib/lx-annotate/hub-pki/client.key";
                description = "Atomic runtime path for the issued client private key.";
              };
              caCertificateFile = mkOption {
                type = types.str;
                default = "/var/lib/lx-annotate/hub-pki/client-ca.pem";
                description = "Atomic runtime path for the issuing client CA certificate.";
              };
              kvMountPath = mkOption {
                type = types.strMatching "[A-Za-z0-9_-]+";
                default = "lx-hub-secrets";
                description = "Hub KV v2 mount containing this site's request-authentication secret.";
              };
              nodeSecretFile = mkOption {
                type = types.str;
                default = "/etc/secrets/vault/hub-pki/source-node-secret";
                description = "Runtime path for the hub-delivered NetworkNode request-authentication secret.";
              };
              recipientPublicKeyFile = mkOption {
                type = types.str;
                default = "/etc/secrets/vault/hub-pki/hub-recipient-current.pub.pem";
                description = "Atomic runtime path for the hub-delivered central-hub X25519 public recipient key.";
              };
              recipientPublicKeyKvPath = mkOption {
                type = types.strMatching "[A-Za-z0-9_/-]+";
                default = "hub/envelope-recipient/current";
                description = "Hub KV v2 path containing only the central-hub X25519 public recipient key.";
              };
              oidcClientSecretKvPath = mkOption {
                type = types.strMatching "[A-Za-z0-9_/-]+";
                default = "oidc/endoregdb-api";
                description = "Hub KV v2 path of the shared Keycloak client secret (field client_secret).";
              };
            };
          };
          default = { };
          description = "Hub-issued LX-Annotate outbound hub-transfer identity.";
        };
      };
    };
    default = { };
    description = "Secrets-client configuration used by secret-provisioning services; identical for both backends.";
  };

  server = mkOption {
    type = types.submodule {
      options = {
        enable = mkOption {
          type = types.bool;
          default = false;
          description = "Run the hub secrets server of the selected backend (HashiCorp Vault or OpenBao) with integrated Raft storage.";
        };
        bindAddress = mkOption {
          type = types.str;
          default = "127.0.0.1:8200";
          description = "Secrets server TCP listener address. Restrict non-loopback listeners with the host firewall.";
        };
        apiAddress = mkOption {
          type = types.str;
          default = "https://127.0.0.1:8200";
          description = "Canonical HTTPS API address advertised by the secrets server.";
        };
        clusterAddress = mkOption {
          type = types.str;
          default = "https://127.0.0.1:8201";
          description = "Canonical HTTPS Raft cluster address advertised by the secrets server.";
        };
        nodeId = mkOption {
          type = types.strMatching "[A-Za-z0-9._-]+";
          default = config.networking.hostName;
          description = "Stable integrated-storage node identifier of the secrets server.";
        };
        storagePath = mkOption {
          type = types.path;
          default = "/var/lib/vault";
          description = "Raft storage path of the vault backend (barrier-encrypted). The openbao backend always uses /var/lib/openbao; read serverStoragePath for the effective path.";
        };
        tlsCertFile = mkOption {
          type = types.nullOr types.path;
          default = null;
          description = "Runtime PEM server certificate; must not contain private material in the Nix store.";
        };
        tlsKeyFile = mkOption {
          type = types.nullOr types.path;
          default = null;
          description = "Runtime PEM server private key; must remain outside the Nix store.";
        };
        caCertFile = mkOption {
          type = types.nullOr types.path;
          default = null;
          description = "Optional CA used by local provisioning clients to verify the secrets server certificate.";
        };
        managedTls = mkOption {
          type = types.submodule {
            options = {
              enable = mkOption {
                type = types.bool;
                default = false;
                description = "Create one persistent local CA and renew only the CA-signed secrets server leaf.";
              };
              encryptedStorage = mkEnableOption "Mount a manually unlocked luxnix-vault-pki LUKS mapping before accessing server TLS material";
              stateDirectory = mkOption {
                type = types.str;
                default = "/var/lib/luxnix-vault-pki";
                description = "Root-only persistent directory containing the secrets server CA and leaf material.";
              };
              caKeyFile = mkOption {
                type = types.str;
                default = "${serverCfg.managedTls.stateDirectory}/ca.key";
                description = "Persistent root-only secrets server CA key; it is never automatically replaced.";
              };
              caCommonName = mkOption {
                type = types.str;
                default = "LuxNix Vault Server CA";
                description = "Common name used only when initially creating the stable secrets server CA.";
              };
              serverCommonName = mkOption {
                type = types.str;
                default = "vault.endo-reg.net";
                description = "Common name of renewed secrets server leaf certificates.";
              };
              dnsNames = mkOption {
                type = types.listOf types.str;
                default = [ ];
                description = "DNS subject alternative names required in every secrets server leaf.";
              };
              ipAddresses = mkOption {
                type = types.listOf types.str;
                default = [ ];
                description = "IP subject alternative names required in every secrets server leaf.";
              };
              caValidityDays = mkOption {
                type = types.ints.positive;
                default = 3650;
                description = "Validity of the CA when it is first created; CA renewal is always manual.";
              };
              leafValidityDays = mkOption {
                type = types.ints.positive;
                default = 90;
                description = "Validity of each automatically renewed secrets server leaf.";
              };
              renewBeforeDays = mkOption {
                type = types.ints.positive;
                default = 14;
                description = "Renew a secrets server leaf this many days before expiry; never renew the CA automatically.";
              };
            };
          };
          default = { };
          description = "Stable local CA and renewable server-leaf lifecycle for secrets server TLS.";
        };
        hubPki = mkOption {
          type = types.submodule {
            options = {
              enable = mkOption {
                type = types.bool;
                default = false;
                description = "Expose fail-closed tooling and CA publication for LX-Annotate hub-transfer mTLS.";
              };
              mountPath = mkOption {
                type = types.strMatching "[A-Za-z0-9_-]+";
                default = "lx-hub-pki";
                description = "Hub PKI secrets-engine mount used exclusively for hub-transfer client identities.";
              };
              kvMountPath = mkOption {
                type = types.strMatching "[A-Za-z0-9_-]+";
                default = "lx-hub-secrets";
                description = "Hub KV v2 mount used for per-site request-authentication secrets.";
              };
              sharedIdentityCenters = mkOption {
                type = types.listOf (types.strMatching "[A-Za-z0-9_-]+");
                default = [ ];
                description = ''
                  Center keys whose site nodes share one pseudonymization salt published once
                  (compare-and-set) at <kvMountPath>/centers/<key>/identity. Site policies are
                  granted read access to their own center path only. Empty by default; listing
                  a center never replaces an existing secret and never affects other centers.
                '';
              };
              siteTokenPeriod = mkOption {
                type = types.str;
                default = "768h";
                description = ''
                  Renewal period of per-host tokens issued by luxnix-vault-issue-site-token
                  for clients using auth.method = "tokenFile". A host that does not renew
                  within this period loses access and needs a new token.
                '';
              };
              clientRoleName = mkOption {
                type = types.strMatching "[A-Za-z0-9_-]+";
                default = "lx-hub-site-node";
                description = "Hub PKI role that issues client-only site-node certificates.";
              };
              caCommonName = mkOption {
                type = types.str;
                default = "LuxNix LX-Annotate Hub Transfer Client CA";
                description = "Subject common name for the internal hub-transfer client CA.";
              };
              allowedDnsSuffix = mkOption {
                type = types.str;
                default = "intern";
                description = "DNS suffix allowed in issued site-node client certificate names.";
              };
              maxTtl = mkOption {
                type = types.str;
                default = "87600h";
                description = "Maximum lifetime of the internal transfer CA.";
              };
              clientTtl = mkOption {
                type = types.str;
                default = "720h";
                description = "Maximum lifetime of issued site-node client certificates.";
              };
              caCertificateFile = mkOption {
                type = types.str;
                default = "/var/lib/lx-annotate/hub-pki/client-ca.pem";
                description = "Atomic runtime publication path consumed by the hub Nginx client-certificate verifier.";
              };
              recipientPublicKeyFile = mkOption {
                type = types.str;
                default = "/etc/secrets/vault/hub-pki/hub-recipient-current.pub.pem";
                description = "Operator-provisioned central-hub X25519 public recipient key published to authenticated site nodes; the corresponding private key never enters a hub site policy.";
              };
              recipientPublicKeyKvPath = mkOption {
                type = types.strMatching "[A-Za-z0-9_/-]+";
                default = "hub/envelope-recipient/current";
                description = "Hub KV v2 path containing only the current central-hub envelope recipient public key.";
              };
              oidcClientSecretKvPath = mkOption {
                type = types.strMatching "[A-Za-z0-9_/-]+";
                default = "oidc/endoregdb-api";
                description = ''
                  Hub KV v2 path of the shared Keycloak client secret. Every reconciled site
                  policy may read it; only the custodian publishes it with
                  luxnix-vault-publish-oidc-client-secret, never the reconciler.
                '';
              };
            };
          };
          default = { };
          description = "Hub-backed LX-Annotate hub-transfer PKI configuration.";
        };
      };
    };
    default = { };
    description = "Hub secrets server (selected backend) and service-specific PKI configuration.";
  };
}

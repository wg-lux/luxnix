args@{
  config,
  inputs,
  lib,
  pkgs,
  cfg,
  sslCfg,
  lxAnnotateRuntime,
  ...
}:
let
  inherit (lib)
    mkAfter
    mkDefault
    mkForce
    mkIf
    mkMerge
    optionalAttrs
    optionalString
    ;

  appServices = import ../../../../lib/module/application-services.nix { inherit lib; };
  # Derived host policy and runtime paths.
  runtime = lxAnnotateRuntime;
  llmWorkerMode = if cfg.runtime.llm.enable then cfg.runtime.llmInferenceWorker.mode else "manual";
  useLocalOllama =
    cfg.runtime.llm.enable
    && cfg.runtime.llm.provider == "ollama"
    && builtins.elem cfg.runtime.llm.baseUrl [
      "http://127.0.0.1:11434"
      "http://127.0.0.1:11434/"
      "http://[::1]:11434"
      "http://[::1]:11434/"
    ];
  inherit (runtime.identities)
    endoreg-service-user-name
    endoreg-service-user-home
    endoreg-service-group-name
    ;
  inherit (runtime.paths)
    runtimeRootPath
    repoDir
    runtimeDataRootPath
    runtimeStorageRootPath
    runtimeIoImportRootPath
    runtimeWatcherVideoDirPath
    runtimeWatcherReportDirPath
    runtimeWatcherPreanonymizedDirPath
    runtimeSapImportDirPath
    runtimeSapImportProcessedDirPath
    runtimeSapImportFailedDirPath
    runtimeMoverStagingDirPath
    runtimeStreamableVideoRootPath
    runtimeStreamableVideoRawRootPath
    runtimeStreamableVideoProcessedRootPath
    runtimeStaticRootPath
    runtimeWheelRootPath
    envDataDir
    envConfDir
    sslKeyPath
    sslCertPath
    publicSslCertificatePath
    hubRootPath
    ;
  inherit (runtime.runtime)
    useWheelRuntime
    pythonInterpreter
    wheelFilePath
    packageVersion
    ;
  inherit (runtime.defaults)
    processedReportDirName
    processedVideoDirName
    ;
  boolString = value: if value then "true" else "false";

  # Reverse proxy and authenticated hub transfer.
  lxAnnotateSource = inputs.lx-annotate;
  hubTransferHttpTimeout = "${toString cfg.hub.transferApi.httpTimeoutSeconds}s";
  inherit (cfg.runtime.assets) vocabularyPublishers vocabularySourceNodeKey vocabularyTargets;
  receiveVocabulary = vocabularyPublishers != { };
  publishVocabulary = vocabularySourceNodeKey != null;
  authenticatedIngress = cfg.hub.transferApi.enable || receiveVocabulary;
  vocabularyCidrs = cfg.remoteAccess.restrictToVpn.allowedClientCidrs;
  provisionedVocabularyNode =
    key:
    lib.any (
      node:
      node.nodeKey == key
      && builtins.elem node.role [
        "central_hub"
        "site_node"
      ]
    ) cfg.hub.nodeProvisioning.nodes;

  hubCrlPython = pkgs.python3.withPackages (ps: [ ps.cryptography ]);
  hubCrlPublishScript = pkgs.writeShellScript "publish-hub-crl" ''
    set -euo pipefail
    ready=/run/luxnix-hub-crl/ready
    # Serialize bootstrap and timer runs through publication, reload and gate.
    exec 9>/var/lib/luxnix-hub-crl/.refresh.lock
    ${pkgs.util-linux}/bin/flock 9
    trap '${pkgs.coreutils}/bin/rm -f "$ready"' ERR
    ${hubCrlPython}/bin/python ${../../../../scripts/vault/publish-hub-crl.py} \
      ${
        lib.concatMapStringsSep " " (url: "--url ${lib.escapeShellArg url}") cfg.hub.transferApi.crlUrls
      } \
      --tls-ca ${lib.escapeShellArg (toString cfg.hub.transferApi.crlTlsCaFile)} \
      --client-ca ${lib.escapeShellArg (toString cfg.hub.transferApi.clientCaFile)} \
      --output ${lib.escapeShellArg cfg.hub.transferApi.clientCrlFile} \
      --max-age-seconds ${toString cfg.hub.transferApi.crlMaxAgeSeconds}
    # Startup is ordered before Nginx: do not enqueue a reload while its
    # initial start is waiting for this unit. Periodic refresh reloads it.
    if [ "$#" -eq 0 ] && ${pkgs.systemd}/bin/systemctl is-active --quiet nginx.service; then
      ${pkgs.systemd}/bin/systemctl reload nginx.service
    fi
    ${pkgs.coreutils}/bin/touch "$ready"
  '';

  verifiedClientGate = ''
    # The shared virtual host also serves browser traffic, so client
    # certificates are requested at server scope and enforced only here.
    # Reject before reading or proxying a transfer request body.
    # This runtime gate closes even on already-established connections when
    # an authenticated refresh or Nginx reload fails.
    if (!-f /run/luxnix-hub-crl/ready) {
      return 503;
    }
    keepalive_requests 1;
    if ($ssl_client_verify != SUCCESS) {
      return 403;
    }
  '';
  vocabularyLocation =
    prefix:
    mkIf receiveVocabulary {
      proxyPass = "http://127.0.0.1:${toString cfg.django.port}";
      extraConfig = verifiedClientGate + ''
        if ($request_method != POST) { return 405; }
        if ($request_uri != "${prefix}/media/studies/vocabulary/receive/") { return 404; }
        ${lib.concatMapStrings (cidr: "allow ${cidr};\n") vocabularyCidrs}
        deny all;
        set $vocabulary_identity "$http_x_network_node_key:$ssl_client_s_dn";
        set $vocabulary_allowed 0;
        ${lib.concatStringsSep "\n" (
          lib.mapAttrsToList (key: name: ''
            if ($vocabulary_identity = "${key}:CN=${name}") { set $vocabulary_allowed 1; }
          '') vocabularyPublishers
        )}
        if ($vocabulary_allowed != 1) { return 403; }
        client_max_body_size 1m;
        proxy_request_buffering off;
        proxy_set_header X-Client-Cert-Verified $ssl_client_verify;
        proxy_set_header X-Study-Vocabulary-Verified $ssl_client_verify;
      '';
    };
  hubTransferProxyExtraConfig =
    verifiedClientGate
    + optionalString cfg.remoteAccess.restrictToVpn.enable ''
      # Node-to-node transfer is gated by mTLS above, not by the browser VPN
      # allow-list; same-cluster site nodes may connect from local addresses.
      allow all;
    ''
    + ''

      proxy_http_version 1.1;

      # Stream large multipart uploads to Django instead of buffering the
      # complete file in Nginx temporary storage.
      client_max_body_size ${toString cfg.hub.transferApi.maxUploadBytes};
      client_body_timeout ${hubTransferHttpTimeout};
      proxy_request_buffering off;
      proxy_buffering off;

      # A processed video transfer may take considerably longer than an
      # ordinary browser/API request.
      proxy_connect_timeout 60s;
      proxy_read_timeout ${hubTransferHttpTimeout};
      proxy_send_timeout ${hubTransferHttpTimeout};
      send_timeout ${hubTransferHttpTimeout};

      # Never trust an incoming value for this header. Replace it with the
      # result of Nginx client-certificate verification.
      proxy_set_header X-Client-Cert-Verified $ssl_client_verify;
    '';

  streamableExternalStorageRoot = cfg.runtime.streamableServing.externalStorageRoot;
  streamableExternalStorageEnabled = streamableExternalStorageRoot != null;
  videoStreamProxyExtraConfig = ''
    proxy_set_header Range $http_range;
    proxy_set_header If-Range $http_if_range;
    proxy_buffering off;
    proxy_request_buffering off;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
  '';
  # Wheel installation and application entrypoints.
  wheelhousePath =
    if cfg.runtime.wheelhousePath == null then "" else toString cfg.runtime.wheelhousePath;
  wheelDependencyOverrides = cfg.runtime.wheelDependencyOverrides;
  wheelDependencyOverrideArgs = lib.concatStringsSep " " wheelDependencyOverrides;
  mediaRuntimePackages = [
    cfg.runtime.tesseractPackage
    pkgs.ffmpeg-headless
  ];
  wheelDependencyOverrideHash = builtins.hashString "sha256" (
    lib.concatStringsSep "\n" wheelDependencyOverrides
  );

  wheelDowngradeGuard = pkgs.runCommand "lx-annotate-wheel-downgrade-guard" { } ''
    mkdir -p "$out"
    cp ${./scripts/wheel-downgrade-guard.py} "$out/guard.py"
    cp ${../../../../lx_administration/utils/file_operations.py} "$out/wheel_guard_file_operations.py"
  '';
  # Interpolate the option value rather than wheelFilePath: toString on a local
  # Nix path drops its store context, so the sandboxed check cannot read a wheel
  # pinned from release-artifacts and fails with FileNotFoundError.
  wheelStaticAssetCheckInput =
    if cfg.runtime.wheelPath == null then "" else "${cfg.runtime.wheelPath}";
  wheelStaticAssetCheck = pkgs.runCommand "lx-annotate-wheel-static-check-${packageVersion}" { } ''
    ${pkgs.python3}/bin/python ${./scripts/wheel-static-check.py} \
      --wheel ${lib.escapeShellArg wheelStaticAssetCheckInput} --require-central-paths --require-runtime-commands \
      load-base-data watch export-frames import-sap ${lib.optionalString cfg.hub.nodeProvisioning.enable "provision-hub-nodes"}
    touch "$out"
  '';
  # Host-local wheelhouses are not available in a Nix sandbox. Only a
  # derivation explicitly supplies a build-time dependency closure.
  useStoreWheel = useWheelRuntime && lib.isDerivation cfg.runtime.wheelhousePath;
  storeWheel =
    # Bind every archive and filename before the installer can consume the directory.
    let
      attrs = cfg.runtime.wheelhousePath.drvAttrs or cfg.runtime.wheelhousePath;
    in
    assert lib.assertMsg (
      (attrs.outputHashMode or null) == "recursive"
      && builtins.isString (attrs.outputHash or null)
      && attrs.outputHash != ""
      && ((attrs.outputHashAlgo or null) == "sha256" || lib.hasPrefix "sha256-" attrs.outputHash)
    ) "Immutable runtime.wheelhousePath requires a recursive SHA-256 fixed-output derivation.";
    pkgs.runCommand "lx-annotate-offline-${packageVersion}"
      {
        python = pythonInterpreter;
        LD_LIBRARY_PATH = lib.makeLibraryPath [ pkgs.stdenv.cc.cc.lib ];
        wheel = wheelStaticAssetCheckInput;
        wheelhouse = cfg.runtime.wheelhousePath;
        guard = "${wheelDowngradeGuard}/guard.py";
        checker = ./scripts/wheel-static-check.py;
        version = packageVersion;
        overrides = builtins.toJSON wheelDependencyOverrides;
      }
      ''
        test -f ${wheelStaticAssetCheck}
        bash ${./scripts/offline-wheel.sh} ${lib.escapeShellArgs wheelDependencyOverrides}
      '';
  runtimeWheelVenvPath =
    if useStoreWheel then toString storeWheel else runtime.paths.runtimeWheelVenvPath;
  mutableWheelFunctions = ''
    lx_annotate_wheel_ensure() {
      local wheel_path=${lib.escapeShellArg wheelFilePath}
      local wheelhouse_path=${lib.escapeShellArg wheelhousePath}
      local python_bin=${lib.escapeShellArg pythonInterpreter}
      local expected_package_version=${lib.escapeShellArg packageVersion}
      local wheel_hash=""
      local wheelhouse_hash="no-wheelhouse"
      local wheel_dependency_overrides=${lib.escapeShellArg wheelDependencyOverrideArgs}
      local wheel_dependency_overrides_hash=${lib.escapeShellArg wheelDependencyOverrideHash}
      local pip_install_args=""
      local wheel_install_stamp_file=${lib.escapeShellArg "${runtimeRootPath}/.wheel-install.sha256"}
      local wheel_install_lock_file=${lib.escapeShellArg "${runtimeRootPath}/.wheel-install.lock"}
      local installed_hash=""
      local canonical_wheel_name=""
      local staged_wheel_path=""
      local install_hash=""
      local installed_package_version=""
      local install_allowed="''${LX_ANNOTATE_WHEEL_INSTALL_ALLOWED:-true}"
      local wheel_installer_revision="wheel-console-contract-v9-system-ca-repair"
      local ca_bundle=${lib.escapeShellArg config.security.pki.caBundle}
      local venv_created="false"
      local python_changed="false"
      local pip_cache_dir=${lib.escapeShellArg "${runtimeRootPath}/pip-cache"}
      local application_constraints=${lib.escapeShellArg "${runtimeRootPath}/.wheel-application.constraints"}
      local override_constraints=${lib.escapeShellArg "${runtimeRootPath}/.wheel-overrides.constraints"}

      if [ -z "$wheel_path" ]; then
        echo "ERROR: services.luxnix.lxAnnotateLocal.runtime.wheelPath must be set in wheel mode." >&2
        exit 1
      fi
      if [ -z "$expected_package_version" ]; then
        echo "ERROR: The lx-annotate release version could not be derived from runtime.wheelPath." >&2
        exit 1
      fi

      install -d -m 0750 \
        ${lib.escapeShellArg runtimeRootPath} \
        ${lib.escapeShellArg runtimeWheelRootPath} \
        ${lib.escapeShellArg runtimeWheelVenvPath} \
        "$pip_cache_dir" \
        ${lib.escapeShellArg envConfDir} \
        ${lib.escapeShellArg envDataDir}
      install -d -m 0775 ${lib.escapeShellArg runtimeStaticRootPath} ${lib.escapeShellArg "${runtimeStaticRootPath}/.vite"}

      wheel_hash="$(sha256sum "$wheel_path" | cut -d ' ' -f1)"
      canonical_wheel_name="$(basename "$wheel_path" | sed -E 's/^[a-z0-9]{32}-//')"
      staged_wheel_path=${lib.escapeShellArg runtimeRootPath}'/'"$canonical_wheel_name"

      if [ -n "$wheelhouse_path" ]; then
        if [ ! -d "$wheelhouse_path" ]; then
          echo "ERROR: Configured runtime.wheelhousePath does not exist: $wheelhouse_path" >&2
          exit 1
        fi
        wheelhouse_hash="$(
          (
            find "$wheelhouse_path" -maxdepth 1 -type f \( -name '*.whl' -o -name '*.tar.gz' -o -name '*.zip' \) -print0 \
              | sort -z \
              | xargs -0 -r sha256sum
          ) | sha256sum | cut -d ' ' -f1
        )"
        pip_install_args="--no-index --find-links $wheelhouse_path"
      fi

      install_hash="$(
        printf '%s\n%s\n%s\n%s\n%s\n%s\n' \
          "$wheel_hash" \
          "$wheelhouse_hash" \
          "$wheel_dependency_overrides_hash" \
          "$python_bin" \
          "$expected_package_version" \
          "$wheel_installer_revision" \
          | sha256sum \
          | cut -d ' ' -f1
      )"

      exec 9>"$wheel_install_lock_file"
      flock 9

      if [ -f ${lib.escapeShellArg "${runtimeWheelVenvPath}/pyvenv.cfg"} ] && \
        [ "$(readlink -f ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/python"})" != "$(readlink -f "$python_bin")" ]; then
        python_changed="true"
      fi

      installed_hash="$(cat "$wheel_install_stamp_file" 2>/dev/null || true)"
      if
        [ "$install_allowed" != "true" ] \
          && { [ "$install_hash" != "$installed_hash" ] || [ ! -x ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/python"} ] || [ "$python_changed" = "true" ]; }
      then
        echo "ERROR: The LX-Annotate wheel runtime is not prepared for this release." >&2
        echo "Restart lx-annotate-wheel-runtime.service before application units." >&2
        exit 1
      fi

      if [ "$python_changed" = "true" ]; then
        "$python_bin" ${./scripts/wheel-python-repair.py} ${lib.escapeShellArg runtimeWheelVenvPath}
        venv_created="true"
      elif [ ! -x ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/python"} ]; then
        "$python_bin" -m venv ${lib.escapeShellArg runtimeWheelVenvPath}
        venv_created="true"
      fi
      if [ "$venv_created" = "true" ] || [ "$install_hash" != "$installed_hash" ]; then
        install -m 0640 "$wheel_path" "$staged_wheel_path"
        export PIP_CACHE_DIR="$pip_cache_dir"
        export PIP_DISABLE_PIP_VERSION_CHECK=1
        # pip imports its vendored certifi before applying request-level CA settings.
        "$python_bin" ${./scripts/wheel-python-repair.py} ${lib.escapeShellArg runtimeWheelVenvPath} --ca-bundle "$ca_bundle"
        # Resolve both install steps before changing the shared environment.
        # shellcheck disable=SC2086
        ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/python"} ${wheelDowngradeGuard}/guard.py \
          --wheel "$staged_wheel_path" --previous-stamp "$wheel_install_stamp_file" --expected-version "$expected_package_version" \
          --overrides-json ${lib.escapeShellArg (builtins.toJSON wheelDependencyOverrides)} \
          --application-constraints "$application_constraints" --override-constraints "$override_constraints" \
          -- $pip_install_args
        # shellcheck disable=SC2086
        ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/pip"} install --upgrade $pip_install_args "$staged_wheel_path" --constraint "$application_constraints"
        ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/pip"} install --force-reinstall --no-deps "$staged_wheel_path" --constraint "$application_constraints"
        if [ -n "$wheel_dependency_overrides" ]; then
          # shellcheck disable=SC2086
          ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/pip"} install --upgrade --no-deps $pip_install_args $wheel_dependency_overrides --force-reinstall --constraint "$override_constraints"
        fi
        "$python_bin" ${./scripts/wheel-python-repair.py} ${lib.escapeShellArg runtimeWheelVenvPath} --ca-bundle "$ca_bundle"
      fi

      if ! installed_package_version="$(${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/python"} -c 'from importlib.metadata import version; print(version("lx-annotate"))')"; then
        echo "ERROR: Installed wheel does not expose lx-annotate package metadata." >&2
        exit 1
      fi
      if [ "$installed_package_version" != "$expected_package_version" ]; then
        echo "ERROR: Installed lx-annotate version $installed_package_version does not match configured runtime.packageVersion $expected_package_version." >&2
        exit 1
      fi
      if [ "$venv_created" = "true" ] || [ "$install_hash" != "$installed_hash" ]; then
        printf '%s\n' "$install_hash" > "$wheel_install_stamp_file"
        chmod 0640 "$wheel_install_stamp_file" 2>/dev/null || true
      fi

      flock -u 9
      exec 9>&-

      export PATH=${lib.escapeShellArg "${runtimeWheelVenvPath}/bin"}":$PATH"
      export LX_ANNOTATE_WHEEL_VENV=${lib.escapeShellArg runtimeWheelVenvPath}
      export LX_ANNOTATE_WHEEL_APP_ROOT=${lib.escapeShellArg runtimeWheelRootPath}
      export WHEEL_INSTALL_HASH="$install_hash"
    }

    lx_annotate_wheel_sync_static() {
      local package_static_dir=""

      # Check installed files as the service user before touching served assets.
      package_static_dir="$(${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/python"} \
        ${./scripts/wheel-static-check.py} --installed)"

      if [ -z "$package_static_dir" ] || [ ! -d "$package_static_dir" ]; then
        echo "ERROR: No packaged static assets found in installed lx-annotate wheel." >&2
        exit 1
      fi

      rsync -a --delete "$package_static_dir"/ ${lib.escapeShellArg "${runtimeStaticRootPath}/"}
      if [ ! -f ${lib.escapeShellArg "${runtimeStaticRootPath}/.vite/manifest.json"} ]; then
        echo "ERROR: Installed lx-annotate wheel does not provide .vite/manifest.json." >&2
        exit 1
      fi
      find ${lib.escapeShellArg runtimeStaticRootPath} -type d -exec chmod 0750 {} +
      find ${lib.escapeShellArg runtimeStaticRootPath} -type f -exec chmod 0640 {} +
    }
  '';
  storeAdmission =
    "${wheelDowngradeGuard}/guard.py "
    + lib.escapeShellArgs [
      "--publish-store"
      runtime.paths.runtimeWheelVenvPath
      "--expected-version"
      packageVersion
      "--previous-stamp"
      "${runtimeRootPath}/.wheel-install.sha256"
    ];

  storeWheelFunctions = ''
    lx_annotate_wheel_sync_static() {
      test -s ${lib.escapeShellArg "${storeWheel}/staticfiles/.vite/manifest.json"}
    }

    lx_annotate_wheel_ensure() {
      lx_annotate_wheel_sync_static
      local stamp=${lib.escapeShellArg "${runtimeRootPath}/.wheel-install.sha256"}
      local release=${lib.escapeShellArg runtimeWheelVenvPath}
      if [ "''${LX_ANNOTATE_WHEEL_INSTALL_ALLOWED:-true}" = true ]; then
        (
          flock 9
          "$release/bin/python" -sE ${storeAdmission}
        ) 9>${lib.escapeShellArg "${runtimeRootPath}/.wheel-install.lock"}
      fi
      if ! read -r active < "$stamp" || [ "$active" != "store:$release" ]; then
        echo "ERROR: This immutable release has not been admitted." >&2
        exit 1
      fi
      export PATH="$release/bin:$PATH"
      export LX_ANNOTATE_WHEEL_VENV="$release"
      export LX_ANNOTATE_WHEEL_APP_ROOT=${lib.escapeShellArg runtimeWheelRootPath}
      export WHEEL_INSTALL_HASH="$(basename "$release")"
    }
  '';
  wheelRuntimePackage = pkgs.runCommand "lx-annotate-wheel-runtime-${packageVersion}" { } ''
    # A broken candidate must fail the build before activation or migrations.
    test -f ${wheelStaticAssetCheck}
    mkdir -p "$out/bin" "$out/libexec" "$out/share/lx-annotate"
    ln -s ${lib.escapeShellArg packageStaticRoot} "$out/share/lx-annotate/staticfiles"

    cat > "$out/libexec/lx-annotate-wheel-runtime-lib" <<'EOF'
    set -euo pipefail

    export PATH="${
      lib.makeBinPath (
        [
          pkgs.coreutils
          pkgs.findutils
          pkgs.gnused
          pkgs.rsync
          pkgs.util-linux
        ]
        ++ mediaRuntimePackages
      )
    }:''${PATH:-}"

    lx_annotate_wheel_read_required_secret() {
      local path="$1"
      local label="$2"
      local value=""

      if [ -z "$path" ]; then
        echo "ERROR: $label file path is empty." >&2
        exit 1
      fi
      if [ ! -r "$path" ]; then
        echo "ERROR: Unable to read $label from $path." >&2
        exit 1
      fi

      value="$(tr -d '\r\n' < "$path")"
      if [ -z "$value" ]; then
        echo "ERROR: $label file is empty: $path" >&2
        exit 1
      fi

      printf '%s' "$value"
    }

    lx_annotate_wheel_read_keycloak_secret() {
      local path="$1"
      local line=""
      local value=""

      if [ -z "$path" ]; then
        return 0
      fi
      if [ ! -r "$path" ]; then
        echo "ERROR: Unable to read OIDC_RP_CLIENT_SECRET from $path." >&2
        exit 1
      fi

      while IFS= read -r line || [ -n "$line" ]; do
        line="$(printf '%s' "$line" | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
        [ -z "$line" ] && continue
        case "$line" in
          \#*) continue ;;
          export\ *) line="$(printf '%s' "$line" | sed -E 's/^export[[:space:]]+//')" ;;
        esac
        case "$line" in
          DJANGO_KEYCLOAK_CLIENT_SECRET=*|KEYCLOAK_CLIENT_SECRET=*|OIDC_RP_CLIENT_SECRET=*)
            value="''${line#*=}"
            value="$(printf '%s' "$value" | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//; s/^"//; s/"$//')"
            break
            ;;
        esac
      done < "$path"

      if [ -z "$value" ]; then
        value="$(tr -d '\r\n' < "$path")"
      fi

      printf '%s' "$value"
    }

    lx_annotate_wheel_export_secret_env() {
      local secret_key_file="''${DJANGO_SECRET_KEY_FILE:-}"
      local db_password_file="''${DJANGO_DB_PASSWORD_FILE:-}"
      local keycloak_secret_file="''${DJANGO_KEYCLOAK_CLIENT_SECRET_FILE:-}"

      if [ -z "''${DJANGO_SECRET_KEY:-}" ] && [ -n "$secret_key_file" ]; then
        export DJANGO_SECRET_KEY
        DJANGO_SECRET_KEY="$(lx_annotate_wheel_read_required_secret "$secret_key_file" "DJANGO_SECRET_KEY")"
      fi

      if [ -z "''${DJANGO_DB_PASSWORD:-}" ] && [ -n "$db_password_file" ]; then
        export DJANGO_DB_PASSWORD
        DJANGO_DB_PASSWORD="$(lx_annotate_wheel_read_required_secret "$db_password_file" "DJANGO_DB_PASSWORD")"
      fi
      if [ -n "''${DJANGO_DB_PASSWORD:-}" ]; then
        export DJANGO_DJANGO_DB_PASSWORD="$DJANGO_DB_PASSWORD"
      fi

      if [ -z "''${OIDC_RP_CLIENT_SECRET:-}" ] && [ -n "$keycloak_secret_file" ]; then
        export OIDC_RP_CLIENT_SECRET
        OIDC_RP_CLIENT_SECRET="$(lx_annotate_wheel_read_keycloak_secret "$keycloak_secret_file")"
      fi
      if [ -n "''${OIDC_RP_CLIENT_SECRET:-}" ]; then
        export DJANGO_KEYCLOAK_CLIENT_SECRET="$OIDC_RP_CLIENT_SECRET"
      fi
    }

    ${if useStoreWheel then storeWheelFunctions else mutableWheelFunctions}

    lx_annotate_wheel_exec() {
      if ${boolString cfg.hub.transferApi.enable}; then
        exec ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin/python"} ${./scripts/hub-oidc-entrypoint.py} "$@"
      fi
      exec "$@"
    }
    EOF
    chmod +x "$out/libexec/lx-annotate-wheel-runtime-lib"

    cat > "$out/bin/lx-annotate-runtime-ensure" <<EOF
    #!${pkgs.bash}/bin/bash
    set -euo pipefail
    source "$out/libexec/lx-annotate-wheel-runtime-lib"
    lx_annotate_wheel_ensure
    lx_annotate_wheel_sync_static
    EOF
    chmod +x "$out/bin/lx-annotate-runtime-ensure"

    make_entrypoint() {
      local name="$1"
      local target="$2"
      cat > "$out/bin/$name" <<EOF
    #!${pkgs.bash}/bin/bash
    set -euo pipefail
    source "$out/libexec/lx-annotate-wheel-runtime-lib"
    export LX_ANNOTATE_WHEEL_INSTALL_ALLOWED=false
    lx_annotate_wheel_ensure
    lx_annotate_wheel_export_secret_env
    if [ ! -x ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin"}/"$target" ]; then
      echo "ERROR: Installed lx-annotate wheel does not expose console script: $target" >&2
      exit 1
    fi
    lx_annotate_wheel_exec ${lib.escapeShellArg "${runtimeWheelVenvPath}/bin"}/"$target" "\$@"
    EOF
      chmod +x "$out/bin/$name"
    }

    make_entrypoint lx-annotate-web lx-annotate-web
    make_entrypoint lx-annotate-server lx-annotate-web
    make_entrypoint lx-annotate-manage lx-annotate-manage
    make_entrypoint lx-annotate-migrate lx-annotate-migrate
    make_entrypoint lx-annotate-load-base-data lx-annotate-load-base-data
    make_entrypoint lx-annotate-worker lx-annotate-worker
    make_entrypoint lx-annotate-celery lx-annotate-celery
    make_entrypoint lx-annotate-watch lx-annotate-watch
    make_entrypoint lx-annotate-export-frames lx-annotate-export-frames
    make_entrypoint lx-annotate-import-sap lx-annotate-import-sap
    make_entrypoint lx-annotate-recover-data lx-annotate-recover-data
    make_entrypoint lx-annotate-provision-hub-nodes lx-annotate-provision-hub-nodes
    make_entrypoint lx-annotate-storage-relief lx-annotate-storage-relief
    make_entrypoint lx-annotate-acceptance lx-annotate-acceptance
    make_entrypoint lx-annotate-check-static lx-annotate-check-static
    make_entrypoint lx-dtypes-kb-registry lx-dtypes-kb-registry
    make_entrypoint lx-dtypes-prototype-kb-smoke lx-dtypes-prototype-kb-smoke
  '';
  effectiveRuntimePackage = if useWheelRuntime then wheelRuntimePackage else cfg.runtime.package;
  packageStaticRoot =
    if useStoreWheel then
      "${storeWheel}/staticfiles"
    else if useWheelRuntime then
      runtimeStaticRootPath
    else
      "${cfg.runtime.package}/share/lx-annotate/staticfiles";
  # Shared dependencies, environment and writable paths.
  envSystemdFilePath = "${runtimeRootPath}/.env.systemd";
  ffmpegStreamThrottleWorkerUnit = "lx-annotate-celery-ffmpeg-worker.service";
  ffmpegStreamThrottleStateFile = "/run/lx-annotate/ffmpeg-stream-throttle.state";
  ffmpegStreamThrottleNormalProfile = {
    cpuQuota =
      if cfg.runtime.ffmpegStreamThrottle.normal.cpuQuota == null then
        cfg.runtime.workerPools.ffmpeg.cpuQuota
      else
        cfg.runtime.ffmpegStreamThrottle.normal.cpuQuota;
    cpuWeight =
      if cfg.runtime.ffmpegStreamThrottle.normal.cpuWeight == null then
        cfg.runtime.workerPools.ffmpeg.cpuWeight
      else
        cfg.runtime.ffmpegStreamThrottle.normal.cpuWeight;
    ioWeight = cfg.runtime.ffmpegStreamThrottle.normal.ioWeight;
  };

  vaultClientHubPkiEnabled = lib.attrByPath [
    "luxnix"
    "vault"
    "client"
    "hubPki"
    "enable"
  ] false config;
  vaultClientHubPkiDeferred =
    vaultClientHubPkiEnabled
    && lib.attrByPath [
      "luxnix"
      "vault"
      "client"
      "auth"
      "deferUntilProvisioned"
    ] false config;
  externalPostgresConfigured = cfg.database.ownership == "external";
  externalRedisConfigured = cfg.runtime.externalServices.redisUrl != null;
  localPostgresSetupUnits = lib.optionals (!externalPostgresConfigured) [
    "postgres-endoreg-setup.service"
  ];
  localPostgresServiceUnits = lib.optionals (!externalPostgresConfigured) [ "postgresql.service" ];
  localRedisServiceUnits = lib.optionals (!externalRedisConfigured) [ "redis-lx-annotate.service" ];
  dataRecoveryServiceUnits =
    lib.optionals (cfg.dataRecovery.enable && cfg.dataRecovery.runBeforeStartup)
      [
        "lx-annotate-data-recovery.service"
      ];
  hubNodeProvisioningServiceUnits = lib.optionals cfg.hub.nodeProvisioning.enable [
    "lx-annotate-hub-node-provisioning.service"
  ];
  hubEnvelopePreflightServiceUnits = lib.optionals (
    cfg.hub.transferApi.enable || cfg.hub.outboundTransfer.enable
  ) [ "lx-annotate-hub-envelope-key-preflight.service" ];
  # Units that install host secrets read by lx-annotate; every key reader orders after them.
  managedSecretsSetupUnits =
    lib.optionals (lib.attrByPath [ "roles" "managed-secrets" "enable" ] false config) [
      "managed-secrets-setup.service"
    ]
    ++ lib.optional cfg.runtime.sopsMasterKey.enable "sops-install-secrets.service";
  # The default sops-nix location is a regular file on its ramfs, not a symlink,
  # so the master-key gate's non-symlink check still holds.
  sopsMasterKeyName = "lx_annotate_master_key";
  sopsMasterKeyPath = "/run/secrets/${sopsMasterKeyName}";

  isLocalPostgresHost =
    host: host == "localhost" || host == "127.0.0.1" || host == "::1" || host == cfg.django.hostname;
  isLocalRedisUrl =
    url:
    url != null
    && (lib.hasInfix "localhost" url || lib.hasInfix "127.0.0.1" url || lib.hasInfix "[::1]" url);
  brokerUrlUsesSecureTransport =
    url: url != null && (lib.hasPrefix "rediss:" url || lib.hasPrefix "amqps:" url);
  runtimeLibraryPackages = [
    pkgs.file
    pkgs.stdenv.cc.cc.lib
    pkgs.libglvnd
    pkgs.zlib
    pkgs.glib
    pkgs.libxcb
  ];
  # CUDA/NVENC load the real host driver from NixOS' OpenGL driver profile.
  runtimeHostDriverLibraryPaths = [
    "/run/opengl-driver/lib"
    "/run/opengl-driver-32/lib"
  ];
  runtimeLdLibraryPath = lib.concatStringsSep ":" (
    runtimeHostDriverLibraryPaths
    ++ [
      (lib.makeLibraryPath (runtimeLibraryPackages ++ [ pkgs.ffmpeg-headless ]))
    ]
  );
  # Monitoring configuration consumed by the shared runtime environment.
  monitoringDeploymentRevision =
    if cfg.runtime.monitoring.deploymentRevision != null then
      cfg.runtime.monitoring.deploymentRevision
    else
      lxAnnotateSource.rev or null;
  monitoringConfig = pkgs.writeText "lx-annotate-monitoring-config-v1.json" (
    builtins.toJSON {
      schema_version = 1;
      deployment_revision = monitoringDeploymentRevision;
      systemctl_path = "${pkgs.systemd}/bin/systemctl";
      systemctl_timeout_seconds = cfg.runtime.monitoring.systemctlTimeoutSeconds;
      disk_warning_free_percent = cfg.runtime.monitoring.diskWarningFreePercent;
      disk_error_free_percent = cfg.runtime.monitoring.diskErrorFreePercent;
      pending_warning_seconds = cfg.runtime.monitoring.pendingWarningSeconds;
      recent_failure_window_seconds = cfg.runtime.monitoring.recentFailureWindowSeconds;
      services = [
        {
          key = "web";
          unit = "lx-annotate.service";
          required = true;
        }
        {
          key = "worker_default";
          unit = "lx-annotate-celery-worker.service";
          required = true;
        }
        {
          key = "worker_pipeline";
          unit = "lx-annotate-celery-pipeline-worker.service";
          required = true;
        }
        {
          key = "scheduler";
          unit = "lx-annotate-celery-beat.service";
          required = true;
        }
        {
          key = "reverse_proxy";
          unit = "nginx.service";
          required = true;
        }
      ]
      ++ lib.optionals (cfg.runtime.ffmpegWorker.mode == "always") [
        {
          key = "worker_ffmpeg";
          unit = "lx-annotate-celery-ffmpeg-worker.service";
          required = true;
        }
      ]
      ++ lib.optionals (cfg.runtime.inferenceWorker.mode == "always") [
        {
          key = "worker_inference";
          unit = "lx-annotate-celery-inference-worker.service";
          required = true;
        }
      ]
      ++ lib.optionals (cfg.runtime.trainingWorker.mode == "always") [
        {
          key = "worker_training";
          unit = "lx-annotate-celery-training-worker.service";
          required = true;
        }
      ]
      ++ lib.optionals (llmWorkerMode == "always") [
        {
          key = "worker_llm_inference";
          unit = "lx-annotate-celery-llm-inference-worker.service";
          required = true;
        }
      ]
      ++ lib.optionals (!externalRedisConfigured) [
        {
          key = "broker";
          unit = "redis-lx-annotate.service";
          required = true;
        }
      ]
      ++ lib.optionals (!externalPostgresConfigured) [
        {
          key = "database";
          unit = "postgresql.service";
          required = true;
        }
      ];
      storage = [
        {
          key = "protected_data";
          path = envDataDir;
          required = true;
          writable = true;
        }
        {
          key = "application_storage";
          path = runtimeStorageRootPath;
          required = true;
          writable = true;
        }
        {
          key = "import_intake";
          path = runtimeIoImportRootPath;
          required = true;
          writable = true;
        }
        {
          key = "hls_raw";
          path = runtimeStreamableVideoRawRootPath;
          required = true;
          writable = true;
        }
        {
          key = "hls_processed";
          path = runtimeStreamableVideoProcessedRootPath;
          required = true;
          writable = true;
        }
      ];
    }
  );
  monitoringConfigFile = "/etc/lx-annotate/monitoring.json";
  envContract = import ./scripts/env.nix (
    args
    // {
      inherit
        packageStaticRoot
        runtimeLdLibraryPath
        monitoringConfigFile
        ;
    }
  );
  inherit (envContract)
    celeryBrokerUrl
    celeryWorkerResourceEnv
    commonEnv
    ffmpegTranscodeTimeoutSeconds
    llmInferenceWorkerEnv
    ;
  commonExtraEnv = commonEnv;

  encryptedDataMountUnitConfig = {
    RequiresMountsFor = [
      envDataDir
    ]
    ++ lib.optional streamableExternalStorageEnabled runtimeStreamableVideoRootPath;
  };
  appReadWritePaths = [
    endoreg-service-user-home
    envDataDir
    envConfDir
    runtimeRootPath
    runtimeStaticRootPath
    runtimeWheelRootPath
    runtime.paths.runtimeWheelVenvPath
    cfg.runtime.modelTrainingStagingRoot
    "/var/endoreg-service-user/lx-annotate"
  ];

  serviceUserIoAccessLinkPath = "${endoreg-service-user-home}/lx-annotate-io";

  # Hub identity provisioning and recipient-key validation.
  hubNodeProvisioningData = pkgs.writeText "lx-annotate-hub-nodes.json" (
    builtins.toJSON (
      map (
        node:
        node
        // {
          sharedSecretFile = if node.sharedSecretFile == null then null else toString node.sharedSecretFile;
        }
      ) cfg.hub.nodeProvisioning.nodes
    )
  );

  hubNodeProvisioningScript = pkgs.writeShellScript "lx-annotate-provision-hub-nodes" ''
    set -euo pipefail
    exec ${effectiveRuntimePackage}/bin/lx-annotate-provision-hub-nodes \
      --require-existing-centers --config ${hubNodeProvisioningData}
  '';
  hubEnvelopeKeyPreflightScript = pkgs.writeShellScript "lx-annotate-hub-envelope-key-preflight" ''
    set -euo pipefail

    validate_regular_file() {
      local path="$1"
      local label="$2"
      if [ -L "$path" ] || [ ! -f "$path" ] || [ ! -s "$path" ]; then
        echo "ERROR: $label must be a non-empty regular non-symlink file: $path" >&2
        exit 1
      fi
    }

    ${lib.optionalString cfg.hub.outboundTransfer.enable ''
      public_key=${lib.escapeShellArg (toString cfg.hub.outboundTransfer.recipientPublicKeyFile)}
      validate_regular_file "$public_key" "hub envelope recipient public key"
      if ! ${pkgs.openssl}/bin/openssl pkey -pubin -in "$public_key" -text_pub -noout 2>/dev/null \
        | ${pkgs.gnugrep}/bin/grep -q X25519; then
        echo "ERROR: hub envelope recipient public key is not a valid X25519 PEM public key: $public_key" >&2
        exit 1
      fi
    ''}

    ${lib.concatMapStringsSep "\n" (privateKeyFile: ''
      private_key=${lib.escapeShellArg privateKeyFile}
      validate_regular_file "$private_key" "hub envelope recipient private key"
      if [ "$(${pkgs.coreutils}/bin/stat -c %U "$private_key")" != "root" ] \
        || [ "$(${pkgs.coreutils}/bin/stat -c %G "$private_key")" != ${lib.escapeShellArg config.luxnix.generic-settings.sensitiveServiceGroupName} ] \
        || ! ${pkgs.findutils}/bin/find "$private_key" -maxdepth 0 -perm -0040 -print -quit | ${pkgs.gnugrep}/bin/grep -q . \
        || ${pkgs.findutils}/bin/find "$private_key" -maxdepth 0 -perm /0007 -print -quit | ${pkgs.gnugrep}/bin/grep -q .; then
        echo "ERROR: hub envelope recipient private key must be root-owned, group-readable by the sensitive service group, and inaccessible to other users: $private_key" >&2
        exit 1
      fi
      if ! ${pkgs.openssl}/bin/openssl pkey -in "$private_key" -check -noout 2>/dev/null \
        || ! ${pkgs.openssl}/bin/openssl pkey -in "$private_key" -text -noout 2>/dev/null \
          | ${pkgs.gnugrep}/bin/grep -q X25519; then
        echo "ERROR: hub envelope recipient private key is not a valid X25519 PEM private key: $private_key" >&2
        exit 1
      fi
    '') cfg.hub.transferApi.recipientPrivateKeyFiles}
  '';

  # Internal worker record contract: Workers.md
  mkWorker = import ./worker.nix { inherit lib; };

  # Common application unit dependencies and sandbox defaults.
  wheelRuntimePrepareServiceUnits = lib.optionals useWheelRuntime [
    "lx-annotate-wheel-runtime.service"
  ];

  appServiceBaseAfter = [
    "network.target"
    "lx-annotate-runtime-env.service"
    "systemd-tmpfiles-setup.service"
  ]
  ++ wheelRuntimePrepareServiceUnits
  ++ localRedisServiceUnits
  ++ localPostgresServiceUnits
  ++ localPostgresSetupUnits
  ++ managedSecretsSetupUnits;
  appServiceBaseWants = [
    "lx-annotate-runtime-env.service"
  ]
  ++ wheelRuntimePrepareServiceUnits
  ++ localRedisServiceUnits
  ++ localPostgresServiceUnits
  ++ localPostgresSetupUnits
  ++ managedSecretsSetupUnits;
  appServiceBaseRequires = [
    "lx-annotate-runtime-env.service"
  ]
  ++ wheelRuntimePrepareServiceUnits
  ++ managedSecretsSetupUnits;
  lxAnnotateJournalNamespace = "lx-annotate";
  applicationEnvFiles =
    if cfg.runtime.assets.fleetTerminology then
      [
        envSystemdFilePath
        "-/var/lib/lux-terminology/current.env"
      ]
    else
      envSystemdFilePath;
  mkLxAnnotateAppService =
    {
      description,
      after ? [ ],
      wants ? [ ],
      requires ? [ ],
      before ? [ ],
      wantedBy ? [ "multi-user.target" ],
      environment ? { },
      background ? false,
      serviceConfig ? { },
      unitConfig ? { },
      restartTriggers ? [ effectiveRuntimePackage ],
      # Startup-preparation oneshots pass false: a switch then restarts them
      # after daemon-reload instead of stopping them before activation, when a
      # timer or path trigger could re-run them from the outgoing generation.
      stopIfChanged ? true,
      restartIfChanged ? null,
    }:
    {
      inherit
        description
        before
        wantedBy
        restartTriggers
        stopIfChanged
        ;
      after = appServiceBaseAfter ++ after;
      wants = appServiceBaseWants ++ wants;
      requires = appServiceBaseRequires ++ requires;
      unitConfig = encryptedDataMountUnitConfig // unitConfig;
      environment = commonExtraEnv // environment;
      path = mediaRuntimePackages;
      serviceConfig = {
        User = endoreg-service-user-name;
        Group = endoreg-service-group-name;
        SupplementaryGroups = [ config.luxnix.generic-settings.sensitiveServiceGroupName ];
        WorkingDirectory = runtimeDataRootPath;
        EnvironmentFile = applicationEnvFiles;
        LogNamespace = lxAnnotateJournalNamespace;
        ProtectSystem = "full";
        PrivateTmp = true;
        NoNewPrivileges = true;
        ReadWritePaths = appReadWritePaths;
      }
      // lib.optionalAttrs (background && cfg.runtime.frontendRequestThrottle.enable) {
        Slice = "lx-annotate-background.slice";
      }
      // serviceConfig;
    }
    // optionalAttrs (restartIfChanged != null) { inherit restartIfChanged; };
  mkIdentitySaltService =
    { apply }:
    let
      command =
        "${effectiveRuntimePackage}/bin/lx-annotate-manage rotate_identity_salt"
        + lib.optionalString apply " --apply --allow-partial";
    in
    mkLxAnnotateAppService {
      description =
        if apply then
          "Migrate verified LX-Annotate identities to the active salt"
        else
          "Preview LX-Annotate identity salt migration";
      wantedBy = [ ];
      after = [
        "lx-annotate.service"
        "lx-annotate-master-key-check.service"
      ];
      requires = [
        "lx-annotate-master-key-check.service"
      ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart =
          if cfg.django.identitySaltMigrationReviewFile == null then
            command
          else
            pkgs.writeShellScript "lx-annotate-reviewed-identity-migration" ''
              exec ${command} --review-file ${lib.escapeShellArg cfg.django.identitySaltMigrationReviewFile}
            '';
        TimeoutStartSec = "15m";
        Nice = 10;
        IOWeight = 10;
        UMask = "0077";
      };
    };

  # Application setup and intake commands.
  loadBaseDataServiceScript = pkgs.writeShellScript "lx-annotate-load-base-data-service" ''
    set -euo pipefail
    exec ${effectiveRuntimePackage}/bin/lx-annotate-load-base-data --reconcile-legacy
  '';
  sapImportServiceScript = pkgs.writeShellScript "lx-annotate-sap-import-service" ''
    set -euo pipefail

    sap_drop_dir=${lib.escapeShellArg runtimeSapImportDirPath}
    sap_processed_dir=${lib.escapeShellArg runtimeSapImportProcessedDirPath}
    sap_failed_dir=${lib.escapeShellArg runtimeSapImportFailedDirPath}
    sap_output_dir=${lib.escapeShellArg runtimeWatcherPreanonymizedDirPath}

    for required_dir in "$sap_drop_dir" "$sap_processed_dir" "$sap_failed_dir" "$sap_output_dir"; do
      if [ ! -d "$required_dir" ]; then
        echo "ERROR: required SAP intake directory is missing: $required_dir" >&2
        exit 1
      fi
    done

    wait_for_stable_zip() {
      local file_path="$1"
      local previous_size="-1"
      local stable_checks=0
      local current_size=""

      for _ in $(${pkgs.coreutils}/bin/seq 1 6); do
        if [ ! -f "$file_path" ] || [ -L "$file_path" ]; then
          return 1
        fi
        current_size="$(${pkgs.coreutils}/bin/stat -c %s "$file_path" 2>/dev/null)" || return 1
        if [ "$current_size" = "$previous_size" ]; then
          stable_checks=$((stable_checks + 1))
          if [ "$stable_checks" -ge 2 ]; then
            return 0
          fi
        else
          stable_checks=0
          previous_size="$current_size"
        fi
        ${pkgs.coreutils}/bin/sleep 5
      done
      return 1
    }

    failed=0
    shopt -s nullglob
    for zip_path in "$sap_drop_dir"/*.zip; do
      zip_name="$(${pkgs.coreutils}/bin/basename "$zip_path")"
      if ! wait_for_stable_zip "$zip_path"; then
        echo "SAP archive unavailable or unsettled. Leaving it for review or retry." >&2
        continue
      fi

      if ${effectiveRuntimePackage}/bin/lx-annotate-import-sap "$zip_path" --output_dir "$sap_output_dir"; then
        ${pkgs.coreutils}/bin/mv "$zip_path" "$sap_processed_dir/$zip_name"
      else
        failed=1
        echo "SAP conversion failed. Check the protected failure directory." >&2
        ${pkgs.coreutils}/bin/mv "$zip_path" "$sap_failed_dir/$zip_name"
      fi
    done
    exit "$failed"
  '';
  # Worker policy, service rendering and schedules.
  maintenanceWorkerPool = cfg.runtime.workerPools.maintenance // {
    inherit (cfg.runtime.workerLimits) memoryHigh memoryMax cpuQuota;
  };
  workerConfigs = {
    maintenance = mkWorker {
      unitName = "lx-annotate-celery-worker";
      hostname = "maintenance";
      queues = [
        envContract.celeryMaintenanceQueueName
        envContract.celeryDefaultQueueName
      ];
      pool = maintenanceWorkerPool;
    };
    hub-transfer = mkWorker {
      unitName = "lx-annotate-celery-hub-transfer-worker";
      hostname = "hub-transfer";
      queues = [ envContract.celeryHubTransferQueueName ];
      pool = cfg.runtime.workerPools.hubTransfer;
      taskSoftTimeLimitSeconds = cfg.hub.outboundTransfer.taskSoftTimeLimitSeconds;
      taskHardTimeLimitSeconds = cfg.hub.outboundTransfer.taskHardTimeLimitSeconds;
      mode =
        if
          (cfg.hub.outboundTransfer.enable && !vaultClientHubPkiDeferred)
          || lib.attrByPath [
            "services"
            "luxnix"
            "hubStorage"
            "hubClient"
            "balancing"
            "enable"
          ] false config
        then
          "always"
        else
          "manual";
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      requires =
        lib.optionals vaultClientHubPkiEnabled [
          "luxnix-vault-issue-hub-client-certificate.service"
        ]
        ++ hubNodeProvisioningServiceUnits
        ++ hubEnvelopePreflightServiceUnits;
    };
    pipeline = mkWorker {
      unitName = "lx-annotate-celery-pipeline-worker";
      hostname = "pipeline";
      queues = [ envContract.celeryPipelineQueueName ];
      pool = cfg.runtime.workerPools.pipeline;
    };
    ffmpeg = mkWorker {
      unitName = "lx-annotate-celery-ffmpeg-worker";
      hostname = "ffmpeg-media";
      queues = [ envContract.celeryFfmpegMediaQueueName ];
      pool = cfg.runtime.workerPools.ffmpeg;
      mode = cfg.runtime.ffmpegWorker.mode;
      timeoutStopSec = cfg.runtime.ffmpegWorker.timeoutStopSec;
      cudaVisibleDevices = cfg.runtime.ffmpegWorker.cudaVisibleDevices;
    };
    inference = mkWorker {
      unitName = "lx-annotate-celery-inference-worker";
      hostname = "inference";
      queues = [ envContract.celeryInferenceQueueName ];
      pool = cfg.runtime.workerPools.inference;
      mode = cfg.runtime.inferenceWorker.mode;
      cudaVisibleDevices = cfg.runtime.inferenceWorker.cudaVisibleDevices;
    };
    training = mkWorker {
      unitName = "lx-annotate-celery-training-worker";
      hostname = "model-training";
      queues = [ envContract.celeryTrainingQueueName ];
      pool = cfg.runtime.workerPools.training;
      mode = cfg.runtime.trainingWorker.mode;
      cudaVisibleDevices = cfg.runtime.trainingWorker.cudaVisibleDevices;
    };
    llm-inference = mkWorker {
      unitName = "lx-annotate-celery-llm-inference-worker";
      hostname = "llm-inference";
      queues = [ envContract.celeryLlmInferenceQueueName ];
      pool = cfg.runtime.workerPools.llmInference;
      mode = llmWorkerMode;
      environment = llmInferenceWorkerEnv;
      after = lib.optional useLocalOllama "ollama.service";
      wants = lib.optional useLocalOllama "ollama.service";
      requires = lib.optional useLocalOllama "ollama.service";
    };
  };
  alwaysWorkerServiceUnits = lib.mapAttrsToList (_: workerCfg: "${workerCfg.unitName}.service") (
    lib.filterAttrs (_: workerCfg: workerCfg.mode == "always") workerConfigs
  );
  mkWorkerService =
    name: workerCfg:
    let
      worker = appServices.celeryWorker (
        {
          command = [ "${effectiveRuntimePackage}/bin/lx-annotate-worker" ];
          always = workerCfg.mode == "always";
        }
        // builtins.intersectAttrs (builtins.functionArgs appServices.celeryWorker) workerCfg
      );
      cudaVisibleDevices = workerCfg.cudaVisibleDevices or null;
      workerEnvironment =
        workerCfg.environment
        // {
          CELERY_LOG_LEVEL = "INFO";
          OMP_NUM_THREADS = "1";
          OPENBLAS_NUM_THREADS = "1";
          MKL_NUM_THREADS = "1";
          NUMEXPR_NUM_THREADS = "1";
          MALLOC_ARENA_MAX = "2";
        }
        // celeryWorkerResourceEnv
        // lib.optionalAttrs (cudaVisibleDevices != null) {
          CUDA_VISIBLE_DEVICES = cudaVisibleDevices;
        };
    in
    lib.nameValuePair workerCfg.unitName (mkLxAnnotateAppService {
      description = "LX-Annotate Celery worker ${name}";
      background = true;
      inherit (worker) wantedBy;
      after = [
        "lx-annotate-master-key-check.service"
      ]
      ++ workerCfg.after;
      inherit (workerCfg) wants;
      requires = [
        "lx-annotate-master-key-check.service"
      ]
      ++ workerCfg.requires;
      environment = workerEnvironment;
      serviceConfig = worker.serviceConfig // workerCfg.serviceConfig;
    });
  workerServices = lib.listToAttrs (lib.mapAttrsToList mkWorkerService workerConfigs);
  celeryBeatService =
    let
      beat = appServices.celeryBeat {
        command = [ "${effectiveRuntimePackage}/bin/lx-annotate-celery" ];
        stateDirectory = "lx-annotate-celery-beat";
      };
    in
    mkLxAnnotateAppService (
      beat
      // {
        description = "LX-Annotate Celery periodic task scheduler";
        after = beat.after ++ [ "lx-annotate-master-key-check.service" ];
        requires = [ "lx-annotate-master-key-check.service" ];
      }
    );
  mkTimer = unitName: timerCfg: {
    inherit (timerCfg) description;
    wantedBy = [ "timers.target" ];
    timerConfig = {
      Unit = "${unitName}.service";
      OnCalendar = timerCfg.onCalendar;
      RandomizedDelaySec = timerCfg.randomizedDelaySec;
      Persistent = timerCfg.persistent;
    };
  };
  workerTimers = lib.listToAttrs (
    lib.mapAttrsToList (
      name: workerCfg:
      lib.nameValuePair workerCfg.unitName (
        lib.mkIf (workerCfg.mode == "timer") (
          mkTimer workerCfg.unitName {
            description = "Schedule LX-Annotate Celery worker ${name}";
            inherit (workerCfg) onCalendar randomizedDelaySec;
            persistent = workerCfg.persistentTimer;
          }
        )
      )
    ) workerConfigs
  );
  # Request-aware resource control and runtime environment preparation.
  ffmpegStreamThrottleScript = pkgs.writeShellScript "lx-annotate-ffmpeg-stream-throttle" ''
    set -euo pipefail

    worker_unit=${lib.escapeShellArg ffmpegStreamThrottleWorkerUnit}
    state_file=${lib.escapeShellArg ffmpegStreamThrottleStateFile}
    tmp_file=""
    trap 'if [ -n "$tmp_file" ]; then ${pkgs.coreutils}/bin/rm -f "$tmp_file"; fi' EXIT

    if ! ${pkgs.systemd}/bin/systemctl is-active --quiet "$worker_unit"; then
      echo "FFmpeg worker $worker_unit is inactive; skipping stream throttle reconciliation."
      ${pkgs.coreutils}/bin/rm -f "$state_file"
      exit 0
    fi

    mode_output="$(${pkgs.util-linux}/bin/runuser -u ${lib.escapeShellArg endoreg-service-user-name} -- ${effectiveRuntimePackage}/bin/lx-annotate-manage ffmpeg_stream_throttle_state --mode-only)"
    mode=""
    while IFS= read -r mode_line; do
      case "$mode_line" in
        streaming|normal)
          mode="$mode_line"
          ;;
      esac
    done <<EOF
    $mode_output
    EOF

    if [ -z "$mode" ]; then
      echo "ERROR: ffmpeg stream throttle did not report a valid mode. Raw output follows:" >&2
      printf '%s\n' "$mode_output" >&2
      exit 1
    fi

    case "$mode" in
      streaming)
        cpu_quota=${lib.escapeShellArg cfg.runtime.ffmpegStreamThrottle.streaming.cpuQuota}
        cpu_weight=${lib.escapeShellArg (toString cfg.runtime.ffmpegStreamThrottle.streaming.cpuWeight)}
        io_weight=${lib.escapeShellArg (toString cfg.runtime.ffmpegStreamThrottle.streaming.ioWeight)}
        ;;
      normal)
        cpu_quota=${lib.escapeShellArg ffmpegStreamThrottleNormalProfile.cpuQuota}
        cpu_weight=${lib.escapeShellArg (toString ffmpegStreamThrottleNormalProfile.cpuWeight)}
        io_weight=${lib.escapeShellArg (toString ffmpegStreamThrottleNormalProfile.ioWeight)}
        ;;
      *)
        echo "ERROR: unexpected ffmpeg stream throttle mode: $mode" >&2
        exit 1
        ;;
    esac

    desired="$mode:$cpu_quota:$cpu_weight:$io_weight"
    previous="$(${pkgs.coreutils}/bin/cat "$state_file" 2>/dev/null || true)"
    if [ "$previous" = "$desired" ]; then
      echo "FFmpeg stream throttle already reconciled: $desired"
      exit 0
    fi

    ${pkgs.systemd}/bin/systemctl set-property --runtime "$worker_unit" \
      CPUQuota="$cpu_quota" \
      CPUWeight="$cpu_weight" \
      IOWeight="$io_weight"

    state_dir="$(${pkgs.coreutils}/bin/dirname "$state_file")"
    ${pkgs.coreutils}/bin/install -d -m 0755 "$state_dir"
    tmp_file="$state_file.tmp.$$"
    printf '%s\n' "$desired" > "$tmp_file"
    ${pkgs.coreutils}/bin/mv -f "$tmp_file" "$state_file"
    tmp_file=""

    echo "Applied FFmpeg stream throttle mode=$mode cpu_quota=$cpu_quota cpu_weight=$cpu_weight io_weight=$io_weight"
  '';
  ffmpegStreamThrottleResetScript = pkgs.writeShellScript "lx-annotate-ffmpeg-stream-throttle-reset" ''
    set -euo pipefail

    ${pkgs.systemd}/bin/systemctl set-property --runtime \
      ${lib.escapeShellArg ffmpegStreamThrottleWorkerUnit} \
      CPUQuota=${lib.escapeShellArg cfg.runtime.workerPools.ffmpeg.cpuQuota} \
      CPUWeight=${lib.escapeShellArg (toString cfg.runtime.workerPools.ffmpeg.cpuWeight)} \
      IOWeight=${lib.escapeShellArg (toString cfg.runtime.workerPools.ffmpeg.ioWeight)}
    ${pkgs.coreutils}/bin/rm -f ${lib.escapeShellArg ffmpegStreamThrottleStateFile}

    echo "Reset FFmpeg worker runtime controls to the declared worker-pool profile."
  '';

  # Disk and root encryption are an operator decision enforced by the OS storage
  # layer (luxnix.storage.operatorUnlocked). LX-Annotate startup only relies on
  # mount ordering (encryptedDataMountUnitConfig) and on endoreg_db's
  # application-level file encryption, which `verify_encrypted_storage` checks.
  runtimeEnvScript = pkgs.writeShellScript "lx-annotate-runtime-env" ''
    set -euo pipefail

    umask 077

    install -d -m 0750 -o ${endoreg-service-user-name} -g ${endoreg-service-group-name} ${endoreg-service-user-home}
    install -d -m 0750 -o ${endoreg-service-user-name} -g ${endoreg-service-group-name} ${runtimeRootPath}
    install -d -m 0755 -o ${endoreg-service-user-name} -g ${endoreg-service-group-name} ${envConfDir}
    install -d -m 0750 -o ${endoreg-service-user-name} -g ${endoreg-service-group-name} ${envDataDir}

    copy_private_credential() (
      source_file="$1"
      target_file="$2"
      if [ ! -f "$source_file" ] || [ ! -s "$source_file" ] || [ -L "$source_file" ]; then
        echo "ERROR: required credential source is missing, empty or not a regular file" >&2
        exit 1
      fi
      temporary=$(mktemp "$target_file.XXXXXXXX")
      trap 'rm -f "$temporary"' EXIT
      install -m 0600 -o ${endoreg-service-user-name} -g ${endoreg-service-group-name} "$source_file" "$temporary"
      mv -T "$temporary" "$target_file"
    )

    copy_private_credential ${lib.escapeShellArg cfg.database.applicationPasswordFile} ${lib.escapeShellArg "${envConfDir}/db_pwd"}
    copy_private_credential ${lib.escapeShellArg (toString cfg.django.djangoSecretKeyFile)} ${lib.escapeShellArg "${envConfDir}/django_secret_key"}
    copy_private_credential ${lib.escapeShellArg (toString cfg.django.keycloakSecretFile)} ${lib.escapeShellArg "${envConfDir}/keycloak_secret"}

    tmp_file="${envSystemdFilePath}.tmp"
    cat > "$tmp_file" <<'EOF'
    ${envContract.commonSystemdEnvText}
    EOF

    install -m 0640 -o root -g ${endoreg-service-group-name} "$tmp_file" "${envSystemdFilePath}"
    cp -f "${envSystemdFilePath}" "${envDataDir}/.env.systemd"
    chown root:${endoreg-service-group-name} "${envDataDir}/.env.systemd"
    chmod 0640 "${envDataDir}/.env.systemd"
    rm -f "$tmp_file"
  '';

  # Maintenance commands and storage recovery adapters.
  dataCleanupScript = pkgs.writeShellScriptBin "runLxAnnotateDataCleanup" ''
    set -euo pipefail

    runtime_root="${envDataDir}"
    archive_root="${cfg.dataCleanup.archiveDir}"
    persisting_mount="${config.roles.endoreg-client.paths.storagePersistingMountPoint}"
    marker_dir="$runtime_root/logs"
    marker_file="$marker_dir/data_cleanup_latest.log"

    if [ ! -d "$runtime_root" ]; then
      echo "ERROR: refusing cleanup; runtime root missing: $runtime_root" >&2
      exit 1
    fi

    if ! ${pkgs.util-linux}/bin/mountpoint -q "$persisting_mount"; then
      echo "ERROR: refusing cleanup because persisting storage is not a mounted filesystem: $persisting_mount" >&2
      exit 1
    fi

    resolved_mount="$(${pkgs.coreutils}/bin/realpath -m "$persisting_mount")"
    resolved_archive="$(${pkgs.coreutils}/bin/realpath -m "$archive_root")"
    case "$resolved_archive/" in
      "$resolved_mount/"*) ;;
      *)
        echo "ERROR: refusing cleanup because archive is outside the persisting mount: $resolved_archive" >&2
        exit 1
        ;;
    esac
    ${pkgs.coreutils}/bin/install -d -m 0750 "$archive_root"
    if [ "$(${pkgs.util-linux}/bin/findmnt -n -o TARGET --target "$resolved_archive" 2>/dev/null || true)" != "$resolved_mount" ]; then
      echo "ERROR: refusing cleanup because archive does not resolve to the configured persisting mount: $resolved_archive" >&2
      exit 1
    fi

    mkdir -p "$marker_dir"

    moved_count=0
    skipped_count=0

    move_duplicate_tree() {
      local source_root="$1"
      local runtime_target_root="$2"
      local label="$3"

      if [ ! -d "$source_root" ]; then
        echo "Skipping $label source; directory not present: $source_root"
        return 0
      fi

      local resolved_source resolved_target
      resolved_source="$(${pkgs.coreutils}/bin/realpath -e "$source_root")"
      resolved_target="$(${pkgs.coreutils}/bin/realpath -m "$runtime_target_root")"
      case "$resolved_source/" in
        "$resolved_target/"*)
          echo "ERROR: refusing cleanup of active runtime storage: $label" >&2
          return 1
          ;;
      esac
      case "$resolved_target/" in
        "$resolved_source/"*)
          echo "ERROR: refusing cleanup of a parent of runtime storage: $label" >&2
          return 1
          ;;
      esac

      while IFS= read -r -d "" source_file; do
        local rel_path runtime_file archive_file archive_dir

        rel_path="''${source_file#"$source_root"/}"
        runtime_file="$runtime_target_root/$rel_path"
        if [ ! -f "$runtime_file" ]; then
          skipped_count=$((skipped_count + 1))
          continue
        fi

        if ! ${pkgs.diffutils}/bin/cmp -s "$source_file" "$runtime_file"; then
          skipped_count=$((skipped_count + 1))
          continue
        fi

        archive_file="$archive_root/$label/$rel_path"
        archive_dir="$(${pkgs.coreutils}/bin/dirname "$archive_file")"
        ${pkgs.coreutils}/bin/mkdir -p "$archive_dir"

        if [ -e "$archive_file" ]; then
          if ${pkgs.diffutils}/bin/cmp -s "$source_file" "$archive_file"; then
            ${pkgs.coreutils}/bin/rm -f "$source_file"
          else
            archive_file="$archive_file.$(${pkgs.coreutils}/bin/date +%s)"
            ${pkgs.coreutils}/bin/mv "$source_file" "$archive_file"
          fi
        else
          ${pkgs.coreutils}/bin/mv "$source_file" "$archive_file"
        fi

        moved_count=$((moved_count + 1))
      done < <(${pkgs.findutils}/bin/find "$source_root" -type f -print0)

      ${pkgs.findutils}/bin/find "$source_root" -depth -type d -empty -delete || true
    }

    move_duplicate_tree "${cfg.dataCleanup.legacyProcessedReportDir}" "${cfg.dataCleanup.runtimeProcessedReportDir}" "legacy-data/${processedReportDirName}"
    move_duplicate_tree "${cfg.dataCleanup.legacyProcessedVideoDir}" "${cfg.dataCleanup.runtimeProcessedVideoDir}" "legacy-data/${processedVideoDirName}"
    move_duplicate_tree "${cfg.dataCleanup.legacyMediaProcessedReportDir}" "${cfg.dataCleanup.runtimeProcessedReportDir}" "legacy-media/${processedReportDirName}"
    move_duplicate_tree "${cfg.dataCleanup.legacyMediaProcessedVideoDir}" "${cfg.dataCleanup.runtimeProcessedVideoDir}" "legacy-media/${processedVideoDirName}"

    {
      printf 'completed_at=%s\n' "$(${pkgs.coreutils}/bin/date --iso-8601=seconds)"
      printf 'runtime_root=%s\n' "$runtime_root"
      printf 'archive_root=%s\n' "$archive_root"
      printf 'moved_count=%s\n' "$moved_count"
      printf 'skipped_count=%s\n' "$skipped_count"
    } > "$marker_file"

    chmod 0640 "$marker_file"

    echo "Cleanup completed. moved=$moved_count skipped=$skipped_count archive=$archive_root"
  '';

  storageReliefScripts = import ./scripts/storage-relief.nix args;
  inherit (storageReliefScripts)
    emergencyStorageReliefConfig
    ;
  lxAnnotateScripts = import ./scripts.nix (
    args
    // {
      inherit
        effectiveRuntimePackage
        runtimeWheelVenvPath
        envContract
        ;
    }
  );
  inherit (lxAnnotateScripts.packages)
    lxAnnotateMigrateVideoStreamableStorageScript
    siteMonitor
    runLocalDataRecoveryScript
    runLocalHlsMaterializationScript
    runLocalMasterKeyCheckScript
    ;

  emergencyStorageReliefScript = pkgs.writeShellScriptBin "runLxAnnotateEmergencyStorageRelief" ''
    set -euo pipefail

    external_mount_point=${lib.escapeShellArg cfg.storageRelief.externalMountPoint}
    expected_device_id=${
      lib.escapeShellArg (
        if cfg.storageRelief.expectedDeviceId == null then "" else cfg.storageRelief.expectedDeviceId
      )
    }
    expected_device_part=${lib.escapeShellArg cfg.storageRelief.expectedDevicePart}
    expected_fs_uuid=${
      lib.escapeShellArg (
        if cfg.storageRelief.expectedFsUuid == null then "" else cfg.storageRelief.expectedFsUuid
      )
    }

    if [ "${boolString cfg.storageRelief.requireExternalMount}" = "true" ]; then
      if [ -z "$expected_device_id" ] && [ -z "$expected_fs_uuid" ]; then
        echo "ERROR: storageRelief requires expectedDeviceId or expectedFsUuid" >&2
        exit 1
      fi

      if ! "${pkgs.util-linux}/bin/mountpoint" -q "$external_mount_point"; then
        echo "ERROR: external relief mount is not mounted: $external_mount_point" >&2
        exit 1
      fi

      actual_source="$("${pkgs.util-linux}/bin/findmnt" -n -o SOURCE --target "$external_mount_point" || true)"
      if [ -z "$actual_source" ]; then
        echo "ERROR: unable to resolve mounted source for $external_mount_point" >&2
        exit 1
      fi
      actual_source_resolved="$("${pkgs.coreutils}/bin/readlink" -f "$actual_source" 2>/dev/null || printf '%s' "$actual_source")"

      if [ -n "$expected_device_id" ]; then
        expected_path="/dev/disk/by-id/$expected_device_id-$expected_device_part"
        if [ ! -e "$expected_path" ]; then
          echo "ERROR: configured relief device path does not exist: $expected_path" >&2
          exit 1
        fi
        expected_resolved="$("${pkgs.coreutils}/bin/readlink" -f "$expected_path")"
        if [ "$actual_source_resolved" != "$expected_resolved" ]; then
          echo "ERROR: mounted source $actual_source_resolved does not match expected $expected_resolved" >&2
          exit 1
        fi
      fi

      if [ -n "$expected_fs_uuid" ]; then
        actual_fs_uuid="$("${pkgs.util-linux}/bin/findmnt" -n -o UUID --target "$external_mount_point" 2>/dev/null || true)"
        if [ -z "$actual_fs_uuid" ]; then
          actual_fs_uuid="$("${pkgs.util-linux}/bin/blkid" -s UUID -o value "$actual_source_resolved" 2>/dev/null || true)"
        fi
        if [ "$actual_fs_uuid" != "$expected_fs_uuid" ]; then
          echo "ERROR: mounted filesystem UUID $actual_fs_uuid does not match expected $expected_fs_uuid" >&2
          exit 1
        fi
      fi
    fi

    exec ${effectiveRuntimePackage}/bin/lx-annotate-manage emergency_storage_relief --config ${lib.escapeShellArg (toString emergencyStorageReliefConfig)}
  '';

  hubBackupScripts = import ./scripts/hub-backup.nix args;
  inherit (hubBackupScripts)
    runLocalHubBackupScript
    hubBackupCoordinator
    hubBackupStartBarrier
    hubBackupWriterServices
    hubBackupWriterTimers
    ;
  # Explicit interface shared by the individual service modules.
  subserviceContext = args // {
    inherit
      alwaysWorkerServiceUnits
      appReadWritePaths
      celeryBeatService
      cfg
      commonExtraEnv
      mediaRuntimePackages
      config
      dataCleanupScript
      dataRecoveryServiceUnits
      effectiveRuntimePackage
      emergencyStorageReliefScript
      encryptedDataMountUnitConfig
      endoreg-service-group-name
      endoreg-service-user-home
      endoreg-service-user-name
      envConfDir
      envDataDir
      envSystemdFilePath
      applicationEnvFiles
      ffmpegStreamThrottleResetScript
      ffmpegStreamThrottleScript
      ffmpegStreamThrottleWorkerUnit
      hubEnvelopeKeyPreflightScript
      hubNodeProvisioningScript
      lib
      loadBaseDataServiceScript
      localPostgresServiceUnits
      localPostgresSetupUnits
      localRedisServiceUnits
      lxAnnotateJournalNamespace
      lxAnnotateMigrateVideoStreamableStorageScript
      managedSecretsSetupUnits
      mkAfter
      mkForce
      mkIf
      mkLxAnnotateAppService
      mkIdentitySaltService
      packageStaticRoot
      pkgs
      publicSslCertificatePath
      runLocalDataRecoveryScript
      runLocalHlsMaterializationScript
      runLocalHubBackupScript
      hubBackupCoordinator
      hubBackupStartBarrier
      hubBackupWriterServices
      hubBackupWriterTimers
      runLocalMasterKeyCheckScript
      runtime
      runtimeDataRootPath
      runtimeEnvScript
      runtimeRootPath
      runtimeSapImportDirPath
      runtimeStorageRootPath
      runtimeWatcherPreanonymizedDirPath
      runtimeWatcherReportDirPath
      runtimeWatcherVideoDirPath
      sapImportServiceScript
      useWheelRuntime
      wheelhousePath
      workerServices
      workerTimers
      ;
  };
  workerSubservices = import ./subservices/workers.nix { ctx = subserviceContext; };
  # Keep this explicit list in sync with the service ownership map.
  subserviceModules =
    map (modulePath: import modulePath { ctx = subserviceContext; }) [
      ./subservices/lx-annotate-runtime-env.nix
      ./subservices/lx-annotate-wheel-runtime.nix
      ./subservices/lx-dtypes-kb-bootstrap.nix
      ./subservices/lx-annotate-study-package-rollout.nix
      ./subservices/lx-annotate-assets.nix
      ./subservices/lx-annotate-training-metrics.nix
      ./subservices/lx-annotate-data-recovery.nix
      ./subservices/lx-annotate-migrate.nix
      ./subservices/lx-annotate-load-base-data.nix
      ./subservices/lx-annotate-center-admin-bootstrap.nix
      ./subservices/lx-annotate-hub-node-provisioning.nix
      ./subservices/lx-annotate-hub-envelope-key-preflight.nix
      ./subservices/lx-annotate-filewatcher.nix
      ./subservices/lx-annotate-hub-export-recovery.nix
      ./subservices/lx-annotate-hub-export-health.nix
      ./subservices/lx-annotate-hub-transfer-baseline.nix
      ./subservices/lx-annotate-hub-transfer-verify.nix
      ./subservices/lx-annotate-identity-salts.nix
      ./subservices/lx-annotate-identity-salt-migration.nix
      ./subservices/lx-annotate-identity-salt-preview.nix
      ./subservices/lx-annotate-sap-import.nix
      ./subservices/lx-annotate-export-frames.nix
      ./subservices/lx-annotate.nix
      ./subservices/lx-annotate-start-retry.nix
      ./subservices/lx-annotate-master-key-check.nix
      ./subservices/lx-annotate-preflight.nix
      ./subservices/lx-annotate-storage-migration.nix
      ./subservices/lx-annotate-hls-materialization.nix
      ./subservices/lx-annotate-hls-backfill.nix
      ./subservices/lx-annotate-data-cleanup.nix
      ./subservices/lx-annotate-media-cleanup.nix
      ./subservices/lx-annotate-emergency-storage-relief.nix
      ./subservices/lx-annotate-hub-backup.nix
      ./subservices/lx-annotate-acceptance.nix
      ./subservices/lx-annotate-ffmpeg-stream-throttle.nix
      ./subservices/lx-annotate-ffmpeg-stream-throttle-reset.nix
      ./subservices/lx-annotate-request-throttle.nix
      ./subservices/integrations/move-my-files.nix
      ./subservices/integrations/nginx.nix
    ]
    ++ workerSubservices;
in
{
  config = mkIf cfg.enable (
    mkMerge (
      [
        (mkIf (cfg.runtime.monitoring.remoteOperators != [ ]) {
          environment.systemPackages = [ siteMonitor ];
          security.sudo.extraRules = [
            {
              users = cfg.runtime.monitoring.remoteOperators;
              runAs = endoreg-service-user-name;
              commands =
                map
                  (action: {
                    command = "${siteMonitor}/bin/lx-annotate-site-monitor ${action}";
                    options = [
                      "NOPASSWD"
                      "NOSETENV"
                    ];
                  })
                  [
                    "status"
                    "offload"
                  ];
            }
          ];
        })
        {
          # Complete control-directory units take precedence over generated units.
          system.preSwitchChecks.lxAnnotateUnitOverrides = ''
            override_dirs=(/etc/systemd/system.control)
            if [ "$2" != boot ]; then
              override_dirs+=(/run/systemd/system.control)
            fi

            blocked=false
            for unit in "$1"/etc/systemd/system/{lx-annotate*,lx-dtypes*}.service; do
              [ -e "$unit" ] || continue
              for directory in "''${override_dirs[@]}"; do
                override="$directory/''${unit##*/}"
                if [ -e "$override" ] || [ -L "$override" ]; then
                  echo "LX-Annotate switch blocked: $override shadows the generated unit. See LX-Annotate Diagnostics.md (Switch lifecycle)." >&2
                  blocked=true
                fi
              done
            done
            if [ "$blocked" = true ]; then
              exit 1
            fi
          '';

          # sync-secrets and managed-secrets never write this name; sops-nix owns it.
          security.sops.operatorStorageKey.applicationSecrets.${sopsMasterKeyName} =
            mkIf cfg.runtime.sopsMasterKey.enable
              {
                path = sopsMasterKeyPath;
                owner = endoreg-service-user-name;
                group = endoreg-service-group-name;
                mode = "0400";
                restartUnits = [
                  "lx-annotate-master-key-check.service"
                  "lx-annotate.service"
                ];
              };

          environment = {
            systemPackages = [ lxAnnotateMigrateVideoStreamableStorageScript ];

            etc = {
              "luxnix/wheel-recovery" = mkIf useWheelRuntime {
                source = pkgs.writeShellScript "lx-annotate-wheel-recovery" ''
                  export PATH=${
                    lib.makeBinPath [
                      pkgs.coreutils
                      pkgs.util-linux
                      pkgs.gnugrep
                    ]
                  }
                  exec ${pkgs.util-linux}/bin/runuser -u ${lib.escapeShellArg endoreg-service-user-name} -- \
                    ${pkgs.bash}/bin/bash ${./scripts/wheel-recovery.sh} \
                    ${
                      lib.escapeShellArgs [
                        runtimeRootPath
                        runtime.paths.runtimeWheelVenvPath
                      ]
                    } "$@"
                '';
              };

              "luxnix/wheel-preflight" = mkIf useStoreWheel {
                source = pkgs.writeShellScript "lx-annotate-wheel-preflight" ''
                  exec ${storeWheel}/bin/python -IB ${storeAdmission} --check-only
                '';
              };

              "lx-annotate/monitoring.json" = mkIf cfg.runtime.monitoring.enable {
                source = monitoringConfig;
                mode = "0444";
              };
            };
          };

          assertions = [
            {
              assertion =
                !cfg.remoteAccess.restrictToVpn.enable || cfg.remoteAccess.restrictToVpn.allowedClientCidrs != [ ];
              message = "services.luxnix.lxAnnotateLocal.remoteAccess.restrictToVpn.enable requires at least one allowedClientCidrs entry.";
            }
            {
              assertion = !cfg.django.identitySaltViaSecretSpec;
              message = "Central identity salt provisioning is disabled; preserve established local identity salts.";
            }
            {
              assertion =
                !cfg.django.centerIdentitySalt
                || cfg.django.enrollLegacyDefaultSalt
                || cfg.django.identitySaltViaSecretSpec;
              message = "Center identity salt must use the managed identity enrollment and recovery service.";
            }
            {
              assertion =
                cfg.django.identitySaltViaSecretSpec
                || !cfg.django.enrollLegacyDefaultSalt
                || (
                  cfg.django.identitySaltFile == null
                  && !(cfg.runtime.extraEnvironment ? DJANGO_SALT)
                  && !(cfg.runtime.extraEnvironment ? DJANGO_SALT_FILE)
                  && cfg.django.identitySaltKeyringFile == "/etc/secrets/vault/lx_annotate_identity_keyring.yml"
                  &&
                    (cfg.runtime.extraEnvironment.DJANGO_IDENTITY_SALT_KEYRING_FILE
                      or cfg.django.identitySaltKeyringFile
                    ) == cfg.django.identitySaltKeyringFile
                );
              message = "Automatic identity salt provisioning must use its managed keyring without conflicting salt overrides.";
            }
            {
              assertion =
                !authenticatedIngress
                || (
                  cfg.hub.transferApi.crlTlsCaFile != null
                  && cfg.hub.transferApi.crlUrls != [ ]
                  && lib.all (url: lib.hasPrefix "https://" url) cfg.hub.transferApi.crlUrls
                );
              message = "Hub and vocabulary ingress require authenticated HTTPS CRL endpoints and an independently provisioned crlTlsCaFile.";
            }
            {
              assertion = cfg.hlsBackfill.enable;
              message = "services.luxnix.lxAnnotateLocal.hlsBackfill.enable must remain true because raw and processed HLS are mandatory playback prerequisites.";
            }
            {
              assertion = cfg.hlsBackfill.extraArgs == [ ];
              message = "services.luxnix.lxAnnotateLocal.hlsBackfill.extraArgs must remain empty so every enabled host automatically reconciles the complete raw and processed HLS corpus; use the manual materialization unit for scoped repairs.";
            }
            {
              assertion = !useWheelRuntime || cfg.runtime.wheelPath != null;
              message = "services.luxnix.lxAnnotateLocal.runtime.wheelPath must be set in wheel mode.";
            }
            {
              assertion = !useWheelRuntime || packageVersion != "";
              message = "services.luxnix.lxAnnotateLocal.runtime.wheelPath must have a versioned lx_annotate wheel filename.";
            }
            {
              assertion = !(cfg.runtime.extraEnvironment ? LX_ANNOTATE_PACKAGE_VERSION);
              message = "LX_ANNOTATE_PACKAGE_VERSION is derived from the selected artifact and cannot be overridden through runtime.extraEnvironment.";
            }
            {
              assertion = !cfg.runtime.clustered.enable || cfg.runtime.externalServices.redisUrl != null;
              message = "services.luxnix.lxAnnotateLocal.runtime.clustered.enable requires runtime.externalServices.redisUrl.";
            }
            {
              assertion = llmWorkerMode != "always" || !useLocalOllama || config.services.luxnix.ollama.enable;
              message = "services.luxnix.lxAnnotateLocal.runtime.llmInferenceWorker.mode = \"always\" requires services.luxnix.ollama.enable = true when using local Ollama.";
            }
            {
              assertion =
                !cfg.runtime.celeryBroker.requireSecureTransport
                || cfg.runtime.celeryBroker.secureTransportConfirmed
                || brokerUrlUsesSecureTransport celeryBrokerUrl;
              message = "services.luxnix.lxAnnotateLocal.runtime.celeryBroker.requireSecureTransport requires a rediss:// or amqps:// broker URL, or runtime.celeryBroker.secureTransportConfirmed = true.";
            }
            {
              assertion =
                cfg.runtime.celeryBroker.visibilityTimeoutSeconds >= ffmpegTranscodeTimeoutSeconds + 3600;
              message = "services.luxnix.lxAnnotateLocal.runtime.celeryBroker.visibilityTimeoutSeconds must be at least one hour longer than the 86400-second FFmpeg and late-ack task ceiling.";
            }
            {
              assertion =
                !cfg.hub.outboundTransfer.enable
                || cfg.runtime.celeryBroker.visibilityTimeoutSeconds > cfg.hub.outboundTransfer.staleAfterSeconds;
              message = "services.luxnix.lxAnnotateLocal.runtime.celeryBroker.visibilityTimeoutSeconds must exceed hub.outboundTransfer.staleAfterSeconds.";
            }
            {
              assertion =
                !(builtins.hasAttr "UPLOAD_JOB_SOURCE_REAPER_APPLY_ENABLED" cfg.runtime.extraEnvironment);
              message = "Set runtime.automaticMediaCleanup instead of overriding UPLOAD_JOB_SOURCE_REAPER_APPLY_ENABLED through runtime.extraEnvironment.";
            }
            {
              assertion = envContract.queueOverridesValid;
              message = "LX-Annotate runtime.extraEnvironment cannot redirect Celery queues independently of worker subscriptions.";
            }
            {
              assertion = !(builtins.hasAttr "CELERY_VISIBILITY_TIMEOUT_SECONDS" cfg.runtime.extraEnvironment);
              message = "Set runtime.celeryBroker.visibilityTimeoutSeconds instead of overriding CELERY_VISIBILITY_TIMEOUT_SECONDS through runtime.extraEnvironment.";
            }
            {
              assertion = !(builtins.hasAttr "ENDOREG_HLS_ENCODING_PROFILE" cfg.runtime.extraEnvironment);
              message = "Set runtime.hlsEncodingProfile instead of overriding ENDOREG_HLS_ENCODING_PROFILE through runtime.extraEnvironment.";
            }
            {
              assertion =
                !(builtins.hasAttr "LX_ANNOTATE_REQUEST_THROTTLE_DIRECTORY" cfg.runtime.extraEnvironment);
              message = "LX_ANNOTATE_REQUEST_THROTTLE_DIRECTORY is owned by runtime.frontendRequestThrottle.";
            }
            {
              assertion =
                !(cfg.runtime.frontendRequestThrottle.enable && cfg.runtime.ffmpegStreamThrottle.enable);
              message = "Use frontendRequestThrottle or the legacy ffmpegStreamThrottle, never both.";
            }
            {
              assertion = builtins.match "0+([.]0+)?%" cfg.runtime.frontendRequestThrottle.cpuQuota == null;
              message = "frontendRequestThrottle.cpuQuota must be positive.";
            }
            {
              assertion = !(builtins.hasAttr "ENDOREG_TRAINING_METRICS" cfg.runtime.extraEnvironment);
              message = "Configure ENDOREG_TRAINING_METRICS through runtime.monitoring.trainingMetrics.";
            }
            {
              assertion = !(builtins.hasAttr "LX_ANNOTATE_MONITORING_CONFIG_FILE" cfg.runtime.extraEnvironment);
              message = "LX_ANNOTATE_MONITORING_CONFIG_FILE is generated from runtime.monitoring and cannot be overridden through runtime.extraEnvironment.";
            }
            {
              assertion =
                cfg.runtime.monitoring.diskErrorFreePercent < cfg.runtime.monitoring.diskWarningFreePercent;
              message = "runtime.monitoring.diskErrorFreePercent must be lower than diskWarningFreePercent.";
            }
            {
              assertion =
                cfg.runtime.hlsEncodingProfile != "clinical_h264_nvenc_cq_v1"
                || cfg.runtime.ffmpegWorker.cudaVisibleDevices != null;
              message = "services.luxnix.lxAnnotateLocal.runtime.hlsEncodingProfile = \"clinical_h264_nvenc_cq_v1\" requires runtime.ffmpegWorker.cudaVisibleDevices to isolate one GPU.";
            }
            {
              assertion =
                cfg.hub.state == null
                || (
                  cfg.runtime.deploymentRole == cfg.hub.state
                  && cfg.hub.enable == (cfg.hub.state == "central_hub")
                  && (cfg.django.extraSettings.IS_CENTRAL_NODE or false) == cfg.hub.enable
                );
              message = "LX-Annotate hub.state conflicts with the configured deployment role or central-node settings.";
            }
            {
              assertion = cfg.runtime.deploymentRole != "central_hub" || cfg.hub.enable;
              message = "services.luxnix.lxAnnotateLocal.runtime.deploymentRole = \"central_hub\" requires hub.enable = true. LuxNix servers/central nodes use central_hub; laptop center nodes use site_node.";
            }
            {
              assertion =
                cfg.runtime.deploymentRole != "central_hub" || cfg.hub.transferApi.requireSecureTransport;
              message = "services.luxnix.lxAnnotateLocal.runtime.deploymentRole = \"central_hub\" requires hub.transferApi.requireSecureTransport = true to match lx-annotate production settings.";
            }
            {
              assertion = cfg.runtime.deploymentRole != "central_hub" || cfg.hub.transferApi.requireMtls;
              message = "services.luxnix.lxAnnotateLocal.runtime.deploymentRole = \"central_hub\" requires hub.transferApi.requireMtls = true to match lx-annotate production settings.";
            }
            {
              assertion =
                cfg.runtime.deploymentRole != "central_hub"
                || (cfg.hub.transferApi.mtlsMetaKey != "" && cfg.hub.transferApi.mtlsMetaValue != "");
              message = "services.luxnix.lxAnnotateLocal.runtime.deploymentRole = \"central_hub\" requires non-empty hub.transferApi.mtlsMetaKey and mtlsMetaValue.";
            }
            {
              assertion = !cfg.runtime.clustered.enable || !isLocalRedisUrl cfg.runtime.externalServices.redisUrl;
              message = "services.luxnix.lxAnnotateLocal.runtime.clustered.enable requires a non-local Redis URL.";
            }
            {
              assertion = externalPostgresConfigured || isLocalPostgresHost cfg.database.host;
              message = "LX-Annotate database.ownership = local requires a local database.host; declare external ownership for a remote database.";
            }
            {
              assertion =
                externalPostgresConfigured
                || (config.roles.postgres.default.enable && config.services.postgresql.enable);
              message = "LX-Annotate database.ownership = local requires the local PostgreSQL role and service.";
            }
            {
              assertion =
                externalPostgresConfigured
                || (
                  cfg.database.name == config.roles.postgres.default.defaultDbName
                  && cfg.database.user == config.roles.postgres.default.defaultDbName
                  && cfg.database.port == config.services.postgresql.settings.port
                  &&
                    cfg.database.applicationPasswordFile == config.roles.endoreg-client.database.applicationPasswordFile
                );
              message = "LX-Annotate managed-local database name/user, port and credential file must match roles.postgres.default and roles.endoreg-client.database.applicationPasswordFile; align provisioning explicitly or declare external ownership.";
            }
            {
              assertion = !cfg.runtime.clustered.enable || externalPostgresConfigured;
              message = "LX-Annotate clustered runtime requires database.ownership = external.";
            }
            {
              assertion = !cfg.runtime.clustered.enable || !isLocalPostgresHost cfg.database.host;
              message = "services.luxnix.lxAnnotateLocal.runtime.clustered.enable requires a non-local PostgreSQL host.";
            }
            {
              assertion = !cfg.runtime.clustered.enable || cfg.runtime.clustered.sharedStorage;
              message = "services.luxnix.lxAnnotateLocal.runtime.clustered.enable requires runtime.clustered.sharedStorage = true.";
            }
            {
              assertion = !cfg.runtime.clustered.enable || cfg.runtime.clustered.sharedMasterKeyFile != null;
              message = "services.luxnix.lxAnnotateLocal.runtime.clustered.enable requires runtime.clustered.sharedMasterKeyFile.";
            }
            {
              assertion =
                !cfg.runtime.clustered.enable
                || cfg.runtime.masterKeyFile == cfg.runtime.clustered.sharedMasterKeyFile;
              message = "services.luxnix.lxAnnotateLocal.runtime.clustered.enable requires runtime.masterKeyFile to match runtime.clustered.sharedMasterKeyFile.";
            }
            {
              assertion = !cfg.runtime.clustered.enable || !cfg.runtime.autoGenerateMasterKey;
              message = "services.luxnix.lxAnnotateLocal.runtime.clustered.enable requires runtime.autoGenerateMasterKey = false.";
            }
            {
              assertion =
                !lib.hasPrefix "${repoDir}/" cfg.runtime.encryptedDataDir
                && cfg.runtime.encryptedDataDir != repoDir
                && !lib.hasPrefix "${runtimeWheelRootPath}/" cfg.runtime.encryptedDataDir
                && cfg.runtime.encryptedDataDir != runtimeWheelRootPath;
              message = "services.luxnix.lxAnnotateLocal.runtime.encryptedDataDir must stay outside the repo/app path.";
            }
            {
              assertion =
                !cfg.runtime.sopsMasterKey.enable
                || (
                  config.security.sops.operatorStorageKey.enable
                  && !cfg.runtime.clustered.enable
                  && cfg.runtime.masterKeyFile == sopsMasterKeyPath
                );
              message = "runtime.sopsMasterKey requires security.sops.operatorStorageKey, excludes clustered delivery, and owns runtime.masterKeyFile.";
            }
            {
              assertion = cfg.runtime.masterKeyFile != null || cfg.runtime.autoGenerateMasterKey;
              message = "LX-Annotate requires an application master key: set runtime.masterKeyFile or runtime.autoGenerateMasterKey.";
            }
            {
              assertion = (cfg.django.sslCertificatePath == null) == (cfg.django.sslKeyPath == null);
              message = "services.luxnix.lxAnnotateLocal.django.sslCertificatePath and sslKeyPath must either both be set or both be null.";
            }
            {
              assertion =
                sslCfg.enable || (cfg.django.sslCertificatePath != null && cfg.django.sslKeyPath != null);
              message = "services.luxnix.lxAnnotateLocal requires explicit django.sslCertificatePath and sslKeyPath when services.luxnix.lxSsl.enable = false.";
            }
            {
              assertion = !cfg.hub.backup.enable || cfg.hub.enable;
              message = "services.luxnix.lxAnnotateLocal.hub.backup.enable requires services.luxnix.lxAnnotateLocal.hub.enable.";
            }
            {
              assertion = !cfg.hub.backup.enable || config.services.postgresqlBackup.enable;
              message = "services.luxnix.lxAnnotateLocal.hub.backup.enable requires services.postgresqlBackup.enable so every published media snapshot contains a fresh database dump.";
            }
            {
              assertion = !cfg.hub.transferApi.enable || cfg.hub.enable;
              message = "services.luxnix.lxAnnotateLocal.hub.transferApi.enable requires services.luxnix.lxAnnotateLocal.hub.enable.";
            }
            {
              assertion = !cfg.hub.transferApi.enable || cfg.runtime.deploymentRole == "central_hub";
              message = "services.luxnix.lxAnnotateLocal.hub.transferApi.enable requires runtime.deploymentRole = \"central_hub\".";
            }
            {
              assertion = !cfg.hub.transferApi.enable || cfg.hub.transferApi.requireSecureTransport;
              message = "services.luxnix.lxAnnotateLocal.hub.transferApi.enable requires services.luxnix.lxAnnotateLocal.hub.transferApi.requireSecureTransport = true.";
            }
            {
              assertion = !cfg.hub.transferApi.enable || cfg.hub.transferApi.requireMtls;
              message = "services.luxnix.lxAnnotateLocal.hub.transferApi.enable requires services.luxnix.lxAnnotateLocal.hub.transferApi.requireMtls = true.";
            }
            {
              assertion = !cfg.hub.transferApi.enable || cfg.hub.transferApi.clientCaFile != null;
              message = "services.luxnix.lxAnnotateLocal.hub.transferApi.enable requires services.luxnix.lxAnnotateLocal.hub.transferApi.clientCaFile to be set.";
            }
            {
              assertion =
                !cfg.hub.transferApi.enable
                || (
                  cfg.hub.transferApi.recipientPrivateKeyFiles != [ ]
                  && builtins.length cfg.hub.transferApi.recipientPrivateKeyFiles <= 3
                  &&
                    builtins.length cfg.hub.transferApi.recipientPrivateKeyFiles
                    == builtins.length (lib.unique cfg.hub.transferApi.recipientPrivateKeyFiles)
                  && lib.all (
                    path: lib.hasPrefix "/" path && !lib.hasInfix "," path
                  ) cfg.hub.transferApi.recipientPrivateKeyFiles
                );
              message = "hub.transferApi requires one current and at most two distinct retiring absolute X25519 recipient private-key paths.";
            }
            {
              assertion = !cfg.hub.outboundTransfer.enable || cfg.runtime.deploymentRole == "site_node";
              message = "services.luxnix.lxAnnotateLocal.hub.outboundTransfer.enable requires runtime.deploymentRole = \"site_node\".";
            }
            {
              assertion = !cfg.hub.outboundTransfer.enable || cfg.hub.outboundTransfer.requireMtls;
              message = "services.luxnix.lxAnnotateLocal.hub.outboundTransfer.enable requires services.luxnix.lxAnnotateLocal.hub.outboundTransfer.requireMtls = true.";
            }
            {
              assertion =
                !cfg.hub.outboundTransfer.enable
                ||
                  cfg.hub.outboundTransfer.taskSoftTimeLimitSeconds > cfg.hub.outboundTransfer.requestTimeoutSeconds;
              message = "hub.outboundTransfer.taskSoftTimeLimitSeconds must exceed requestTimeoutSeconds so the HTTP client can persist a bounded failure before Celery interrupts the task.";
            }
            {
              assertion =
                !cfg.hub.outboundTransfer.enable
                ||
                  cfg.hub.outboundTransfer.taskHardTimeLimitSeconds
                  > cfg.hub.outboundTransfer.taskSoftTimeLimitSeconds;
              message = "hub.outboundTransfer.taskHardTimeLimitSeconds must exceed taskSoftTimeLimitSeconds.";
            }
            {
              assertion =
                !cfg.hub.outboundTransfer.enable
                || cfg.hub.outboundTransfer.staleAfterSeconds > cfg.hub.outboundTransfer.taskHardTimeLimitSeconds;
              message = "hub.outboundTransfer.staleAfterSeconds must exceed taskHardTimeLimitSeconds so recovery cannot race an active transfer task.";
            }
            {
              assertion =
                !cfg.hub.outboundTransfer.enable || cfg.hub.outboundTransfer.clientCertificateFile != null;
              message = "services.luxnix.lxAnnotateLocal.hub.outboundTransfer.enable requires an outbound client certificate file.";
            }
            {
              assertion = !cfg.hub.outboundTransfer.enable || cfg.hub.outboundTransfer.clientKeyFile != null;
              message = "services.luxnix.lxAnnotateLocal.hub.outboundTransfer.enable requires an outbound client key file.";
            }
            {
              assertion =
                !cfg.hub.outboundTransfer.enable || cfg.hub.outboundTransfer.sourceNodeSecretFile != null;
              message = "services.luxnix.lxAnnotateLocal.hub.outboundTransfer.enable requires a source-node secret file.";
            }
            {
              assertion =
                !cfg.hub.outboundTransfer.enable
                || (
                  cfg.hub.outboundTransfer.recipientPublicKeyFile != null
                  && lib.hasPrefix "/" cfg.hub.outboundTransfer.recipientPublicKeyFile
                );
              message = "hub.outboundTransfer requires an absolute X25519 recipient public-key path.";
            }
            {
              assertion = !cfg.hub.nodeProvisioning.enable || cfg.hub.nodeProvisioning.nodes != [ ];
              message = "hub.nodeProvisioning.enable requires at least one NetworkNode specification.";
            }
            {
              assertion = lib.all (key: !(builtins.hasAttr key cfg.runtime.extraEnvironment)) (
                [
                  "LX_DTYPES_STUDY_PUBLICATION_SOURCE_NODE_KEY"
                  "LX_DTYPES_STUDY_PUBLICATION_TARGETS"
                  "LX_STUDY_VOCABULARY_PUBLISHERS"
                ]
                # The web app and workers must use the same managed transfer identity.
                ++ lib.optionals (receiveVocabulary || cfg.hub.transferApi.enable) [
                  "ENDOREG_ENABLE_INCOMING_HUB_TRANSFERS"
                  "ENDOREG_HUB_TRANSFER_RECIPIENT_PRIVATE_KEY_FILES"
                  "ENDOREG_HUB_TRANSFER_REQUIRE_MTLS"
                  "ENDOREG_HUB_TRANSFER_MTLS_META_KEY"
                  "ENDOREG_HUB_TRANSFER_MTLS_META_VALUE"
                  "ENDOREG_HUB_TRANSFER_REQUIRE_SECURE_TRANSPORT"
                ]
                ++ lib.optionals (publishVocabulary || cfg.hub.outboundTransfer.enable) [
                  "LX_ANNOTATE_HUB_EXPORT_AUTO_QUEUE"
                  "LX_ANNOTATE_HUB_EXPORT_RECIPIENT_PUBLIC_KEY_FILE"
                  "LX_ANNOTATE_HUB_EXPORT_REQUIRE_MTLS"
                  "LX_ANNOTATE_HUB_EXPORT_CLIENT_CERT_FILE"
                  "LX_ANNOTATE_HUB_EXPORT_CLIENT_KEY_FILE"
                  "LX_ANNOTATE_HUB_EXPORT_CA_FILE"
                  "LX_ANNOTATE_HUB_SOURCE_NODE_SECRET_FILE"
                ]
              );
              message = "Configure transfer identities through hub settings and vocabulary peers through runtime.assets, outside runtime.extraEnvironment.";
            }
            {
              assertion = !(receiveVocabulary || publishVocabulary) || cfg.hub.nodeProvisioning.enable;
              message = "Study vocabulary publication requires NetworkNode provisioning.";
            }
            {
              assertion =
                if !publishVocabulary then
                  vocabularyTargets == [ ]
                else
                  let
                    inherit (envContract) vocabularyOrigins;
                    origins = builtins.attrValues vocabularyOrigins;
                  in
                  provisionedVocabularyNode vocabularySourceNodeKey
                  && origins != [ ]
                  && lib.allUnique origins
                  && lib.all (
                    origin: builtins.match "https://[a-zA-Z0-9][a-zA-Z0-9.-]*(:[0-9]{1,5})?" origin != null
                  ) origins
                  && (
                    vocabularyTargets == "allProvisioned"
                    || lib.sort builtins.lessThan vocabularyTargets == builtins.attrNames vocabularyOrigins
                  );
              message = "Study vocabulary publication needs a local source and distinct HTTPS origins for every selected peer.";
            }
            {
              assertion =
                !publishVocabulary
                || (
                  cfg.hub.outboundTransfer.requireMtls
                  &&
                    lib.all
                      (file: builtins.isString file && lib.hasPrefix "/" file && !lib.hasPrefix "/nix/store/" file)
                      (
                        with cfg.hub.outboundTransfer;
                        [
                          clientCertificateFile
                          clientKeyFile
                          caFile
                          sourceNodeSecretFile
                        ]
                      )
                );
              message = "Study vocabulary publication requires client certificate, key, CA and node secret file handles outside the Nix store.";
            }
            {
              assertion =
                !receiveVocabulary
                || (
                  vocabularyCidrs != [ ]
                  && lib.all (cidr: !lib.hasSuffix "/0" cidr) vocabularyCidrs
                  && cfg.hub.transferApi.requireSecureTransport
                  && cfg.hub.transferApi.requireMtls
                  && cfg.hub.transferApi.clientCaFile != null
                  && cfg.hub.transferApi.mtlsMetaKey == "HTTP_X_CLIENT_CERT_VERIFIED"
                  && cfg.hub.transferApi.mtlsMetaValue == "SUCCESS"
                  && lib.allUnique (builtins.attrValues vocabularyPublishers)
                  && lib.all (
                    key:
                    key != vocabularySourceNodeKey
                    && provisionedVocabularyNode key
                    && lib.any (
                      node: node.nodeKey == key && node.sharedSecretFile != null
                    ) cfg.hub.nodeProvisioning.nodes
                  ) (builtins.attrNames vocabularyPublishers)
                );
              message = "Study vocabulary ingress requires scoped VPN sources, mTLS and unique certificate names for provisioned publishers with node secrets.";
            }
            {
              assertion =
                let
                  keys = map (node: node.nodeKey) cfg.hub.nodeProvisioning.nodes;
                in
                builtins.length keys == builtins.length (lib.unique keys);
              message = "hub.nodeProvisioning.nodes requires unique nodeKey values.";
            }
            {
              assertion = lib.all (
                node: node.role != "central_hub" || lib.hasPrefix "https://" node.baseUrl
              ) cfg.hub.nodeProvisioning.nodes;
              message = "Every provisioned central_hub NetworkNode requires an HTTPS baseUrl.";
            }
            {
              assertion =
                !cfg.hub.transferApi.enable
                || (cfg.hub.transferApi.mtlsMetaKey != "" && cfg.hub.transferApi.mtlsMetaValue != "");
              message = "services.luxnix.lxAnnotateLocal.hub.transferApi.enable requires non-empty mTLS meta key and value.";
            }
            {
              assertion = !cfg.hub.transferApi.enable || useWheelRuntime;
              message = "Hub transfer authentication requires the checked wheel entrypoint; non-wheel mode needs a supported backend route-policy contract.";
            }
            {
              assertion =
                !cfg.hub.backup.enable
                || lib.hasPrefix "${cfg.runtime.encryptedDataDir}/" cfg.hub.backup.incomingDir;
              message = "services.luxnix.lxAnnotateLocal.hub.backup.incomingDir must stay inside runtime.encryptedDataDir.";
            }
            {
              assertion =
                !cfg.hub.backup.enable
                || lib.hasPrefix "${cfg.runtime.encryptedDataDir}/" cfg.hub.backup.snapshotDir;
              message = "services.luxnix.lxAnnotateLocal.hub.backup.snapshotDir must stay inside runtime.encryptedDataDir.";
            }
            {
              assertion =
                !cfg.hub.backup.enable
                || lib.hasPrefix "${cfg.runtime.encryptedDataDir}/" cfg.hub.backup.manifestDir;
              message = "services.luxnix.lxAnnotateLocal.hub.backup.manifestDir must stay inside runtime.encryptedDataDir.";
            }
            {
              assertion =
                !cfg.storageRelief.enable
                || !cfg.storageRelief.requireExternalMount
                || cfg.storageRelief.expectedDeviceId != null
                || cfg.storageRelief.expectedFsUuid != null;
              message = "services.luxnix.lxAnnotateLocal.storageRelief requires expectedDeviceId or expectedFsUuid when requireExternalMount = true.";
            }
            {
              assertion =
                !cfg.storageRelief.enable
                || cfg.storageRelief.archiveDir == cfg.storageRelief.externalMountPoint
                || lib.hasPrefix "${cfg.storageRelief.externalMountPoint}/" cfg.storageRelief.archiveDir;
              message = "services.luxnix.lxAnnotateLocal.storageRelief.archiveDir must stay inside storageRelief.externalMountPoint.";
            }
            {
              assertion =
                !cfg.storageRelief.enable
                || cfg.storageRelief.manifestDir == cfg.storageRelief.archiveDir
                || lib.hasPrefix "${cfg.storageRelief.archiveDir}/" cfg.storageRelief.manifestDir;
              message = "services.luxnix.lxAnnotateLocal.storageRelief.manifestDir must stay inside storageRelief.archiveDir.";
            }
            {
              assertion =
                !cfg.storageRelief.enable
                || cfg.storageRelief.stagingDir == cfg.storageRelief.archiveDir
                || lib.hasPrefix "${cfg.storageRelief.archiveDir}/" cfg.storageRelief.stagingDir;
              message = "services.luxnix.lxAnnotateLocal.storageRelief.stagingDir must stay inside storageRelief.archiveDir.";
            }
            {
              assertion =
                !cfg.django.keycloakSecretViaVault
                || (
                  config.luxnix.vault.client.hubPki.enable
                  && !config.luxnix.vault.client.auth.deferUntilProvisioned
                  && lib.attrByPath [ "roles" "managed-secrets" "enable" ] false config
                );
              message = "services.luxnix.lxAnnotateLocal.django.keycloakSecretViaVault requires managed secrets and enrolled Vault hub-PKI machine authentication.";
            }
          ];

          roles = {
            managed-secrets = {
              runBefore = mkAfter [
                "lx-annotate-runtime-env.service"
                "lx-annotate-master-key-check.service"
                "lx-annotate.service"
              ];

              customSecrets = {
                lx_annotate_keycloak_client_secret = mkIf cfg.django.keycloakSecretViaVault {
                  path = toString cfg.django.keycloakSecretFile;
                  owner = "root";
                  group = "root";
                  permissions = "600";
                  description = "Vault-managed shared Keycloak client secret";
                  customScript = true;
                  refreshOnBoot = true;
                  generator = config.luxnix.vault.client.fetchSecretScript {
                    name = "lx_annotate_keycloak_client_secret";
                    kvPath = config.luxnix.vault.client.hubPki.oidcClientSecretKvPath;
                    field = "client_secret";
                    stripNewlines = true;
                  };
                };

                lx_annotate_master_key_local =
                  mkIf
                    (
                      cfg.runtime.autoGenerateMasterKey
                      && !cfg.runtime.sopsMasterKey.enable
                      && (
                        cfg.runtime.masterKeyFile == null
                        || cfg.runtime.masterKeyFile == cfg.runtime.autoGeneratedMasterKeyFilePath
                      )
                    )
                    {
                      path = toString cfg.runtime.autoGeneratedMasterKeyFilePath;
                      owner = endoreg-service-user-name;
                      group = endoreg-service-group-name;
                      permissions = "600";
                      description = "Per-machine application master key for lx-annotate encrypted storage";
                      generator = "${pkgs.openssl}/bin/openssl rand -base64 32 | tr -d '\n'";
                    };

              };
            };
          };

          services = {
            # Operator tunnel: sshd forwards to this browser virtual host only.
            ssh.forwarding.permitOpen = mkIf cfg.remoteAccess.sshTunnel.enable [
              "${cfg.django.hostname}:443"
            ];
            luxnix = {
              lxAnnotateLocal = {
                django.identitySaltKeyringFile = mkIf (
                  cfg.django.enrollLegacyDefaultSalt && !cfg.django.identitySaltViaSecretSpec
                ) (mkDefault "/etc/secrets/vault/lx_annotate_identity_keyring.yml");
                hub = {
                  enable = mkIf (cfg.hub.state != null) (cfg.hub.state == "central_hub");
                  outboundTransfer = {
                    clientCertificateFile = mkIf vaultClientHubPkiEnabled (
                      mkDefault config.luxnix.vault.client.hubPki.certificateFile
                    );
                    clientKeyFile = mkIf vaultClientHubPkiEnabled (mkDefault config.luxnix.vault.client.hubPki.keyFile);
                    sourceNodeSecretFile = mkIf vaultClientHubPkiEnabled (
                      mkDefault config.luxnix.vault.client.hubPki.nodeSecretFile
                    );
                    recipientPublicKeyFile = mkIf vaultClientHubPkiEnabled (
                      mkDefault config.luxnix.vault.client.hubPki.recipientPublicKeyFile
                    );
                  };
                  transferApi = {
                    requireMtls = mkIf (cfg.runtime.deploymentRole == "central_hub" || receiveVocabulary) (
                      mkDefault true
                    );
                    recipientPrivateKeyFiles = mkIf cfg.hub.transferApi.enable (mkDefault [
                      "/etc/secrets/vault/hub-pki/hub-recipient-current.pem"
                    ]);
                  };
                };
                runtime = {
                  deploymentRole =
                    if cfg.hub.state != null then
                      cfg.hub.state
                    else
                      mkDefault (if cfg.hub.enable then "central_hub" else "site_node");
                  celeryBroker.requireSecureTransport = mkDefault (
                    cfg.runtime.clustered.enable
                    || (externalRedisConfigured && !isLocalRedisUrl cfg.runtime.externalServices.redisUrl)
                  );
                  masterKeyFile = mkDefault (
                    if cfg.runtime.sopsMasterKey.enable then
                      sopsMasterKeyPath
                    else if cfg.runtime.clustered.enable && cfg.runtime.clustered.sharedMasterKeyFile != null then
                      cfg.runtime.clustered.sharedMasterKeyFile
                    else if cfg.runtime.autoGenerateMasterKey then
                      cfg.runtime.autoGeneratedMasterKeyFilePath
                    else
                      null
                  );
                };
                django = {
                  extraSettings.IS_CENTRAL_NODE = mkIf cfg.hub.enable (mkForce true);
                  djangoAllowedHosts = mkAfter [ cfg.django.hostname ];
                };
              };
              ollama.enable = mkIf (llmWorkerMode == "always" && useLocalOllama) (mkDefault true);
              fileMover = {
                serviceDependencies = {
                  after = mkAfter lxAnnotateScripts.serviceOrdering.fileMoverAfter;
                  requires = mkAfter lxAnnotateScripts.serviceOrdering.fileMoverRequires;
                };
                paths = {
                  destinationVideoDir = mkDefault runtimeWatcherVideoDirPath;
                  destinationReportDir = mkDefault runtimeWatcherReportDirPath;
                  stagingDir = mkDefault runtimeMoverStagingDirPath;
                };
                desktop.links = {
                  preanonymized_import = mkDefault "${serviceUserIoAccessLinkPath}/preanonymized_import";
                  sap_import = mkDefault "${serviceUserIoAccessLinkPath}/sap_import";
                };
                videoTranscodeFallback = {
                  command = mkDefault "${effectiveRuntimePackage}/bin/lx-annotate-manage transcode_video --input-dir \"$1\" --filename \"$2\" --output-dir \"$3\" --overwrite --json";
                  workingDir = mkDefault runtimeDataRootPath;
                  environmentScript = mkDefault ''
                    ${envContract.commonShellExportText}
                    export LD_LIBRARY_PATH="${runtimeLdLibraryPath}:''${LD_LIBRARY_PATH:-}"
                  '';
                };
              };
              lxSsl.enable = mkDefault true;
            };

            lx-annotate = {
              enable = true;
              package = effectiveRuntimePackage;
              user = endoreg-service-user-name;
              group = endoreg-service-group-name;
              host = "127.0.0.1";
              port = cfg.django.port;
              deploymentRole = cfg.runtime.deploymentRole;
              encryptedDataDir = cfg.runtime.encryptedDataDir;
              dataDir = cfg.runtime.encryptedDataDir;
              settingsModule = "lx_annotate.settings.settings_prod";
              environmentFile = envSystemdFilePath;
              extraEnv = commonExtraEnv;
            };

            nginx = appServices.nginxServer {
              inherit (cfg.django) hostname port;
              sslCertificate = sslCertPath;
              sslCertificateKey = sslKeyPath;
              extraConfig = ''
                client_max_body_size ${cfg.django.maxRequestSize};
                proxy_request_buffering off;
              ''
              + optionalString cfg.remoteAccess.restrictToVpn.enable ''
                # Browser UI and API are served over TLS to LuxNix VPN clients only.
                ${lib.concatMapStrings (cidr: "allow ${cidr};\n") cfg.remoteAccess.restrictToVpn.allowedClientCidrs}
                deny all;
              ''
              + optionalString sslCfg.enable ''
                ssl_stapling off;
                ssl_stapling_verify off;
              ''
              + optionalString authenticatedIngress ''
                if ($http_x_study_vocabulary_verified != "") { return 400; }
                ssl_verify_client optional;
                ssl_client_certificate ${toString cfg.hub.transferApi.clientCaFile};
                ssl_crl ${cfg.hub.transferApi.clientCrlFile};
                # Resumed TLS sessions can retain an earlier verification
                # result. Force new verification after a CRL refresh.
                ssl_session_cache off;
                ssl_session_tickets off;
              '';
              locations = {
                "= /api/media/studies/vocabulary/receive/" = vocabularyLocation "/api";
                "= /endoreg-api/media/studies/vocabulary/receive/" = vocabularyLocation "/endoreg-api";
                "/index.html" = {
                  extraConfig = ''
                    expires 0;
                    add_header Cache-Control "no-cache, must-revalidate";
                  '';
                };
                "/static/" = {
                  alias = "${packageStaticRoot}/";
                  extraConfig = "expires 30d; add_header Cache-Control 'public';";
                };
                "/media/" = {
                  extraConfig = "return 404;";
                };
                "/protected_media/" = {
                  alias = "${runtimeStorageRootPath}/";
                  extraConfig = "internal; sendfile on; tcp_nopush on;";
                };
                "/api/media/videos/" = {
                  proxyPass = "http://127.0.0.1:${toString cfg.django.port}";
                  proxyWebsockets = true;
                  extraConfig = videoStreamProxyExtraConfig;
                };
                "/endoreg-api/media/videos/" = {
                  proxyPass = "http://127.0.0.1:${toString cfg.django.port}";
                  proxyWebsockets = true;
                  extraConfig = videoStreamProxyExtraConfig;
                };
                # Exercise the real certificate and CRL gate without sending media
                # or forwarding an enrollment request to Django.
                "= /endoreg-api/media/hub/transfers/mtls-check/" = mkIf cfg.hub.transferApi.enable {
                  extraConfig = verifiedClientGate + ''
                    if ($request_method != HEAD) { return 405; }
                    return 204;
                  '';
                };
                "/api/media/hub/transfers/" = mkIf cfg.hub.transferApi.enable {
                  proxyPass = "http://127.0.0.1:${toString cfg.django.port}";
                  extraConfig = hubTransferProxyExtraConfig;
                };

                # Canonical lx-annotate API prefix. Keep the /api/ route above for
                # compatibility with the existing HubTransferClient.
                "/endoreg-api/media/hub/transfers/" = mkIf cfg.hub.transferApi.enable {
                  proxyPass = "http://127.0.0.1:${toString cfg.django.port}";
                  extraConfig = hubTransferProxyExtraConfig;
                };
              };
              proxyConfig = ''
                proxy_set_header X-Study-Vocabulary-Verified "";
                proxy_set_header X-Client-Cert-Verified $ssl_client_verify;
                proxy_read_timeout 600s;
                proxy_send_timeout 600s;
                proxy_buffering off;
              '';
            };

            redis.servers."lx-annotate" = mkIf (!externalRedisConfigured) {
              enable = true;
              port = 6379;
              bind = "127.0.0.1";
              openFirewall = false;
              appendOnly = true;
              appendFsync = "everysec";
            };
          };

          # Only request local provisioning when this application owns it. Other
          # consumers and inventory retain control of machine-wide PostgreSQL.
          luxnix.generic-settings.postgres.enable = mkIf (!externalPostgresConfigured) (mkDefault true);

          fileSystems = optionalAttrs streamableExternalStorageEnabled {
            "${runtimeStreamableVideoRootPath}" = {
              device = streamableExternalStorageRoot;
              fsType = "none";
              options = [
                "bind"
                "x-systemd.requires-mounts-for=${streamableExternalStorageRoot}"
              ];
            };
          };

          users.users.${endoreg-service-user-name} = {
            home = mkForce endoreg-service-user-home;
            group = mkForce endoreg-service-group-name;
          };
          users.users.nginx.extraGroups = mkAfter [ endoreg-service-group-name ];

          system.activationScripts.lxAnnotateRuntimePathMigration = ''
            hub_backup_dir="${hubRootPath}/backup"
            old_ssl_dir="/var/lib/lx-annotate/ssl"
            new_ssl_dir="${toString sslCfg.sslDir}"

            if [ -d "${hubRootPath}" ]; then
              ${pkgs.coreutils}/bin/install -d -m 0750 -o ${endoreg-service-user-name} -g ${endoreg-service-group-name} "$hub_backup_dir"
            fi

            if [ "$old_ssl_dir" != "$new_ssl_dir" ] && [ -d "$old_ssl_dir" ]; then
              ${pkgs.coreutils}/bin/install -d -m 0750 -o root -g nginx "$new_ssl_dir"
              ${pkgs.findutils}/bin/find "$old_ssl_dir" -maxdepth 1 -type f -exec ${pkgs.coreutils}/bin/cp -n -- {} "$new_ssl_dir"/ \;
              ${pkgs.coreutils}/bin/chown -R root:nginx "$new_ssl_dir"
              [ -f "${toString sslCfg.keyPath}" ] && ${pkgs.coreutils}/bin/chmod 0640 "${toString sslCfg.keyPath}"
              [ -f "${toString sslCfg.certPath}" ] && ${pkgs.coreutils}/bin/chmod 0644 "${toString sslCfg.certPath}"
            fi
          '';

          systemd = {
            services = {
              luxnix-hub-crl = mkIf authenticatedIngress {
                description = "Refresh authenticated hub CRLs and close transfers on failure";
                after = [
                  "network-online.target"
                ]
                ++ lib.optionals config.luxnix.vault.server.enable [ config.luxnix.vault.serverUnit ]
                ++ lib.optionals config.luxnix.vault.server.hubPki.enable [
                  "luxnix-vault-publish-hub-client-ca.service"
                ];
                wants = [ "network-online.target" ];
                requires = lib.optionals config.luxnix.vault.server.hubPki.enable [
                  "luxnix-vault-publish-hub-client-ca.service"
                ];
                serviceConfig = {
                  Type = "oneshot";
                  ExecStart = hubCrlPublishScript;
                  ExecStopPost = pkgs.writeShellScript "hub-crl-failure-gate" ''
                    if [ "$SERVICE_RESULT" != success ]; then
                      ${pkgs.coreutils}/bin/rm -f /run/luxnix-hub-crl/ready
                    fi
                  '';
                  StateDirectory = "luxnix-hub-crl";
                  StateDirectoryMode = "0755";
                  RuntimeDirectory = "luxnix-hub-crl";
                  RuntimeDirectoryMode = "0755";
                  RuntimeDirectoryPreserve = true;
                  TimeoutStartSec = "90s";
                  UMask = "0022";
                };
              };
              luxnix-hub-crl-bootstrap = mkIf authenticatedIngress {
                description = "Require an authenticated CRL before starting Nginx";
                wants = [ "network-online.target" ];
                before = [ "nginx.service" ];
                after = [
                  "network-online.target"
                ]
                ++ lib.optionals config.luxnix.vault.server.enable [ config.luxnix.vault.serverUnit ]
                ++ lib.optionals config.luxnix.vault.server.hubPki.enable [
                  "luxnix-vault-publish-hub-client-ca.service"
                ];
                requires = lib.optionals config.luxnix.vault.server.hubPki.enable [
                  "luxnix-vault-publish-hub-client-ca.service"
                ];
                serviceConfig = {
                  Type = "oneshot";
                  RemainAfterExit = true;
                  ExecStart = "${hubCrlPublishScript} --bootstrap";
                  StateDirectory = "luxnix-hub-crl";
                  StateDirectoryMode = "0755";
                  RuntimeDirectory = "luxnix-hub-crl";
                  RuntimeDirectoryMode = "0755";
                  RuntimeDirectoryPreserve = true;
                  TimeoutStartSec = "90s";
                };
              };
              nginx = mkIf authenticatedIngress {
                requires = [ "luxnix-hub-crl-bootstrap.service" ];
                after = [ "luxnix-hub-crl-bootstrap.service" ];
              };

            };
            timers.luxnix-hub-crl = mkIf authenticatedIngress {
              wantedBy = [ "timers.target" ];
              timerConfig = {
                OnBootSec = "30s";
                OnUnitInactiveSec = "60s";
                AccuracySec = "1s";
              };
            };
            tmpfiles.rules =
              lib.optional streamableExternalStorageEnabled "d ${streamableExternalStorageRoot} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
              ++ [
                "d ${endoreg-service-user-home} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeWheelRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeWheelRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtime.paths.runtimeWheelVenvPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtime.paths.runtimeWheelVenvPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${envDataDir} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${envDataDir} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${cfg.runtime.terminology.importRoot} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${envDataDir}/quarantine 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${envDataDir}/quarantine/failed 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${envConfDir} 0755 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeStorageRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeStorageRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeIoImportRootPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeIoImportRootPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeWatcherVideoDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeWatcherVideoDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeWatcherReportDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeWatcherReportDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeWatcherPreanonymizedDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeWatcherPreanonymizedDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeSapImportDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeSapImportDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeSapImportProcessedDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeSapImportProcessedDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeSapImportFailedDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeSapImportFailedDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeMoverStagingDirPath} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "L ${serviceUserIoAccessLinkPath} - - - - ${runtimeIoImportRootPath}"
                "d ${runtimeStreamableVideoRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeStreamableVideoRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeStreamableVideoRawRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeStreamableVideoRawRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${runtimeStreamableVideoProcessedRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${runtimeStreamableVideoProcessedRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${cfg.runtime.modelTrainingStagingRoot} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} 7d -"
                "z ${cfg.runtime.modelTrainingStagingRoot} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${cfg.dataCleanup.archiveDir} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${cfg.dataCleanup.archiveDir} 0770 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${hubRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${hubRootPath} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${hubRootPath}/backup 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${hubRootPath}/backup 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${cfg.hub.backup.incomingDir} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${cfg.hub.backup.incomingDir} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${cfg.hub.backup.snapshotDir} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${cfg.hub.backup.snapshotDir} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${cfg.hub.backup.manifestDir} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "z ${cfg.hub.backup.manifestDir} 0750 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
                "d ${sslCfg.sslDir} 0750 root nginx - -"
                "z ${sslCfg.sslDir} 0750 root nginx - -"
                "d /run/lx-annotate 0755 root root - -"
              ]
              ++ lib.optionals (!config.roles.endoreg-client.enable) [
                "d ${endoreg-service-user-home}/config 0755 ${endoreg-service-user-name} ${endoreg-service-group-name} - -"
              ];

          };
        }
      ]
      ++ subserviceModules
    )
  );
}

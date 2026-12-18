# Evaluate the actual host profiles without enabling them in inventory.
let
  flake = builtins.getFlake ("git+file://" + toString ../..);
  inspect =
    managed: name:
    let
      base = flake.nixosConfigurations.${name};
      host =
        (base.extendModules {
          modules = [
            {
              services.luxnix.lxCluster = {
                siteId = "test-site";
                clusterId = "compute";
                agent = {
                  enable = managed;
                  address = "gs-02.test:8491";
                  caFile = "/run/cluster/ca.pem";
                  certificateFile = "/run/cluster/client.pem";
                  keyFile = "/run/cluster/client.key";
                };
                coordinator = {
                  enable = managed && name == "gs-02";
                  address = "127.0.0.1:8491";
                  metricsClient = "prometheus.test";
                  members = {
                    gs-01 = 1;
                    gs-02 = 2;
                  };
                  caFile = "/run/cluster/ca.pem";
                  certificateFile = "/run/cluster/server.pem";
                  keyFile = "/run/cluster/server.key";
                };
              };
              services.luxnix.atomicCompute = {
                enable = true;
                brokerHost = "compute.test";
                caFile = "/run/compute/ca.pem";
                certificateFile = "/run/compute/cert.pem";
                keyFile = "/run/compute/key.pem";
              };
            }
          ];
        }).config;
      unit = host.systemd.user.services.lx-atomic-compute;
      account = host.users.users.lx-compute;
    in
    assert !base.config.services.luxnix.atomicCompute.enable;
    assert base.config.services.luxnix.atomicCompute.preflightPackage.name == "lx-compute-check";
    assert host.virtualisation.podman.enable;
    assert account.linger && account.autoSubUidGidRange && account.isSystemUser;
    assert unit.unitConfig.ConditionUser == "lx-compute";
    assert builtins.elem "default.target" unit.wantedBy;
    assert unit.serviceConfig.Restart == "on-failure";
    assert flake.inputs.nixpkgs.lib.hasInfix "atomic@${name}" unit.serviceConfig.ExecStart;
    assert !base.config.services.luxnix.lxCluster.agent.enable;
    assert (flake.inputs.nixpkgs.lib.hasInfix "--slots 1" unit.serviceConfig.ExecStart) != managed;
    assert
      (flake.inputs.nixpkgs.lib.hasInfix "/bin/lx-cluster agent" unit.serviceConfig.ExecStart) == managed;
    assert (host.systemd.services ? lx-cluster) == (managed && name == "gs-02");
    assert (!managed || name != "gs-02" || host.systemd.services.lx-cluster.serviceConfig.DynamicUser);
    true;
in
map
  (
    managed:
    map (inspect managed) [
      "gs-01"
      "gs-02"
    ]
  )
  [
    false
    true
  ]

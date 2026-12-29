# LuxNix Virtualization Configuration Guide

## Using lx-annotate from Windows or macOS

For a team working on the same center's data, start with **one managed
Linux installation and a browser on each approved desktop**. Keep the
database, storage keys, workers and GPU jobs on the server. Adding a reviewer
normally means granting a personal application role. It should not require
enrolling another LuxNix host.

| Need | Recommended starting point |
| --- | --- |
| An existing operator needs access today | Use the [scoped SSH tunnel](lx-annotate-remote-tunnel.md). It requires authorized SSH access to the target. |
| Regular Windows or Mac reviewers | Provide a private HTTPS endpoint with individual Keycloak logins, or an approved remote desktop on the center network while that endpoint is being prepared. |
| A developer needs an isolated environment | Use a disposable VM or a container with synthetic data. Keep it separate from production identities and storage. |
| A site must ingest locally or keep data on site | Provision a managed site node with its own storage and identity. Use the [hub transfer workflow](clinical-hub-transfer-guide.md) for approved exports. |
| An installation needs more throughput | Measure video delivery, queue delay, GPU, database and storage load first. Scale the constrained service on managed infrastructure. |

### Browser access for a team

The standard GPU client serves a machine-local HTTPS name. Joining its VPN
alone does not publish that site. A shared private endpoint is a **separate
deployment decision**. The steps below describe a proposed rollout.

1. Assign a stable private DNS name per application origin. Limit ingress to
   approved users and networks. Terminate trusted TLS at a managed gateway
   or the application host. Preserve authenticated media delivery through
   nginx. Keep internal workers, databases and machine-to-machine mTLS
   routes private.
2. Align the public-facing hostname, Django allowed hosts, trusted CSRF
   origins, any required cross-origin policy and Keycloak redirect URIs.
   Keep the browser on one HTTPS origin where possible. Give each user
   only their center's roles. No shared SSH credential is needed.
3. Pilot from each desktop OS with a non-sensitive test case. Sign in,
   confirm the center, seek through video, save and reopen an annotation,
   then sign out. Verify that a different, unauthorized account cannot
   retrieve the same media. Check simultaneous playback over the actual
   WAN and confirm that removing access works before expanding enrollment.
4. Treat the endpoint as a device displaying sensitive data. Review browser
   caches, downloads, screenshots and clipboard policy. If local copies are
   unacceptable, use a managed remote session with appropriate restrictions.
   If the pilot fails, withdraw the new route and client registrations while
   retaining the existing local service.

### One installation, containers and clusters

One web container can serve multiple browser sessions **if** its other
services are available. The [LuxNix service](https://github.com/wg-lux/luxnix/blob/main/modules/nixos/services/lx-annotate-local/README.md)
also relies on PostgreSQL, Redis, background workers, a TLS frontend,
persistent media, managed keys and release migrations. A standalone web
image does not supply that deployment. Prefer the existing single-host
configuration for a first center. If packaging services as containers,
test backup and restore of both data and key custody before accepting data.

Independent site nodes exchange selected resources. Replicas of one
installation share application state. For replicas, review the
[cluster readiness assessment](lx-annotate-cluster-readiness.md) first.
The current clustered mode requires external PostgreSQL and Redis,
shared storage and a consistent managed master key. Run migrations once
per release and keep singleton import and export jobs coordinated.
Multi-worker operation still needs runtime acceptance. Avoid placing
production replicas on desktops that sleep, roam or lose their VPN.

### Virtual machines for a lab

The current fleet definitions target `systems/x86_64-linux`. Check the
host CPU before choosing a guest. Windows and macOS can also remain
browser-only clients, regardless of processor architecture.

| Host | Guest choice |
| --- | --- |
| Windows on x86-64 | Use an x86-64 Linux guest with UEFI. [Hyper-V](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/get-started/Install-Hyper-V) is available on eligible Pro and Enterprise systems with hardware virtualization enabled. Windows Home needs another hypervisor. |
| Intel Mac | Use a compatible x86-64 Linux hypervisor and UEFI guest. Check the hypervisor's support for the installed macOS release. |
| Apple silicon or Windows on Arm | Native Arm Linux would need a separate LuxNix target and package validation. [Apple's Intel translation](https://developer.apple.com/documentation/virtualization/running-intel-binaries-in-linux-vms) runs applications inside Arm Linux. It cannot boot an Intel Linux distribution. Use [QEMU system emulation](https://www.qemu.org/docs/master/system/introduction.html) for small x86-64 experiments or use a remote x86-64 host. |

Start with one disposable guest, a private virtual network and a dedicated
virtual disk. Follow [first installation](getting-started.md#start-on-bare-metal)
inside the guest. Keep physical disks, production secrets and shared desktop
folders outside it. Check guest disk identifiers before selecting storage.
Multiple virtual disks on one physical drive cannot demonstrate disk
failure independence. Test GPU visibility separately before scheduling inference.

For a second guest, create a fresh machine identity, SSH host keys, VPN
credentials and inventory reservation. Never duplicate an enrolled disk.
Check [name resolution and routing](network-architecture.md) from inside
each guest. Host VPN connectivity may not extend into a guest behind NAT.
Test a guest reboot, a network interruption and recovery with synthetic
media. Guests sharing one laptop also share its power and failure domain.

## Virtualization on a LuxNix host

The LuxNix virtualization system provides unified configuration for containerization and virtual machine technologies through the `luxnix.generic-settings.virtualization` module. This system supports:

- **Podman** - Container runtime with Docker compatibility
- **KVM/QEMU** - Full system virtualization
- **VFIO** - GPU passthrough for VMs
- **Looking Glass** - Low-latency VM display

## Prerequisites, validation, and recovery

Before enabling KVM or VFIO, confirm that the host hardware supports the
selected IOMMU mode, record the GPU and audio PCI IDs, ensure console or
out-of-band access is available, and keep a known-good NixOS generation. Do
not apply GPU passthrough settings to a host whose display or remote access
depends on that GPU without a recovery path.

After changing virtualization settings, evaluate and build the host, activate
the reviewed generation, and verify `systemctl is-active libvirtd`, access to
`/dev/kvm`, the intended device driver bindings, and a disposable VM or
container. For VFIO, also verify that the host display and SSH access remain
available.

If activation, host access, or a VM fails, stop the affected VM, use console or
out-of-band access, and return to the previous NixOS generation: select it in
the boot menu or run `nh os rollback` at the host's console. A
`devenv shell safe-switch <host>` activation rolls back automatically when the
new generation is not acknowledged; see
[Safe remote activation](deployment-guide.md#safe-remote-activation). Restore the prior PCI IDs and
IOMMU/VFIO settings in the canonical host configuration, regenerate, and
repeat validation. Do not detach a production GPU or delete VM storage while
diagnosing a failed change.

## Configuration Structure

All virtualization options are configured under `luxnix.generic-settings.virtualization` in your system configuration.

## Basic Usage

### Enable Virtualization

To enable virtualization support, add this to your system configuration:

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
  };
}
```

This enables Podman by default with Docker compatibility.

## Podman Configuration

### Basic Podman Setup

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    podman = {
      enable = true;                    # Default: true
      dockerCompat = true;              # Default: true
      socketEnable = true;              # Default: true
      dnsEnabled = true;                # Default: true
    };
  };
}
```

### Advanced Podman Configuration

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    podman = {
      enable = true;
      extraConfig = {
        # Additional Podman network settings
        subnet = "192.0.2.0/24";   # example range
        gateway = "192.0.2.1";
      };
    };
  };
}
```

## KVM Virtualization

### Basic KVM Setup

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    kvm = {
      enable = true;
      spiceUSBRedirection = true;       # Default: true
      kvmgt = false;                    # Intel GVT-g, Default: false
    };
  };
}
```

### Advanced KVM Configuration

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    kvm = {
      enable = true;
      
      # Custom package selection
      packages = with pkgs; [
        libguestfs
        win-virtio
        win-spice
        virt-manager
        virt-viewer
        # Add custom virtualization tools
      ];
      
      # LibVirtD configuration
      libvirtd = {
        allowedBridges = [ "nm-bridge" "virbr0" "br0" ];
        onBoot = "ignore";              # or "start"
        onShutdown = "shutdown";        # or "destroy"
        clearEmulationCapabilities = true;
      };
      
      # Device Access Control List
      deviceACL = [
        "/dev/null" "/dev/full" "/dev/zero"
        "/dev/random" "/dev/urandom"
        "/dev/ptmx" "/dev/kvm"
        "/dev/input/by-id/usb-*"       # USB devices
      ];
      
      # QEMU settings
      qemu = {
        swtpm = true;                   # Software TPM
        ovmf = true;                    # UEFI support
        runAsRoot = false;              # Security: run as qemu user
      };
    };
  };
}
```

## VFIO GPU Passthrough

### Basic VFIO Setup

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    kvm.enable = true;                  # Required for VFIO
    vfio = {
      enable = true;
      IOMMUType = "intel";              # or "amd"
      devices = [
        "10de:1b80"                     # GPU PCI ID
        "10de:10f0"                     # GPU Audio PCI ID
      ];
    };
  };
}
```

### Advanced VFIO Configuration

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    kvm.enable = true;
    vfio = {
      enable = true;
      IOMMUType = "intel";
      devices = [ "10de:1b80" "10de:10f0" ];
      
      # Advanced options
      disableEFIfb = true;              # Disable EFI framebuffer
      blacklistNvidia = true;           # Blacklist host GPU drivers
      ignoreMSRs = true;                # For some Windows VMs
      
      # Hugepages for performance
      hugepages = {
        enable = true;
        defaultPageSize = "1G";
        pageSize = "1G";
        numPages = 8;                   # 8GB of hugepages
      };
      
      # Looking Glass setup
      lookingGlass = {
        enable = true;
      };
      
      # Custom shared memory files
      sharedMemoryFiles = {
        "looking-glass" = {
          user = "admin";
          group = "kvm";
          mode = "0660";
        };
      };
    };
  };
}
```

## Multi-Architecture Support

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    supportedArchitectures = [
      "aarch64-linux"                  # ARM64 emulation
      "i686-linux"                     # 32-bit x86 emulation
    ];
  };
}
```

## User Access Configuration

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    kvm.enable = true;
    
    # Groups to add admin user to
    userGroups = [
      "libvirtd"                       # LibVirt management
      "kvm"                           # KVM access
      "docker"                        # Docker socket (if using Podman compat)
    ];
  };
}
```

## Common Configuration Examples

### Development Environment

Perfect for software development with containers:

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    podman = {
      enable = true;
      dockerCompat = true;
      socketEnable = true;
    };
    # KVM disabled by default - containers only
  };
}
```

### Virtualization Host

For running VMs alongside containers:

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    podman.enable = true;
    kvm = {
      enable = true;
      spiceUSBRedirection = true;
      qemu = {
        swtpm = true;
        ovmf = true;
      };
    };
    supportedArchitectures = [ "aarch64-linux" ];
  };
}
```

### Gaming/VFIO Host

For GPU passthrough gaming setups:

```nix
{
  luxnix.generic-settings.virtualization = {
    enable = true;
    kvm.enable = true;
    vfio = {
      enable = true;
      IOMMUType = "intel";              # or "amd"
      devices = [ "10de:1b80" "10de:10f0" ];  # Replace with your GPU IDs
      blacklistNvidia = true;
      hugepages = {
        enable = true;
        defaultPageSize = "1G";
        pageSize = "1G";
        numPages = 16;
      };
      lookingGlass.enable = true;
    };
  };
}
```

## Finding GPU PCI IDs

To find your GPU's PCI ID for VFIO configuration:

```bash
# List all PCI devices
lspci -nn

# Find GPU specifically
lspci -nn | grep -i nvidia
# or for AMD
lspci -nn | grep -i amd

# Example output:
# 01:00.0 VGA compatible controller [0300]: NVIDIA Corporation GP104 [GeForce GTX 1070] [10de:1b81]
# 01:00.1 Audio device [0403]: NVIDIA Corporation GP104 High Definition Audio Controller [10de:10f0]

# Use the IDs in brackets: 10de:1b81, 10de:10f0
```

## Validation and Debugging

### Check Configuration

After applying your configuration, verify the services are running:

```bash
# Check Podman
systemctl status podman.service
podman info

# Check LibVirt (if KVM enabled)
systemctl status libvirtd.service
virsh list --all

# Check VFIO devices (if VFIO enabled)
ls /dev/vfio/
dmesg | grep -i vfio
```

### Common Issues

1. **VFIO not binding devices**: Check IOMMU is enabled in BIOS
2. **Permission denied**: Ensure user is in correct groups (libvirtd, kvm)
3. **Podman socket issues**: Restart podman.service
4. **VM performance**: Enable hugepages for better performance

## Security Considerations

- VFIO requires elevated privileges - only enable on trusted systems
- Consider running QEMU as non-root user (default in this configuration)
- Use TPM support for Windows 11 VMs
- Regularly update virtualization packages for security fixes

## Performance Tuning

### For VMs
- Enable hugepages for memory-intensive VMs
- Pin CPU cores to VMs for consistent performance
- Use virtio drivers for better I/O performance
- Consider SR-IOV for network passthrough

### For Containers
- Use bind mounts instead of volumes for better performance
- Configure appropriate resource limits
- Use multi-stage builds to reduce image size

## Integration with LuxNix Roles

The virtualization configuration integrates with other LuxNix components:

- Automatically adds users to sensitive service groups
- Respects system security settings
- Integrates with the secrets management system
- Works with the networking configuration

This modular approach allows you to enable only the virtualization features you need while maintaining system security and performance.

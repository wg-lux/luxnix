package main

import (
	"bufio"
	"crypto/rand"
	"fmt"
	"io"
	"net/netip"
	"os"
	"os/exec"
	"regexp"
	"slices"
	"strings"
)

type wired struct {
	device, method, address, gateway string
	dns                              []string
}

func usable(ip netip.Addr) bool {
	return ip.Is4() && ip.IsGlobalUnicast() && ip.As4()[0] != 0 && ip.As4()[0] < 224
}

func onLink(prefix netip.Prefix, ip netip.Addr) bool {
	if !usable(ip) || !prefix.Contains(ip) {
		return false
	}
	if prefix.Bits() == 31 {
		return true
	}
	return ip != prefix.Masked().Addr() && prefix.Contains(ip.Next())
}

func (p wired) inventory(out io.Writer) {
	fmt.Fprintln(out, "host_nixos:")
	fmt.Fprintln(out, "  networking.networkmanager.enable: 'true'")
	field := func(key, value string) {
		fmt.Fprintf(out, "  networking.networkmanager.ensureProfiles.profiles.lux-wired.%s: {__nix_string__: %q}\n", key, value)
	}
	field("connection.id", "lux-wired")
	field("connection.type", "ethernet")
	field("connection.interface-name", p.device)
	field("ipv4.method", p.method)
	if p.address != "" {
		field("ipv4.address1", p.address)
	}
	if p.gateway != "" {
		field("ipv4.gateway", p.gateway)
	}
	if len(p.dns) > 0 {
		field("ipv4.dns", strings.Join(p.dns, ";")+";")
		field("ipv4.ignore-auto-dns", "true")
	}
}

type nmCommand func(...string) (string, error)

func nmcli(args ...string) (string, error) {
	cmd := exec.Command("nmcli", args...)
	cmd.Stdin, cmd.Stderr = os.Stdin, os.Stderr
	if args[0] == "device" {
		cmd.Stdout = os.Stderr
		return "", cmd.Run()
	}
	data, err := cmd.Output()
	return string(data), err
}

func (p wired) activate(run nmCommand) error {
	var id [16]byte
	if _, err := rand.Read(id[:]); err != nil {
		return err
	}
	id[6], id[8] = id[6]&15|64, id[8]&63|128
	uuid := fmt.Sprintf("%x-%x-%x-%x-%x", id[:4], id[4:6], id[6:8], id[8:10], id[10:])
	args := []string{"connection", "add", "save", "no", "type", "ethernet", "ifname", p.device, "con-name", "lux-install-" + p.device, "autoconnect", "no", "connection.uuid", uuid, "ipv4.method", p.method, "ipv4.may-fail", "no"}
	if p.address != "" {
		args = append(args, "ipv4.addresses", p.address)
	}
	if p.gateway != "" {
		args = append(args, "ipv4.gateway", p.gateway)
	}
	if len(p.dns) > 0 {
		args = append(args, "ipv4.dns", strings.Join(p.dns, ","), "ipv4.ignore-auto-dns", "yes")
	}
	if _, err := run(args...); err != nil {
		return fmt.Errorf("creating temporary profile: %w", err)
	}
	_, err := run("device", "checkpoint", "--timeout", "90", p.device, "--", "nmcli", "--wait", "35", "connection", "up", "uuid", uuid, "ifname", p.device)
	if err != nil {
		return fmt.Errorf("activation not confirmed, check NetworkManager on %s (temporary profile %s): %w", p.device, uuid, err)
	}
	return nil
}

// Do not prefetch input for the next process (inventory or nmcli).
type promptReader struct{ io.Reader }

func (r promptReader) Read(p []byte) (int, error) {
	if len(p) > 1 {
		p = p[:1]
	}
	return r.Reader.Read(p)
}

func network(in io.Reader, out, result io.Writer, run nmCommand) error {
	scan := bufio.NewScanner(promptReader{in})
	ask := func(label string) string {
		fmt.Fprintf(out, "\n  %s  › ", label)
		if !scan.Scan() {
			return ":q"
		}
		return strings.TrimSpace(scan.Text())
	}
	fmt.Fprintln(out, `
LuxNix  /  Networking     ·     :q cancels before confirmation

  1  Plan Ethernet for installation  ·  inventory YAML
  2  Fleet VPN and approved services  ·  inventory preview
  3  Connect this installer  ·  temporary Ethernet
  4  Add an SSH host key  ·  trust a machine on this computer

  5  Join this machine to the VPN
  6  Register a VPN client  ·  sign request or reserve server address
  7  Check VPN credentials and connectivity
  8  Renew or revoke a VPN certificate  ·  publish revocations`)
	var mode string
	for len(mode) != 1 || mode < "1" || mode > "8" {
		words := strings.Fields(ask("Choose 1–8"))
		if len(words) == 0 {
			continue
		}
		mode = words[0]
		if mode == ":q" || mode == "q" {
			return scan.Err()
		}
	}
	actions := map[string]string{
		"2": "fleet", "4": "ssh-host", "5": "vpn-join", "6": "vpn-register",
		"7": "vpn-check", "8": "vpn-manage",
	}
	if action, ok := actions[mode]; ok {
		_, err := fmt.Fprintln(result, action)
		return err
	}
	live := mode == "3"
	var devices []string
	if live {
		status, err := run("-t", "-f", "DEVICE,TYPE,STATE", "device", "status")
		if err != nil {
			return fmt.Errorf("check nmcli and NetworkManager on the installer: %w", err)
		}
		for _, line := range strings.Split(status, "\n") {
			parts := strings.Split(line, ":")
			if len(parts) == 3 && parts[1] == "ethernet" {
				devices = append(devices, parts[0])
				fmt.Fprintf(out, "  %s  ·  %s\n", parts[0], parts[2])
			}
		}
		if len(devices) == 0 {
			return fmt.Errorf("NetworkManager found no Ethernet devices")
		}
	} else {
		fmt.Fprintln(out, "Use the target's Ethernet name from ip link. This plan leaves the VPN reservation and live network alone.")
	}
	validName := regexp.MustCompile("^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}$")
	for {
		p := wired{method: "auto"}
		for {
			p.device = ask("Ethernet interface (e.g. enp2s0)")
			if p.device == ":q" {
				return scan.Err()
			}
			if validName.MatchString(p.device) && p.device != "lo" && (!live || slices.Contains(devices, p.device)) {
				break
			}
			fmt.Fprintln(out, "Use a valid Ethernet device name on the target.")
		}
		for {
			choice := strings.ToLower(ask("IPv4  [dhcp] or static"))
			if choice == ":q" {
				return scan.Err()
			}
			if choice == "" || choice == "dhcp" {
				break
			}
			if choice == "static" {
				p.method = "manual"
				break
			}
		}
		if p.method == "manual" {
			var subnet netip.Prefix
			for {
				p.address = ask("IPv4 address/prefix (e.g. 192.0.2.10/24)")
				if p.address == ":q" {
					return scan.Err()
				}
				prefix, err := netip.ParsePrefix(p.address)
				if err == nil && prefix.Bits() > 0 && onLink(prefix, prefix.Addr()) {
					subnet = prefix
					break
				}
				fmt.Fprintln(out, "Enter a usable IPv4 host address with prefix /1 to /31.")
			}
			for {
				p.gateway = ask("Gateway [blank for local subnet only]")
				if p.gateway == ":q" {
					return scan.Err()
				}
				if p.gateway == "" {
					break
				}
				ip, err := netip.ParseAddr(p.gateway)
				if err == nil && ip != subnet.Addr() && onLink(subnet, ip) {
					break
				}
				fmt.Fprintln(out, "Use a different usable address on this subnet.")
			}
		}
		for {
			s := ask("IPv4 DNS servers, space separated [blank for defaults]")
			if s == ":q" {
				return scan.Err()
			}
			p.dns = strings.Fields(s)
			valid := true
			for i, v := range p.dns {
				ip, err := netip.ParseAddr(v)
				if err != nil || !usable(ip) || slices.Contains(p.dns[:i], v) {
					valid = false
					break
				}
			}
			if valid {
				break
			}
			fmt.Fprintln(out, "Enter distinct IPv4 DNS addresses.")
		}
		address, gateway, dns := "DHCP", "DHCP", "DHCP"
		if p.address != "" {
			address, gateway, dns = p.address, "none", "none"
		}
		if p.gateway != "" {
			gateway = p.gateway
		}
		if len(p.dns) > 0 {
			dns = strings.Join(p.dns, ", ")
		}
		fmt.Fprintf(out, "\n  Review Ethernet  ·  %s\n  IPv4     %s\n  Gateway  %s\n  DNS      %s\n", p.device, address, gateway, dns)
		if live {
			fmt.Fprintln(out, "This changes the current machine and may disconnect SSH. Use a local console.\nThe profile is memory-only. Verify connectivity before confirming NetworkManager's 90-second checkpoint.")
			answer := ask("Type connect " + p.device + " to activate, r to restart, Enter to cancel")
			if answer == "r" {
				continue
			}
			if answer != "connect "+p.device {
				return scan.Err()
			}
			return p.activate(run)
		}
		answer := ask("Print YAML? [y/N] or r to restart")
		if answer == "r" {
			continue
		}
		if strings.EqualFold(answer, "y") {
			fmt.Fprintln(out, "Merge these keys into host_nixos in the target host_vars file. Review existing profiles before generating.")
			p.inventory(result)
		}
		return scan.Err()
	}
}

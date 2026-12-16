package main

import (
	"errors"
	"io"
	"strings"
	"testing"
)

func TestNetworkPlan(t *testing.T) {
	for _, tc := range []struct{ input, want, avoid string }{
		{"1\nlo\n${bad}\nenp1s0\n\n\ny\n", "ipv4.method: {__nix_string__: \"auto\"}", "ipv4.address1"},
		{"1\neth0\nstatic\n192.0.2.0/24\n192.0.2.255/24\n192.0.2.8/24\n192.0.2.8\n192.0.3.1\n192.0.2.1\nbad\n192.0.2.2 192.0.2.2\n192.0.2.2 192.0.2.3\ny\n", "ipv4.dns: {__nix_string__: \"192.0.2.2;192.0.2.3;\"}", "192.0.3.1"},
		{"1\neth0\nstatic\n192.0.2.0/31\n\n\nr\neth1\ndhcp\n\ny\n", "eth1", "eth0"},
		{"2\n", "fleet", "host_nixos"},
		{"4\n", "ssh-host", "fleet"},
		{"5\n", "vpn-join", "fleet"},
		{"6\n", "vpn-register", "fleet"},
		{"7\n", "vpn-check", "fleet"},
		{"9\n12\n8\n", "vpn-manage", "fleet"},
		{"1\neth0\nstatic\n:q\n", "", "host_nixos"},
		{"1\neth0\n\n\n", "", "host_nixos"},
	} {
		var result strings.Builder
		if err := network(strings.NewReader(tc.input), io.Discard, &result, nil); err != nil || !strings.Contains(result.String(), tc.want) || strings.Contains(result.String(), tc.avoid) {
			t.Fatal(tc.input, result.String(), err)
		}
	}
}

func TestNetworkHandoff(t *testing.T) {
	input := strings.NewReader("bad choice\n2 fleet\nnew\n")
	var result strings.Builder
	err := network(input, io.Discard, &result, nil)
	rest, _ := io.ReadAll(input)
	if err != nil || result.String() != "fleet\n" || string(rest) != "new\n" {
		t.Fatal(err, result.String(), string(rest))
	}
}

func TestInstallerNetwork(t *testing.T) {
	for _, tc := range []struct {
		answer      string
		fail, calls int
	}{
		{"", 0, 1}, {"connect eth1", 0, 1}, {"connect eth0", 0, 3}, {"connect eth0", 1, 1}, {"connect eth0", 2, 2}, {"connect eth0", 3, 3},
	} {
		var calls []string
		run := func(args ...string) (string, error) {
			calls = append(calls, strings.Join(args, " "))
			if len(calls) == tc.fail {
				return "", errors.New("nmcli failed")
			}
			return "wlan0:wifi:connected\neth0:ethernet:disconnected\n", nil
		}
		input := "3\nwlan0\neth0\nstatic\n192.0.2.10/24\n192.0.2.1\n192.0.2.53\n" + tc.answer + "\n"
		err := network(strings.NewReader(input), io.Discard, io.Discard, run)
		if (err != nil) != (tc.fail != 0) || len(calls) != tc.calls {
			t.Fatal(calls, err)
		}
		if len(calls) == 3 {
			for _, part := range []string{"save no", "autoconnect no", "ipv4.addresses 192.0.2.10/24", "ipv4.gateway 192.0.2.1", "ipv4.dns 192.0.2.53"} {
				if !strings.Contains(calls[1], part) {
					t.Fatal(calls)
				}
			}
			uuid := strings.Fields(strings.Split(calls[1], "connection.uuid ")[1])[0]
			if !strings.Contains(calls[2], "checkpoint --timeout 90 eth0 -- nmcli --wait 35 connection up uuid "+uuid+" ifname eth0") {
				t.Fatal(calls)
			}
		}
	}
}

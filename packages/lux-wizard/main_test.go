package main

import (
	"io"
	"reflect"
	"strings"
	"testing"
)

func TestInterview(t *testing.T) {
	c := catalog{Checkout: "/opt/lux", Servers: []route{{Host: "hub", Study: true}}, Prefix: "192.0.2.", Taken: []string{"used", "192.0.2.1"}, Purposes: []purpose{{ID: "server"}, {ID: "site", Study: true}}}
	for _, tc := range []struct {
		input string
		want  answers
	}{
		{"1\nused\nserver-a\n1\n2\n\n\n\ny\n", answers{Purpose: "server", Host: "server-a", Address: "192.0.2.2", Repo: "/opt/lux"}},
		{"site\nclient\n3\n/opt/lux\ny\n1\ninvalid key\ncenter_a\n\ny\n", answers{Purpose: "site", Host: "client", Address: "192.0.2.3", Repo: "/opt/lux", Center: "center_a", English: true, Server: "hub"}},
		{"2\na\n3\n\ny\n1\nsite\ny\nr\n1\nb\n4\n\n\n\ny\n", answers{Purpose: "server", Host: "b", Address: "192.0.2.4", Repo: "/opt/lux"}},
		{"1\na\n4\n\n\n\nn\n", answers{}}, {"1\n:q\n", answers{}}, {"1\na\n4\n\n\n\n", answers{}}, {"2\n", answers{}},
	} {
		got, err := interview(strings.NewReader(tc.input), io.Discard, c)
		if (tc.want.Host == "" && err != errCancelled) || (tc.want.Host != "" && err != nil) || !reflect.DeepEqual(got, tc.want) {
			t.Errorf("got %+v (%v), want %+v", got, err, tc.want)
		}
	}
}

func TestMissingStudyServer(t *testing.T) {
	c := catalog{Checkout: "/opt/lux", Prefix: "192.0.2.", Purposes: []purpose{{ID: "site", Study: true}}, Servers: []route{{Host: "other"}}}
	_, err := interview(strings.NewReader("1\nclient\n3\n\n\n"), io.Discard, c)
	if err == nil || !strings.Contains(err.Error(), "wizard-network.yml") {
		t.Fatal(err)
	}
}

func TestStandalone(t *testing.T) {
	c := catalog{Checkout: "/opt/lux", Prefix: "192.0.2.", Purposes: []purpose{{ID: "laptop"}}, Disks: []string{"one", "two", "three"}, RAID: map[string]int{"1": 2}}
	got, err := interview(strings.NewReader("1\nfirst\n2\n\n\n1\n1\n1 2\n2 3\ny\n"), io.Discard, c)
	if err != nil || got.Server != "" || got.Level != 1 || !reflect.DeepEqual(got.Selection, []int{1, 2, 3}) {
		t.Fatal(got, err)
	}
}

func TestTransfer(t *testing.T) {
	for _, tc := range []struct {
		mode, answer, steps string
		ok                  bool
	}{
		{"preview", "", "preview", true}, {"verify", "", "verify", true}, {"apply", "yes", "preview", false},
		{"apply", "publish 123456789abc  ", "preview apply verify", true},
	} {
		var steps []string
		err := transfer(strings.NewReader(tc.answer), io.Discard, tc.mode, func(phase, binding string) (string, error) {
			steps = append(steps, phase)
			if phase == "apply" && len(binding) != 64 {
				t.Fatal("missing review")
			}
			return "123456789abc" + strings.Repeat("0", 52), nil
		})
		if (err == nil) != tc.ok || strings.Join(steps, " ") != tc.steps {
			t.Fatal(err, steps)
		}
	}
}

func TestExistingAndFirstMachine(t *testing.T) {
	c := catalog{Checkout: "/opt/lux", Existing: []string{"old"}, Prefix: "192.0.2.", Taken: []string{"old", "192.0.2.1"}, Purposes: []purpose{{ID: "laptop"}}}
	for _, tc := range []struct{ input, action, host, address string }{
		{"network\n", "network", "", ""},
		{"encrypt\n", "encrypt", "", ""},
		{"new\n1\nhost\nnetwork\n", "network", "", ""},
		{"edit\n1\n1\n", "edit", "old", ""},
		{"1\nold\naddress\n1\n5\n", "address", "old", "192.0.2.5"},
		{"edit\nold\n3\n", "generate", "old", ""},
		{"edit\nold\n4\n", "continue", "old", ""},
		{"edit\nold\n5\n", "app", "old", ""},
		{"new\n1\nnewhost\n\n\n\ny\n", "", "newhost", "192.0.2.2"},
		{"first\n1\nnewhost\n\n\n\ny\n", "", "newhost", "192.0.2.2"},
	} {
		var out strings.Builder
		got, err := interview(strings.NewReader(tc.input), &out, c)
		if err != nil || got.Action != tc.action || got.Host != tc.host || got.Address != tc.address {
			t.Fatal(tc.input, got, err)
		}
		if tc.action == "edit" && strings.Contains(out.String(), "Purpose") {
			t.Fatal("new-machine prompt in edit")
		}
		if tc.host == "newhost" && !strings.Contains(out.String(), "No VPN connection") {
			t.Fatal("no offline hint")
		}
	}
}

func TestEncryption(t *testing.T) {
	menu := []string{"status progress", "check custody", "start backup", "resume guide", "verify disks", "start-no-backup skip copy"}
	for _, tc := range []struct{ input, want string }{
		{"", "cancel"}, {":q\n", "cancel"}, {"1\n", "status"}, {"verify\n", "verify"},
		{"start\ny\n:q\n", "cancel"}, {"resume\nwrong\ny\n", "cancel"},
		{"start\ny\n", "cancel"}, {"START\nback\n1\nyes\n", "status"},
		{"resume\ny\nb\ncheck\nwrong\ny\n", "check"},
		{"start\nwrong\nno\ny\n", "start"}, {"9\nstatus\ny\n", "status"},
		{"2\ny\n", "check"}, {"3\ny\ny\n", "start ram"},
		{"start\n\ny\n", "start"}, {"resume\nN\nY\n", "resume"},
		{"4\ny\ny\n", "resume ram"}, {"verify\ny\n", "verify"},
		{"6\nn\ny\n", "start-no-backup"}, {"start-no-backup\ny\ny\n", "start-no-backup ram"},
		{"6\ny\n\n", "cancel"},
	} {
		var out strings.Builder
		got := encryption(strings.NewReader(tc.input), &out, menu)
		if got != tc.want || (got != "cancel" && !strings.Contains(out.String(), "Selected: "+strings.Fields(got)[0])) {
			t.Errorf("%q: got %q, want %q; %s", tc.input, got, tc.want, out.String())
		}
	}
}

func TestDeferVPN(t *testing.T) {
	c := catalog{Checkout: "/opt/lux", Prefix: "192.0.2.", Purposes: []purpose{{ID: "server", VPN: true}}}
	var out strings.Builder
	got, err := interview(strings.NewReader("1\nhost\n8\n\n\ny\ny\n"), &out, c)
	if err != nil || !got.DeferVPN || !strings.Contains(out.String(), "OpenVPN client disabled") {
		t.Fatal(got, err, out.String())
	}
}

func TestQuitSettings(t *testing.T) {
	got, err := interview(strings.NewReader("1\n1\nq\n2\n"), io.Discard, catalog{Existing: []string{"host"}})
	if err != errCancelled || !reflect.DeepEqual(got, answers{}) {
		t.Fatal(got, err)
	}
}

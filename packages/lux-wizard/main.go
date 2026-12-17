// lux-wizard handles terminal interaction. The controller owns inventory policy.
package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os"
	"os/exec"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

type purpose struct {
	ID, Label     string
	Groups, Roles []string
	Study, VPN    bool
}
type route struct {
	Host, Label string
	Centers     []string
	Study       bool
}
type catalog struct {
	LocalAddresses []string
	Existing       []string
	LocalHost      string
	NetworkSeen    bool
	InventoryOnly  bool

	Checkout           string
	Servers, Inference []route
	Advice, Disks      []string
	RAID               map[string]int

	Purposes       []purpose
	Centers, Taken []string
	Prefix         string
}
type answers struct {
	Action                               string
	Purpose, Host, Address, Repo, Center string
	English, HubAdmin, DeferVPN          bool
	Server, Offload                      string
	Selection                            []int
	Level                                int
}

// Interface addresses are only a hint. Never probe a peer or infer trust.
func observeNetwork(c *catalog) {
	host, _ := os.Hostname()
	c.LocalHost = strings.Split(host, ".")[0]
	addresses, err := net.InterfaceAddrs()
	if err != nil {
		return
	}
	for _, a := range addresses {
		ip, _, err := net.ParseCIDR(a.String())
		if err == nil && ip.To4() != nil && strings.HasPrefix(ip.String(), c.Prefix) {
			c.NetworkSeen = true
			c.LocalAddresses = append(c.LocalAddresses, ip.String())
		}
	}
}

var errCancelled = errors.New("cancelled, no draft created")

func interview(in io.Reader, out io.Writer, c catalog) (answers, error) {
	scanner := bufio.NewScanner(in)
	stop := func() (answers, error) {
		if err := scanner.Err(); err != nil {
			return answers{}, err
		}
		return answers{}, errCancelled
	}
	taken := map[string]bool{}
	for _, v := range c.Taken {
		taken[v] = true
	}
	fmt.Fprintln(out, "\nLuxNix  /  Machine setup\nType :q to cancel. Inventory drafts leave disks and credentials unchanged.")
	for {
		var a answers
		var p purpose
		cancelled := false
		step := 0
		ask := func(label string, accept func(string) bool) {
			step++
			for !cancelled {
				fmt.Fprintf(out, "\n  %d  %s  › ", step, label)
				if !scanner.Scan() || strings.TrimSpace(scanner.Text()) == ":q" {
					cancelled = true
					return
				}
				answer := strings.TrimSpace(scanner.Text())
				if accept(answer) {
					return
				}
				if answer == "q" {
					cancelled = true
					return
				}
				fmt.Fprintln(out, "Invalid or already reserved. Try again.")
			}
		}
		yes := func(label string) bool {
			var answer bool
			ask(label+" [y/N]", func(s string) bool {
				answer = strings.EqualFold(s, "y")
				return answer || s == "" || strings.EqualFold(s, "n")
			})
			return answer
		}
		first := len(c.Existing) == 0
		handoff := func(s string) bool {
			if c.InventoryOnly || (s != "network" && s != "encrypt") {
				return false
			}
			a = answers{Action: s}
			return true
		}
		if !c.InventoryOnly {
			fmt.Fprintln(out, "At the opening prompt or when choosing a purpose, type network for Ethernet or fleet settings, or encrypt for in-place encryption on this computer.")
			fmt.Fprintln(out, "Switching wizards discards unsaved answers. Each asks before making changes.")
		}
		if !first {
			fmt.Fprintln(out, "\n  1  Edit an existing machine\n  2  Define a new machine\n  3  First installation · show explanations")
			ask("Edit, new or first", func(s string) bool {
				if handoff(s) {
					return true
				}
				switch strings.ToLower(s) {
				case "1", "edit":
					a.Action = "edit"
				case "2", "new":
				case "3", "first":
					first = true
				default:
					return false
				}
				return true
			})
			if cancelled {
				return stop()
			}
		}
		if a.Action == "network" || a.Action == "encrypt" {
			return a, nil
		}
		if a.Action == "edit" {
			for i, host := range c.Existing {
				marker := ""
				if host == c.LocalHost {
					marker = "  · this hostname"
				}
				fmt.Fprintf(out, "  %2d  %s%s\n", i+1, host, marker)
			}
			ask("Inventory hostname or number", func(s string) bool {
				for i, h := range c.Existing {
					if s == h || s == strconv.Itoa(i+1) {
						a.Host = h
						return true
					}
				}
				return false
			})
			if cancelled {
				return stop()
			}
			fmt.Fprintln(out, "  1  Edit host YAML in a private copy\n  2  Change the inventory address\n  3  Validate and regenerate with Autoconf\n  4  Continue its fresh installation")
			if !c.InventoryOnly {
				fmt.Fprintln(out, "  5  Add a container application · optional Nginx HTTPS")
			}
			ask("Choose an action", func(s string) bool {
				switch s {
				case "1", "settings":
					return true
				case "2", "address":
					a.Action = "address"
					return true
				case "3", "generate":
					a.Action = "generate"
					return true
				case "5", "app":
					if c.InventoryOnly {
						return false
					}
					a.Action = "app"
					return true
				case "4", "continue":
					a.Action = "continue"
					return true
				}
				return false
			})
			if cancelled {
				return stop()
			}
			if a.Action != "address" {
				return a, nil
			}
		} else {
			if first {
				fmt.Fprintln(out, "\nFirst installation  /  docs/getting-started.md#start-on-bare-metal")
				fmt.Fprintln(out, "Nix runs tools. NixOS is the installed system. Devenv provides this project’s commands.")
				fmt.Fprintln(out, "Choose a purpose to inherit settings. A laptop can start with encrypted local custody.")
				fmt.Fprintln(out, "Enter the permanent checkout path for the target. You can defer disks and server enrollment.")
				fmt.Fprintln(out, "After review, Autoconf renders NixOS files. The installer asks separately before erasure.")
			}
			for _, tip := range c.Advice {
				fmt.Fprintln(out, "  ·", tip)
			}
			for i, item := range c.Purposes {
				fmt.Fprintf(out, "  %d  %-16s %s\n", i+1, item.ID, item.Label)
			}
			ask("Purpose", func(s string) bool {
				if handoff(s) {
					return true
				}
				for i, item := range c.Purposes {
					if s == item.ID || s == strconv.Itoa(i+1) {
						p = item
						a.Purpose = item.ID
						return true
					}
				}
				return false
			})
			if a.Action != "" {
				return a, nil
			}
			ask("Unused hostname", func(s string) bool {
				a.Host = s
				return regexp.MustCompile("^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$").MatchString(s) && !taken[s]
			})
		}
		if cancelled {
			return stop()
		}
		prompt := "Reserved address or last octet (" + c.Prefix + "…)"
		suggestion := ""
		if !c.NetworkSeen || first || a.Action == "" {
			if !c.NetworkSeen {
				fmt.Fprintln(out, "\nNo active address on this computer matches the managed subnet. The VPN may be offline or not configured.")
			}
			fmt.Fprintln(out, "No VPN connection is needed. Autoconf records an address for later use. This does not activate a VPN.")
			if a.Action == "" {
				for n := 1; n < 255; n++ {
					candidate := c.Prefix + strconv.Itoa(n)
					if !taken[candidate] && !slices.Contains(c.LocalAddresses, candidate) {
						suggestion = candidate
						break
					}
				}
				if suggestion != "" {
					fmt.Fprintln(out, "Check external reservations before accepting the next free inventory address.")
					prompt = "Reserve for later [" + suggestion + "] or enter an address"
				}
			}
		}
		if !c.InventoryOnly {
			fmt.Fprintln(out, "Type network here to leave this draft and open networking.")
		}
		ask(prompt, func(s string) bool {
			if s == "network" && handoff(s) {
				return true
			}
			if s == "" {
				s = suggestion
			}
			if !strings.Contains(s, ".") {
				s = c.Prefix + s
			}
			a.Address = s
			ip, err := netip.ParseAddr(s)
			return err == nil && ip.Is4() && strings.HasPrefix(s, c.Prefix) && ip.As4()[3] != 0 && ip.As4()[3] != 255 && !taken[s]
		})
		if cancelled {
			return stop()
		}
		if a.Action == "address" || a.Action == "network" {
			return a, nil
		}
		label := "Permanent deployment checkout"
		if c.Checkout != "" {
			label += " [" + c.Checkout + "]"
		}
		ask(label, func(s string) bool {
			if s == "" {
				s = c.Checkout
			}
			a.Repo = s
			return regexp.MustCompile("^(/[a-zA-Z0-9_-]+)+$").MatchString(s) && !strings.HasPrefix(s+"/", "/tmp/")
		})
		a.English = yes("Use the English language group?")
		choose := func(label string, items []route, optional bool) string {
			if cancelled {
				return ""
			}
			if optional {
				fmt.Fprintln(out, "  0  Keep local")
			}
			for i, v := range items {
				fmt.Fprintf(out, "  %d  %s  %s\n", i+1, v.Host, v.Label)
			}
			var selected string
			ask(label, func(s string) bool {
				if optional && (s == "0" || s == "") {
					return true
				}
				for i, v := range items {
					if s == v.Host || s == strconv.Itoa(i+1) {
						selected = v.Host
						return true
					}
				}
				return false
			})
			return selected
		}
		if p.VPN && !cancelled {
			fmt.Fprintln(out, "This role enables OpenVPN. Keeping it requires the client certificate, key, CA and TLS-auth key before installation.")
			a.DeferVPN = yes("Defer VPN enrollment and install without the VPN client?")
		}
		var servers []route
		for _, v := range c.Servers {
			if !p.Study || v.Study {
				servers = append(servers, v)
			}
		}
		if len(servers) > 0 {
			a.Server = choose("Central secrets server", servers, !p.Study)
		} else if p.Study && !cancelled {
			return answers{}, fmt.Errorf("study enrollment needs an approved server and receiver in wizard-network.yml")
		} else if !cancelled {
			fmt.Fprintln(out, "  Local Ansible Vault · no server required")
		}
		if p.Study && !cancelled {
			fmt.Fprintln(out, "\nReceiver centers (verify approval separately)")
			for i, key := range c.Centers {
				fmt.Fprintf(out, "  %d  %s\n", i+1, key)
			}
			ask("Approved center number or exact key", func(s string) bool {
				if i, err := strconv.Atoi(s); err == nil && i > 0 && i <= len(c.Centers) {
					s = c.Centers[i-1]
				}
				a.Center = s
				return regexp.MustCompile("^[a-z][a-z0-9_-]*$").MatchString(s)
			})
			a.HubAdmin = yes("Grant the reviewed enrollment administrator group access?")
			var routes []route
			for _, r := range c.Inference {
				for _, center := range r.Centers {
					if center == a.Center {
						routes = append(routes, r)
					}
				}
			}
			if len(routes) > 0 {
				a.Offload = choose("Inference offload", routes, true)
			} else {
				fmt.Fprintln(out, "  No approved inference offload for this center. Keeping local settings.")
			}

		}
		if !cancelled && len(c.Disks) > 0 {
			for i, d := range c.Disks {
				fmt.Fprintf(out, "  %d  %s\n", i+1, d)
			}
			ask("Fresh root disk number or Enter to defer", func(s string) bool {
				if s == "" {
					return true
				}
				n, err := strconv.Atoi(s)
				if err != nil || n < 1 || n > len(c.Disks) {
					return false
				}
				a.Selection = []int{n}
				return true
			})
			if len(a.Selection) > 0 {
				choices := []string{}
				for _, level := range []string{"1", "10"} {
					if n := c.RAID[level]; n > 0 && len(c.Disks) > n {
						choices = append(choices, level)
					}
				}
				if len(choices) > 0 {
					ask("Encrypted archive RAID "+strings.Join(choices, " or ")+" [Enter for none]", func(s string) bool {
						if s == "" {
							return true
						}
						for _, level := range choices {
							if s == level {
								a.Level, _ = strconv.Atoi(level)
								return true
							}
						}
						return false
					})
					if a.Level != 0 {
						count := c.RAID[strconv.Itoa(a.Level)]
						ask(fmt.Sprintf("Choose %d separate archive disks by number, space separated", count), func(s string) bool {
							fields := strings.Fields(s)
							if len(fields) != count {
								return false
							}
							used := map[int]bool{a.Selection[0]: true}
							selected := a.Selection[:1]
							for _, field := range fields {
								n, err := strconv.Atoi(field)
								if err != nil || n < 1 || n > len(c.Disks) || used[n] {
									return false
								}
								used[n] = true
								selected = append(selected, n)
							}
							a.Selection = selected
							return true
						})
					}
				}
			}
		}
		if cancelled {
			return stop()
		}
		fmt.Fprintf(out, "\nReview  /  %s  ·  %s  ·  %s\n  Checkout  %s\n  Groups    %s\n", a.Host, a.Address, a.Purpose, a.Repo, strings.Join(p.Groups, ", "))
		if a.Server == "" {
			fmt.Fprintln(out, "  Secrets   local Ansible Vault")
		} else {
			fmt.Fprintln(out, "  Secrets  ", a.Server)
		}
		if a.DeferVPN {
			fmt.Fprintln(out, "  VPN       deferred · inventory address reserved, OpenVPN client disabled")
		}
		if a.Offload != "" {
			fmt.Fprintln(out, "  Remote inference  ", a.Offload)
		}
		if len(a.Selection) == 0 {
			fmt.Fprintln(out, "  Storage   deferred · review disks before installation")
		}
		for i, n := range a.Selection {
			role := "root"
			if i > 0 {
				role = fmt.Sprintf("RAID%d /archive", a.Level)
			}
			fmt.Fprintf(out, "  %s  %s\n", role, c.Disks[n-1])
		}
		if len(p.Roles) > 0 {
			fmt.Fprintln(out, "  Roles    ", strings.Join(p.Roles, ", "))
		}
		if a.English {
			fmt.Fprintln(out, "  + language_english")
		}
		if p.Study {
			fmt.Fprintf(out, "  Site node  %s  ·  center %s  ·  admin access %t\n", a.Host, a.Center, a.HubAdmin)
		}
		var choice string
		ask("Create draft? [y]es / [r]estart / [N]o", func(s string) bool {
			choice = strings.ToLower(s)
			return choice == "y" || choice == "r" || choice == "n" || choice == ""
		})
		switch choice {
		case "y":
			return a, nil
		case "r":
			continue
		default:
			return stop()
		}
	}
}

// Keep values and API credentials inside the Python vault adapter.
func transfer(in io.Reader, out io.Writer, mode string, run func(string, string) (string, error)) error {
	if mode == "verify" {
		_, err := run("verify", "")
		return err
	}
	if mode != "preview" && mode != "apply" {
		return fmt.Errorf("unknown transfer mode")
	}
	binding, err := run("preview", "")
	if err != nil || mode == "preview" {
		return err
	}
	if !regexp.MustCompile("^[0-9a-f]{64}$").MatchString(binding) {
		return fmt.Errorf("invalid preview")
	}
	phrase := "publish " + binding[:12]
	fmt.Fprintf(out, "Confirm the displayed destination, backup and record list. Type %q to create missing records only › ", phrase)
	scanner := bufio.NewScanner(in)
	if !scanner.Scan() || strings.TrimSpace(scanner.Text()) != phrase {
		return fmt.Errorf("cancelled")
	}
	if _, err = run("apply", binding); err != nil {
		return err
	}
	_, err = run("verify", binding)
	return err
}

func encryption(in io.Reader, out io.Writer, menu []string) string {
	scanner := bufio.NewScanner(in)
	ask := func(prompt string) string {
		fmt.Fprint(out, prompt, " › ")
		if !scanner.Scan() {
			return ":q"
		}
		return strings.TrimSpace(scanner.Text())
	}
	fmt.Fprintln(out, "\nLuxNix  /  In-place encryption     ·     :q to cancel")
	fmt.Fprintln(out, "Keep a tested independent backup and recovery access. A local copy shares the disk risk.")
	confirm := func(prompt string) string {
		for {
			switch strings.ToLower(ask(prompt + " [y/N, b = back]")) {
			case "y", "yes":
				return "yes"
			case "", "n", "no":
				return "no"
			case "b", "back":
				return "back"
			case ":q", "q":
				return "cancel"
			default:
				fmt.Fprintln(out, "Use y, n, b or :q. No step has started.")
			}
		}
	}
menuLoop:
	for {
		for i, item := range menu {
			fmt.Fprintf(out, "  %d  %s\n", i+1, item)
		}
		answer := strings.ToLower(ask("Choose a step by name or number [cancel]"))
		if answer == "" || answer == ":q" || answer == "q" {
			return "cancel"
		}
		for i, item := range menu {
			key, _, _ := strings.Cut(item, " ")
			if answer != key && answer != strconv.Itoa(i+1) {
				continue
			}
			if key == "start" || key == "start-no-backup" || key == "resume" {
				fmt.Fprintln(out, "Pause application writes. The guide can update recovery media and advance encryption.")
				fmt.Fprintln(out, "For Secure Boot, choose N and use signed staging.")
				switch confirm("Offer one-shot RAM boot and a separately confirmed reboot?") {
				case "yes":
					key += " ram"
				case "back":
					continue menuLoop
				case "cancel":
					return "cancel"
				}
			}
			fmt.Fprintln(out, "Selected:", item)
			if key == "status" || key == "verify" {
				return key
			}
			if strings.HasSuffix(key, " ram") {
				fmt.Fprintln(out, "Includes the RAM boot offer.")
			}
			switch confirm("Run this step?") {
			case "yes":
				return key
			case "back":
				continue menuLoop
			default:
				return "cancel"
			}
		}
		fmt.Fprintln(out, "Choose a listed step or :q.")
	}
}

func main() {
	if len(os.Args) == 2 && os.Args[1] == "network" {
		if err := network(os.Stdin, os.Stderr, os.Stdout, nmcli); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		return
	}
	if len(os.Args) > 2 && os.Args[1] == "encrypt" {
		fmt.Println(encryption(os.Stdin, os.Stderr, os.Args[2:]))
		return
	}
	if len(os.Args) == 5 && os.Args[1] == "transfer" {
		err := transfer(os.Stdin, os.Stderr, os.Args[4], func(phase, binding string) (string, error) {
			cmd := exec.Command(os.Args[2], "-m", "lx_administration.wizard_transfer", os.Args[3], phase, binding)
			cmd.Stderr = os.Stderr
			result, err := cmd.Output()
			return strings.TrimSpace(string(result)), err
		})
		if err != nil {
			fmt.Fprintln(os.Stderr, "Transfer stopped. Keep local custody and review before retrying.", err)
			os.Exit(1)
		}
		if os.Args[4] == "preview" {
			fmt.Fprintln(os.Stderr, "Preview only. No changes.")
		} else {
			fmt.Fprintln(os.Stderr, "All selected values verified. Local vault retained. Test consumers before switching.")
		}
		return
	}

	var c catalog
	if len(os.Args) != 2 || json.Unmarshal([]byte(os.Args[1]), &c) != nil || len(c.Purposes) == 0 {
		fmt.Fprintln(os.Stderr, "Start with luxnix wizard")
		os.Exit(2)
	}
	observeNetwork(&c)
	a, err := interview(os.Stdin, os.Stderr, c)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		if errors.Is(err, errCancelled) {
			os.Exit(3)
		}
		os.Exit(1)
	}
	if json.NewEncoder(os.Stdout).Encode(a) != nil {
		os.Exit(1)
	}
}

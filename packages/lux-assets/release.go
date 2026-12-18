package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"sync"
)

type source struct{ Revision, Lock string }

type target struct {
	Source                                           source
	Terminology                                      json.RawMessage
	Annotate                                         string
	Host, Address, Current, Profile, Desired, Action string
	password                                         []byte
}

func controller(args ...string) *exec.Cmd {
	cmd := exec.Command("python", append([]string{"-m", "lx_administration.fleet_release"}, args...)...)
	cmd.Env = append(os.Environ(), "LUX_ASSETS_BIN="+os.Args[0])
	return cmd
}

// Finish every worker, including acknowledgement on healthy peers after a failure.
func wave(hosts []target, phase string, worker func(string, target) error) error {
	failures := make(chan error, len(hosts))
	var wg sync.WaitGroup
	for _, h := range hosts {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if err := worker(phase, h); err != nil {
				failures <- fmt.Errorf("%s %s: %w", h.Host, phase, err)
			}
		}()
	}
	wg.Wait()
	close(failures)
	var result error
	for err := range failures {
		result = errors.Join(result, err)
	}
	return result
}

func deploy(phase string, h target) error {
	data, err := json.Marshal(h)
	if err != nil {
		return err
	}
	cmd := controller(phase, string(data))
	cmd.Stdin = bytes.NewReader(h.password)
	cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
	return cmd.Run()
}

func publishRelease(plan []byte, expected string, ask bool, worker func(string, target) error) error {
	var p struct {
		source
		Hosts []target
	}
	if err := json.Unmarshal(plan, &p); err != nil {
		return err
	}
	if p.Revision == "" || p.Lock == "" || len(p.Hosts) == 0 {
		return errors.New("incomplete release plan")
	}
	id, err := sum(bytes.NewReader(plan))
	if err != nil {
		return err
	}
	fmt.Printf("Revision %s  flake.lock SHA256 %s\n", p.Revision, p.Lock)
	var changes []target
	phase := ""
	for _, h := range p.Hosts {
		fmt.Printf("%s %s %s  active=%s profile=%s desired=%s\n", h.Host, h.Address, h.Action, h.Current, h.Profile, h.Desired)
		if h.Annotate != "" {
			fmt.Printf("  LX-Annotate %s (full system switch, automatic rollback, reconcile migrated data separately)\n", h.Annotate)
		}
		if len(h.Terminology) > 0 {
			fmt.Printf("  %s\n", h.Terminology)
		}
		switch h.Action {
		case "switch", "publish":
			if phase != "" && phase != h.Action {
				return errors.New("mixed system and terminology changes")
			}
			phase = h.Action
			h.Source = p.source
			changes = append(changes, h)
		case "current", "offline", "excluded", "status":
		default:
			return errors.New("unknown release action")
		}
	}
	fmt.Println("Plan SHA256", id)
	if expected == "" {
		return nil
	}
	if expected != id {
		return errors.New("plan changed; review a new plan")
	}
	if phase == "publish" {
		if err := worker("retain", changes[0]); err != nil {
			return err
		}
	}
	if len(changes) == 0 {
		return nil
	}
	if ask {
		for i, h := range changes {
			cmd := exec.Command("systemd-ask-password", "--user", "sudo password for "+h.Host+" ("+h.Address+")")
			cmd.Stdin, cmd.Stderr = os.Stdin, os.Stderr
			password, err := cmd.Output()
			if err != nil || len(bytes.TrimSpace(password)) == 0 {
				return fmt.Errorf("%s: password unavailable", h.Host)
			}
			defer clear(password)
			changes[i].password = password
		}
	}
	if err := wave(changes, "prepare", worker); err != nil {
		return err
	}
	return wave(changes, phase, worker)
}

func release(args []string) error {
	usage := errors.New("usage: release [annotate|terminology] plan | apply SHA256 [--ask-sudo-password] | terminology status | terminology rollback RELEASE_ID [SHA256 [--ask-sudo-password]]")
	mode := []string{"plan"}
	if len(args) > 0 && args[0] == "annotate" {
		mode = append(mode, "annotate")
		args = args[1:]
	} else if len(args) > 0 && args[0] == "terminology" {
		mode = append(mode, "terminology")
		args = args[1:]
		if len(args) == 1 && args[0] == "status" {
			mode = append(mode, "status")
			args = []string{"plan"}
		}
		if len(args) >= 2 && args[0] == "rollback" && pin.MatchString(args[1]) {
			mode = append(mode, args[1])
			if len(args) == 2 {
				args = []string{"plan"}
			} else {
				args = append([]string{"apply"}, args[2:]...)
			}
		}
	}
	expected := ""
	if (len(args) == 2 || len(args) == 3 && args[2] == "--ask-sudo-password") && args[0] == "apply" && pin.MatchString(args[1]) {
		expected = args[1]
	} else if len(args) != 1 || args[0] != "plan" {
		return usage
	}
	cmd := controller(mode...)
	cmd.Stderr = os.Stderr
	plan, err := cmd.Output()
	if err != nil {
		return err
	}
	return publishRelease(plan, expected, len(args) == 3, deploy)
}

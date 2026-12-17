package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"
)

func TestReleaseApproval(t *testing.T) {
	for _, args := range [][]string{{}, {"apply"}, {"apply", ""}, {"apply", strings.Repeat("a", 64), "--force"}, {"plan", "all"}} {
		if release(args) == nil {
			t.Fatalf("accepted %q", args)
		}
	}
	plan := []byte(`{"Revision":"r","Lock":"l","Hosts":[{"Host":"a","Action":"current"},{"Host":"b","Action":"offline"}]}`)
	id, _ := sum(bytes.NewReader(plan))
	if err := publishRelease(plan, id, false, nil); err != nil {
		t.Fatal(err)
	}
	if publishRelease(bytes.Replace(plan, []byte("current"), []byte("switch"), 1), id, false, nil) == nil {
		t.Fatal("accepted drift")
	}
	changed := bytes.Replace(plan, []byte("current"), []byte("switch"), 1)
	approved, _ := sum(bytes.NewReader(changed))
	phases := make(chan string, 4)
	err := publishRelease(changed, approved, false, func(phase string, h target) error {
		phases <- phase + " " + h.Host + " " + h.Source.Revision
		return errors.New("sudo denied")
	})
	if err == nil || len(phases) != 1 || <-phases != "prepare a r" {
		t.Fatal("failed preparation must block every switch")
	}
	data, _ := json.Marshal(target{Host: "a", password: []byte("private")})
	if bytes.Contains(data, []byte("password")) || bytes.Contains(data, []byte("private")) {
		t.Fatal("serialized credential")
	}
}

func TestWaveRunsConcurrentlyAndReportsFailure(t *testing.T) {
	entered := make(chan string, 2)
	resume := make(chan struct{})
	defer close(resume)
	result := make(chan error, 1)
	go func() {
		result <- wave([]target{{Host: "a"}, {Host: "b"}}, "switch", func(phase string, h target) error {
			entered <- h.Host
			<-resume
			if h.Host == "b" {
				return errors.New("refused")
			}
			return nil
		})
	}()
	for range 2 {
		select {
		case <-entered:
		case <-time.After(5 * time.Second):
			t.Fatal("workers did not overlap")
		}
	}
	resume <- struct{}{}
	resume <- struct{}{}
	if err := <-result; err == nil || !strings.Contains(err.Error(), "b switch: refused") {
		t.Fatal(err)
	}
}

func TestTerminologyWaves(t *testing.T) {
	plan := []byte(`{"Revision":"r","Lock":"l","Hosts":[{"Host":"a","Action":"publish","Terminology":{"release":"abc"}}]}`)
	id, _ := sum(bytes.NewReader(plan))
	var phases []string
	err := publishRelease(plan, id, false, func(phase string, h target) error {
		phases = append(phases, phase)
		if !bytes.Contains(h.Terminology, []byte("abc")) {
			return errors.New("lost release pins")
		}
		return nil
	})
	if err != nil || strings.Join(phases, ",") != "retain,prepare,publish" {
		t.Fatal(phases, err)
	}
	for _, args := range [][]string{{"terminology", "rollback", "../"}, {"terminology", "status", "all"}, {"terminology", "rollback", id, ""}} {
		if release(args) == nil {
			t.Fatal(args)
		}
	}
}

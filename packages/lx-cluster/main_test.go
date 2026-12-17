package main

import (
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"fmt"
	"io"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func pool(t *testing.T) *coordinator {
	return &coordinator{cfg: config{Site: "site", Cluster: "compute", Catalog: "v1", Lease: 30, Members: map[string]int{"gs-01": 2, "gs-02": 1}}, nodes: map[string]observation{}, state: filepath.Join(t.TempDir(), "limits.json")}
}

func TestAdmission(t *testing.T) {
	c := pool(t)
	cert := &x509.Certificate{DNSNames: []string{"gs-01"}}
	r := report{Node: "gs-01", Cluster: "compute", Site: "site", Session: "one", Slots: 2, Catalog: "v1", Healthy: true, Running: 2}
	now := time.Now()
	for _, mutate := range []func(*report){
		func(x *report) { x.Node = "gs-02" }, func(x *report) { x.Site = "other" }, func(x *report) { x.Cluster = "other" },
		func(x *report) { x.Active = 3 }, func(x *report) { x.Slots = 3 }, func(x *report) { x.Running = -1 },
	} {
		bad := r
		mutate(&bad)
		if _, err := c.admit(cert, bad, now); err == nil {
			t.Fatal("accepted invalid report")
		}
	}
	check := func(want int, state string, free int) {
		t.Helper()
		n, err := c.admit(cert, r, now)
		s := c.snapshot(now)["gs-01"]
		if err != nil || n != want || s.State != state || s.Free != free {
			t.Fatal(n, err, s)
		}
	}
	check(2, "ready", 2)
	r.Active = 2
	check(2, "busy", 0)
	r.Catalog = "old"
	check(0, "incompatible", 0)
	r.Catalog = "v1"
	if err := c.change(r.Node, 0); err != nil {
		t.Fatal(err)
	}
	check(0, "draining", 0)
	r.Active, r.Running = 0, 0
	check(0, "drained", 0)
	data, err := os.ReadFile(c.state)
	var limits map[string]int
	if err != nil || json.Unmarshal(data, &limits) != nil || len(limits) != 1 || limits[r.Node] != 0 {
		t.Fatal("lost drain")
	}
	if c.change("unknown", 1) == nil || c.change(r.Node, 3) == nil {
		t.Fatal("exceeded enrollment")
	}
	if err := c.change(r.Node, 1); err != nil {
		t.Fatal(err)
	}
	r.Running = 1
	check(1, "ready", 1)
	if err := c.change(r.Node, -1); err != nil {
		t.Fatal(err)
	}
	check(2, "draining", 0)
	r.Session = "other"
	if _, err := c.admit(cert, r, now); err == nil {
		t.Fatal("duplicate session")
	}
	now = now.Add(30 * time.Second)
	if s := c.snapshot(now)[r.Node]; s.State != "offline" || s.Free != 0 {
		t.Fatal(s)
	}
	r.Running = 2
	check(2, "ready", 2)
}

func TestNoUnauthenticatedHeartbeat(t *testing.T) {
	w := httptest.NewRecorder()
	pool(t).routes().ServeHTTP(w, httptest.NewRequest("POST", "/v1/heartbeat", nil))
	if w.Code != 403 {
		t.Fatal(w.Code)
	}
}

func TestConcurrentReports(t *testing.T) {
	c := pool(t)
	for i := 3; i <= 16; i++ {
		c.cfg.Members[fmt.Sprintf("gs-%02d", i)] = i
	}
	if err := c.change("gs-01", 0); err != nil {
		t.Fatal(err)
	}
	var wg sync.WaitGroup
	for node, slots := range c.cfg.Members {
		wg.Add(1)
		go func(id string, n int) {
			defer wg.Done()
			for i := 0; i < 100; i++ {
				granted, err := c.admit(&x509.Certificate{DNSNames: []string{id}}, report{Node: id, Cluster: "compute", Site: "site", Catalog: "v1", Session: id, Slots: n}, time.Now())
				if err != nil || id == "gs-01" && granted != 0 || id != "gs-01" && granted != n {
					t.Errorf("%s unexpected grant %d: %v", id, granted, err)
				}
				c.snapshot(time.Now())
			}
		}(node, slots)
	}
	wg.Wait()
}

func TestRestartFencesOwnerWithoutRestoringHealth(t *testing.T) {
	now := time.Now()
	first := pool(t)
	cert := &x509.Certificate{DNSNames: []string{"gs-01"}}
	r := report{Node: "gs-01", Cluster: "compute", Site: "site", Catalog: "v1", Session: "one", Slots: 2}
	if n, err := first.admit(cert, r, now); err != nil || n != 2 {
		t.Fatal(n, err)
	}
	if err := first.change(r.Node, 0); err != nil {
		t.Fatal(err)
	}
	if checkDrained(first.snapshot(now), []string{r.Node}) == nil {
		t.Fatal("pre-drain sample accepted")
	}
	restarted := pool(t)
	restarted.state = first.state
	restarted.cfg.Lease = 4
	if err := restarted.restore(now); err != nil {
		t.Fatal(err)
	}
	if restarted.snapshot(now)[r.Node].State != "offline" {
		t.Fatal("restored stale health")
	}
	other := r
	other.Session = "two"
	if _, err := restarted.admit(cert, other, now.Add(5*time.Second)); err == nil {
		t.Fatal("lost prior lease")
	}
	if n, err := restarted.admit(cert, r, now.Add(6*time.Second)); err != nil || n != 0 {
		t.Fatal(n, err)
	}
	status := restarted.snapshot(now.Add(6 * time.Second))
	if err := checkDrained(status, []string{r.Node}); err != nil {
		t.Fatal(err)
	}
	if checkDrained(status, nil) == nil || checkDrained(status, []string{"unknown"}) == nil {
		t.Fatal("offline or unknown target admitted")
	}
	if checkDrained(restarted.snapshot(now.Add(11*time.Second)), []string{r.Node}) == nil {
		t.Fatal("expired confirmation accepted")
	}
	if n, err := restarted.admit(cert, other, now.Add(31*time.Second)); err != nil || n != 0 {
		t.Fatal(n, err)
	}
	if err := restarted.change(r.Node, -1); err != nil {
		t.Fatal(err)
	}
	if err := restarted.change(r.Node, 0); err != nil {
		t.Fatal(err)
	}
	if checkDrained(restarted.snapshot(now.Add(31*time.Second)), []string{r.Node}) == nil {
		t.Fatal("confirmation reused")
	}
}

func TestOwnershipFailsClosed(t *testing.T) {
	c := pool(t)
	now := time.Now()
	cert := &x509.Certificate{DNSNames: []string{"gs-01"}}
	r := report{Node: "gs-01", Cluster: "compute", Site: "site", Catalog: "v1", Session: "one", Slots: 2}
	path := c.state
	c.state = filepath.Join(path, "missing")
	if n, err := c.admit(cert, r, now); n != 0 || err == nil || len(c.nodes) != 0 {
		t.Fatal("granted uncommitted ownership")
	}
	c.state = path
	if _, err := c.admit(cert, r, now); err != nil {
		t.Fatal(err)
	}
	c.cfg.Site = "other"
	if c.restore(now) == nil {
		t.Fatal("accepted another site")
	}
	c.cfg.Site = "site"
	if err := os.WriteFile(path+".owners", []byte("{"), 0600); err != nil {
		t.Fatal(err)
	}
	if c.restore(now) == nil {
		t.Fatal("accepted damaged state")
	}
}

func TestMetrics(t *testing.T) {
	c := pool(t)
	scrape := func(code int, names ...string) string {
		t.Helper()
		r := httptest.NewRequest("GET", "/metrics", nil)
		r.TLS = &tls.ConnectionState{VerifiedChains: [][]*x509.Certificate{{{DNSNames: names}}}}
		w := httptest.NewRecorder()
		c.routes().ServeHTTP(w, r)
		if w.Code != code {
			t.Fatal(w.Code)
		}
		return w.Body.String()
	}
	scrape(404, "monitor")
	c.cfg.MetricsClient = "monitor"
	scrape(403, "gs-01")
	scrape(403, "monitor", "other")
	cert := &x509.Certificate{DNSNames: []string{"gs-01"}}
	r := report{Node: "gs-01", Cluster: "compute", Site: "site", Session: "private", Slots: 2, Running: 2, Active: 1, Healthy: true, Catalog: "v1"}
	for _, age := range []time.Duration{2 * time.Minute, time.Minute, 0} {
		if _, err := c.admit(cert, r, time.Now().Add(-age)); err != nil {
			t.Fatal(err)
		}
	}
	body := scrape(200, "monitor")
	for _, s := range []string{"nodes_registered 1", "nodes_ready 1", "nodes_draining 0", "lease_expirations_total 2", `worker_capacity{node="gs-01"} 2`, `worker_active_jobs{node="gs-01"} 1`, `heartbeat_age_seconds{node="gs-01"} `} {
		if !strings.Contains(body, "lx_cluster_"+s) {
			t.Fatal(body)
		}
	}
	if strings.Contains(body, "private") || strings.Contains(body, `heartbeat_age_seconds{node="gs-02"}`) {
		t.Fatal(body)
	}
	if err := c.change("gs-01", 0); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(scrape(200, "monitor"), "nodes_draining 1") {
		t.Fatal("missing drain")
	}
	c.snapshot(time.Now().Add(time.Minute))
	c.snapshot(time.Now().Add(time.Minute))
	if c.expirations != 3 {
		t.Fatal(c.expirations)
	}
}

func TestCapacityFreshness(t *testing.T) {
	var latest atomic.Pointer[sample]
	rd, wr := io.Pipe()
	defer rd.Close()
	defer wr.Close()
	done := make(chan struct{})
	go func() { readCapacity(rd, 2, &latest); close(done) }()
	var r report
	for _, line := range []string{"0", "1", "2", "3", "-1", "bad", "1"} {
		if _, err := fmt.Fprintln(wr, line); err != nil {
			t.Fatal(err)
		}
		// A second read means the scanner processed the previous complete line.
		if _, err := wr.Write(nil); err != nil {
			t.Fatal(err)
		}
		s := latest.Load()
		r.refresh(s, time.Now())
		if line == "3" || line == "-1" || line == "bad" {
			if r.Healthy || r.Active != 0 {
				t.Fatal("invalid sample retained", r)
			}
			continue
		}
		if !r.Healthy || fmt.Sprint(r.Active) != line {
			t.Fatal("wrong latest sample", r)
		}
		r.refresh(s, s.received.Add(7*time.Second))
		if r.Healthy || r.Active != 0 {
			t.Fatal("stale capacity", r)
		}
	}
	wr.Close()
	<-done
	if latest.Load() != nil {
		t.Fatal("capacity survived pipe EOF")
	}
}

func TestConcurrentSessionAndDrain(t *testing.T) {
	c := pool(t)
	cert := &x509.Certificate{DNSNames: []string{"gs-01"}}
	r := report{Node: "gs-01", Cluster: "compute", Site: "site", Catalog: "v1", Slots: 2}
	start := make(chan struct{})
	grants := make(chan report, 32)
	var wg sync.WaitGroup
	now := time.Now()
	for i := range 32 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			<-start
			proposal := r
			proposal.Session = fmt.Sprint(i)
			if n, err := c.admit(cert, proposal, now); err == nil && n > 0 {
				grants <- proposal
			}
		}()
	}
	close(start)
	wg.Wait()
	if len(grants) != 1 {
		t.Fatalf("got %d competing owners", len(grants))
	}
	owner := <-grants
	drained := make(chan struct{})
	for range 8 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for {
				select {
				case <-drained:
					if n, err := c.admit(cert, owner, now); err != nil || n != 0 {
						t.Errorf("post-drain grant %d %v", n, err)
					}
					return
				default:
					if n, err := c.admit(cert, owner, now); err != nil || n < 0 || n > 2 {
						t.Errorf("invalid grant %d %v", n, err)
						return
					}
				}
			}
		}()
	}
	for _, limit := range []int{1, 2, 1, 0} {
		if err := c.change(owner.Node, limit); err != nil {
			close(drained)
			wg.Wait()
			t.Fatal(err)
		}
	}
	close(drained)
	wg.Wait()
	if err := checkDrained(c.snapshot(now), []string{owner.Node}); err != nil {
		t.Fatal(err)
	}
}

func FuzzAdmission(f *testing.F) {
	f.Add(`{"Node":"gs-01","Session":"a","Site":"site","Cluster":"compute","Slots":2,"Catalog":"v1"}`)
	f.Add(`{"Node":"gs-02","Session":"b","Site":"other","Cluster":"compute","Slots":1}`)
	f.Add(`{}{}`)
	f.Fuzz(func(t *testing.T, body string) {
		c := pool(t)
		r := httptest.NewRequest("POST", "/v1/heartbeat", strings.NewReader(body))
		r.TLS = &tls.ConnectionState{VerifiedChains: [][]*x509.Certificate{{{DNSNames: []string{"gs-01"}}}}}
		w := httptest.NewRecorder()
		c.routes().ServeHTTP(w, r)
		if w.Code != 200 {
			if len(c.nodes) != 0 || len(c.owners.Sessions) != 0 {
				t.Fatal("rejection changed ownership")
			}
			return
		}
		var input report
		var slots, seconds int
		if json.Unmarshal([]byte(body), &input) != nil || input.Node != "gs-01" || input.Site != "site" || input.Cluster != "compute" || input.Session == "" || input.Slots < 1 || input.Slots > 2 {
			t.Fatal("accepted invalid identity or capacity")
		}
		if _, err := fmt.Fscan(w.Body, &slots, &seconds); err != nil || seconds != c.cfg.Lease || slots < 0 || slots > input.Slots || input.Catalog != "v1" && slots != 0 {
			t.Fatal("invalid grant")
		}
	})
}

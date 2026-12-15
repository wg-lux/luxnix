// lx-cluster controls admission to one isolated, homogeneous Celery pool.
// Only the local service manager provides executable arguments.
package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"maps"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

type config struct {
	MetricsClient                                        string
	Cluster, Site, Catalog, Address, Node, CA, Cert, Key string
	Interval, Lease, Slots                               int
	Members                                              map[string]int
}
type report struct {
	Session                      string
	Cluster, Site, Catalog, Node string
	Slots, Running, Active       int
	Healthy, Stopping            bool
}
type observation struct {
	report
	Seen           time.Time
	DrainConfirmed bool
	granted        bool
}
type ownership struct {
	Site, Cluster string
	Lease         int
	Sessions      map[string]string
}
type coordinator struct {
	expirations  uint64
	cfg          config
	mu           sync.Mutex
	nodes        map[string]observation
	limits       map[string]int
	state        string
	owners       ownership
	recoverUntil time.Time
}

func (c *coordinator) allowed(id string) int {
	if n, ok := c.limits[id]; ok {
		return n
	}
	return c.cfg.Members[id]
}

func (c *coordinator) admit(cert *x509.Certificate, r report, now time.Time) (int, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	ceiling := c.cfg.Members[r.Node]
	if ceiling == 0 || len(cert.DNSNames) != 1 || cert.DNSNames[0] != r.Node || r.Site != c.cfg.Site || r.Cluster != c.cfg.Cluster {
		return 0, errors.New("identity outside enrollment")
	}
	if r.Slots < 1 || r.Slots > ceiling || r.Running < 0 || r.Running > r.Slots || r.Active < 0 || r.Active > r.Running {
		return 0, errors.New("invalid capacity")
	}
	old := c.observe(r.Node, now)
	// Do not reconstruct process health from disk. A returning owner can
	// reconnect immediately. A different owner must outwait the old lease.
	prior := c.owners.Sessions[r.Node]
	live := now.Sub(old.Seen) < time.Duration(c.cfg.Lease)*time.Second
	if old.Seen.IsZero() {
		live = now.Before(c.recoverUntil)
	}
	if r.Session == "" || (prior != "" && prior != r.Session && live) {
		return 0, errors.New("another agent holds this identity")
	}
	if prior != r.Session || c.owners.Lease < c.cfg.Lease {
		next := ownership{c.cfg.Site, c.cfg.Cluster, max(c.cfg.Lease, c.owners.Lease), maps.Clone(c.owners.Sessions)}
		if next.Sessions == nil {
			next.Sessions = make(map[string]string)
		}
		next.Sessions[r.Node] = r.Session
		if err := persist(c.state+".owners", next); err != nil {
			return 0, errors.New("cannot persist session ownership")
		}
		c.owners = next
	}
	slots := 0
	if r.Catalog == c.cfg.Catalog {
		slots = min(r.Slots, c.allowed(r.Node))
	}
	c.nodes[r.Node] = observation{report: r, Seen: now, DrainConfirmed: c.allowed(r.Node) == 0 && r.Running == 0 && !r.Stopping, granted: slots > 0}
	return slots, nil
}

func (c *coordinator) routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/heartbeat", c.heartbeat)
	if c.cfg.MetricsClient != "" {
		mux.HandleFunc("/metrics", c.metrics)
	}
	return mux
}

func (c *coordinator) heartbeat(w http.ResponseWriter, req *http.Request) {
	if req.Method != "POST" {
		http.Error(w, "POST required", http.StatusMethodNotAllowed)
		return
	}
	if req.TLS == nil || len(req.TLS.VerifiedChains) == 0 {
		http.Error(w, "certificate required", http.StatusForbidden)
		return
	}
	var r report
	dec := json.NewDecoder(http.MaxBytesReader(w, req.Body, 4096))
	dec.DisallowUnknownFields()
	if dec.Decode(&r) != nil || dec.Decode(new(any)) != io.EOF {
		http.Error(w, "invalid report", http.StatusBadRequest)
		return
	}
	slots, err := c.admit(req.TLS.VerifiedChains[0][0], r, time.Now())
	if err != nil {
		http.Error(w, err.Error(), http.StatusForbidden)
		return
	}
	fmt.Fprintf(w, "%d %d", slots, c.cfg.Lease)
}

type status struct {
	State, Catalog               string
	SampleHealthy                bool
	LastSeen                     time.Time
	Active, Running, Limit, Free int
}

func (c *coordinator) snapshot(now time.Time) map[string]status {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.snapshotLocked(now)
}

func (c *coordinator) snapshotLocked(now time.Time) map[string]status {
	out := map[string]status{}
	for id := range c.cfg.Members {
		n := c.observe(id, now)
		s := status{SampleHealthy: n.Healthy && n.Running > 0, LastSeen: n.Seen.UTC(), Catalog: n.Catalog, Limit: c.allowed(id), Running: n.Running, Active: n.Active}
		switch {
		case n.Seen.IsZero() || now.Sub(n.Seen) >= time.Duration(c.cfg.Lease)*time.Second:
			s.State = "offline"
			s.SampleHealthy = false
		case n.Catalog != c.cfg.Catalog:
			s.State = "incompatible"
		case s.Limit == 0:
			s.State = "draining"
			if n.DrainConfirmed {
				s.State = "drained"
			}
		case n.Stopping || n.Running > 0 && n.Running != min(n.Slots, s.Limit):
			s.State = "draining"
		case !n.Healthy || n.Running == 0:
			s.State = "starting"
		case n.Active == n.Running:
			s.State = "busy"
		default:
			s.State = "ready"
			s.Free = n.Running - n.Active
		}
		out[id] = s
	}
	return out
}

// Only the private Unix listener reaches this operation. Persist before replying.
func (c *coordinator) change(id string, limit int) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	max := c.cfg.Members[id]
	if max == 0 || limit < -1 || limit > max {
		return errors.New("unknown member or limit outside enrollment")
	}
	next := map[string]int{}
	for k, v := range c.limits {
		next[k] = v
	}
	if limit < 0 {
		delete(next, id)
	} else {
		next[id] = limit
	}
	if err := persist(c.state, next); err != nil {
		return err
	}
	c.limits = next
	n := c.nodes[id]
	n.DrainConfirmed = false
	c.nodes[id] = n
	return nil
}

func persist(path string, value any) error {
	tmp, err := os.CreateTemp(filepath.Dir(path), ".pool-")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	err = errors.Join(json.NewEncoder(tmp).Encode(value), tmp.Sync(), tmp.Close())
	if err != nil {
		return err
	}
	if err = os.Rename(tmp.Name(), path); err != nil {
		return err
	}
	dir, err := os.Open(filepath.Dir(path))
	if err != nil {
		return err
	}
	defer dir.Close()
	return dir.Sync()
}

func (c *coordinator) admin(w http.ResponseWriter, r *http.Request) {
	if r.Method == "POST" {
		limit, err := strconv.Atoi(r.URL.Query().Get("limit"))
		if err == nil {
			err = c.change(r.URL.Query().Get("node"), limit)
		}
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
	} else if r.Method != "GET" {
		http.Error(w, "unsupported", http.StatusMethodNotAllowed)
		return
	}
	json.NewEncoder(w).Encode(c.snapshot(time.Now()))
}

func (c *coordinator) restore(now time.Time) error {
	if len(c.cfg.Members) == 0 {
		return errors.New("empty enrollment")
	}
	for id, n := range c.cfg.Members {
		if id == "" || n < 1 || n > 32 {
			return errors.New("invalid enrolled capacity")
		}
	}
	if raw, err := os.ReadFile(c.state + ".owners"); err == nil {
		var saved ownership
		if json.Unmarshal(raw, &saved) != nil || saved.Sessions == nil || saved.Site != c.cfg.Site || saved.Cluster != c.cfg.Cluster || saved.Lease < 3 || saved.Lease > 3600 {
			return errors.New("invalid saved pool ownership")
		}
		for id, session := range saved.Sessions {
			if id == "" || session == "" {
				return errors.New("invalid saved session")
			}
		}
		c.owners = saved
		c.recoverUntil = now.Add(time.Duration(saved.Lease) * time.Second)
	} else if !errors.Is(err, os.ErrNotExist) {
		return err
	}
	raw, err := os.ReadFile(c.state)
	if err == nil {
		if err = json.Unmarshal(raw, &c.limits); err != nil || c.limits == nil {
			return errors.New("invalid saved limits")
		}
		for id, n := range c.limits {
			if n < 0 {
				return errors.New("invalid saved limit")
			}
			if max, ok := c.cfg.Members[id]; ok {
				c.limits[id] = min(max, n)
			}
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return err
	}
	return nil
}

func server(cfg config, t *tls.Config, socket, state string) error {
	c := coordinator{cfg: cfg, nodes: map[string]observation{}, state: state}
	dir, err := os.Open(filepath.Dir(state))
	if err != nil {
		return err
	}
	defer dir.Close()
	if err = syscall.Flock(int(dir.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		return err
	}
	if err = c.restore(time.Now()); err != nil {
		return err
	}
	if info, err := os.Lstat(socket); err == nil {
		if info.Mode()&os.ModeSocket == 0 {
			return errors.New("control path is not a socket")
		}
		if err = os.Remove(socket); err != nil {
			return err
		}
	}
	local, err := net.Listen("unix", socket)
	if err != nil {
		return err
	}
	defer local.Close()
	if err = os.Chmod(socket, 0600); err != nil {
		return err
	}
	admin := http.Server{Handler: http.HandlerFunc(c.admin), ReadTimeout: 5 * time.Second, WriteTimeout: 5 * time.Second}
	go func() {
		if err := admin.Serve(local); err != nil && !errors.Is(err, net.ErrClosed) {
			log.Fatal(err)
		}
	}()
	t.ClientAuth = tls.RequireAndVerifyClientCert
	srv := http.Server{Addr: cfg.Address, TLSConfig: t, Handler: c.routes(), ReadTimeout: 5 * time.Second, WriteTimeout: 5 * time.Second, IdleTimeout: 15 * time.Second, MaxHeaderBytes: 8192}
	return srv.ListenAndServeTLS("", "")
}

func credentials(cfg config) (*tls.Config, error) {
	ca, err := os.ReadFile(cfg.CA)
	if err != nil {
		return nil, err
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(ca) {
		return nil, errors.New("invalid trust bundle")
	}
	pair, err := tls.LoadX509KeyPair(cfg.Cert, cfg.Key)
	if err != nil {
		return nil, err
	}
	return &tls.Config{MinVersion: tls.VersionTLS13, RootCAs: roots, ClientCAs: roots, Certificates: []tls.Certificate{pair}}, nil
}

func beat(ctx context.Context, client *http.Client, addr string, r report) (int, time.Duration, error) {
	data, err := json.Marshal(r)
	if err != nil {
		return 0, 0, err
	}
	req, err := http.NewRequestWithContext(ctx, "POST", "https://"+addr+"/v1/heartbeat", bytes.NewReader(data))
	if err != nil {
		return 0, 0, err
	}
	resp, err := client.Do(req)
	if err != nil {
		return 0, 0, err
	}
	defer resp.Body.Close()
	if resp.StatusCode == 403 {
		log.Print("admission refused: check enrollment, identity and duplicate agents")
		return 0, 0, nil
	}
	var slots, secs int
	if resp.StatusCode != 200 {
		return 0, 0, fmt.Errorf("coordinator response %d", resp.StatusCode)
	}
	if _, err = fmt.Fscan(io.LimitReader(resp.Body, 64), &slots, &secs); err != nil || slots < 0 || slots > r.Slots || secs < 1 || secs > 3600 {
		return 0, 0, errors.New("invalid lease")
	}
	return slots, time.Duration(secs) * time.Second, nil
}

// Only the latest sample belongs in a report. A slow TLS exchange must
// never queue old observations or reset their age when it finishes.
type sample struct {
	active   int
	received time.Time
}

func readCapacity(rd io.Reader, slots int, latest *atomic.Pointer[sample]) {
	scanner := bufio.NewScanner(rd)
	for scanner.Scan() {
		count, err := strconv.Atoi(scanner.Text())
		if err != nil || count < 0 || count > slots {
			latest.Store(nil)
			continue
		}
		latest.Store(&sample{count, time.Now()})
	}
	latest.Store(nil)
}

func (r *report) refresh(s *sample, now time.Time) {
	r.Healthy = s != nil && now.Sub(s.received) < 7*time.Second
	r.Active = 0
	if r.Healthy {
		r.Active = s.active
	}
}

// A missing coordinator never starts a consumer. A lost lease stops new
// deliveries by asking Celery for warm shutdown, preserving in-flight work.
func agent(ctx context.Context, cfg config, t *tls.Config, args []string) error {
	if len(args) == 0 || cfg.Interval < 1 || cfg.Lease < 3*cfg.Interval || cfg.Slots < 1 || cfg.Slots > 32 {
		return errors.New("invalid worker configuration")
	}
	interval := time.Duration(cfg.Interval) * time.Second
	client := http.Client{Timeout: interval, Transport: &http.Transport{TLSClientConfig: t, DisableKeepAlives: true}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	r := report{Session: rand.Text(), Node: cfg.Node, Site: cfg.Site, Cluster: cfg.Cluster, Catalog: cfg.Catalog, Slots: cfg.Slots}
	var cmd *exec.Cmd
	var exit chan error
	var expires time.Time
	latest := new(atomic.Pointer[sample])
	var pipe *os.File
	timer := time.NewTimer(0)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			if cmd != nil {
				cmd.Process.Signal(syscall.SIGTERM)
				<-exit
				pipe.Close()
			}
			return nil
		case err := <-exit:
			pipe.Close()
			if !r.Stopping {
				return fmt.Errorf("consumer exited unexpectedly: %v", err)
			}
			cmd = nil
			latest = new(atomic.Pointer[sample])
			exit = nil
			r.Stopping = false
			r.Running = 0
			r.Active = 0
			timer.Reset(0)
		case start := <-timer.C:
			r.refresh(latest.Load(), time.Now())
			deadline := start.Add(interval)
			if cmd != nil && !r.Stopping && expires.Before(deadline) {
				deadline = expires
			}
			request, cancel := context.WithDeadline(ctx, deadline)
			n, ttl, err := beat(request, &client, cfg.Address, r)
			cancel()
			if err == nil && n > 0 && ttl < 3*interval {
				log.Print("coordinator lease is too short for the configured interval")
				n = 0
			}
			if err != nil {
				log.Printf("heartbeat failed: %v", err)
				n = r.Running
			} else {
				expires = start.Add(min(ttl, time.Duration(cfg.Lease)*time.Second))
			}
			if !time.Now().Before(expires) || ctx.Err() != nil {
				n = 0
			}
			if cmd != nil && !r.Stopping && n != r.Running {
				log.Print("draining consumer")
				r.Stopping = true
				cmd.Process.Signal(syscall.SIGTERM)
			} else if cmd == nil && n > 0 {
				rd, wr, err := os.Pipe()
				if err != nil {
					return err
				}
				cmd = exec.Command(args[0], append(args[1:], "--slots", strconv.Itoa(n))...)
				cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
				cmd.ExtraFiles = []*os.File{wr}
				cmd.Env = append(os.Environ(), "LX_CLUSTER_STATUS_FD=3")
				cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGTERM}
				err = cmd.Start()
				wr.Close()
				if err != nil {
					rd.Close()
					return err
				}
				pipe = rd
				go readCapacity(rd, n, latest)
				exit = make(chan error, 1)
				go func(process *exec.Cmd, exited chan error) { exited <- process.Wait() }(cmd, exit)
				r.Running = n
				log.Printf("consumer started with %d slots", n)
			}
			next := interval
			if cmd != nil && !r.Stopping {
				next = min(next, time.Until(expires))
			}
			timer.Reset(next)
		}
	}
}

func checkDrained(nodes map[string]status, selected []string) error {
	if len(nodes) == 0 {
		return errors.New("no enrolled agents")
	}
	if len(selected) == 0 {
		for id := range nodes {
			selected = append(selected, id)
		}
	}
	for _, id := range selected {
		s := nodes[id]
		if s.State != "drained" || s.Limit != 0 || s.Running != 0 || s.Active != 0 {
			return fmt.Errorf("drain unconfirmed for %q", id)
		}
	}
	return nil
}

func control(socket string, args []string) error {
	method, endpoint := "GET", "http://localhost/"
	switch {
	case len(args) == 1 && args[0] == "status", (len(args) == 1 || len(args) == 2) && args[0] == "check-drained":
	case len(args) == 2 && (args[0] == "drain" || args[0] == "resume"), len(args) == 3 && args[0] == "limit":
		limit := "0"
		if args[0] == "resume" {
			limit = "-1"
		} else if args[0] == "limit" {
			limit = args[2]
		}
		method = "POST"
		endpoint += "?node=" + url.QueryEscape(args[1]) + "&limit=" + url.QueryEscape(limit)
	default:
		return errors.New("usage: lx-cluster status | check-drained [NODE] | drain NODE | resume NODE | limit NODE SLOTS")
	}
	client := http.Client{Timeout: 5 * time.Second, Transport: &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, "unix", socket)
	}}}
	req, err := http.NewRequest(method, endpoint, nil)
	if err != nil {
		return err
	}
	res, err := client.Do(req)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	if args[0] == "check-drained" && res.StatusCode == 200 {
		var nodes map[string]status
		if err = json.NewDecoder(res.Body).Decode(&nodes); err != nil {
			return err
		}
		return checkDrained(nodes, args[1:])
	}
	if _, err = io.Copy(os.Stdout, res.Body); err != nil {
		return err
	}
	if res.StatusCode != 200 {
		return errors.New("request refused")
	}
	return nil
}

func run(args []string) error {
	socket := "/run/lx-cluster/control.sock"
	if dir := os.Getenv("RUNTIME_DIRECTORY"); dir != "" {
		socket = filepath.Join(dir, "control.sock")
	}
	if len(args) < 2 || args[0] != "server" && args[0] != "agent" {
		return control(socket, args)
	}
	raw, err := os.ReadFile(args[1])
	if err != nil {
		return err
	}
	var cfg config
	if err = json.Unmarshal(raw, &cfg); err != nil {
		return err
	}
	if cfg.Cluster == "" || cfg.Site == "" || cfg.Catalog == "" || cfg.Lease < 3 || cfg.Lease > 3600 || strings.ContainsAny(cfg.Address, "/@?#") {
		return errors.New("invalid pool configuration")
	}
	if _, _, err = net.SplitHostPort(cfg.Address); err != nil {
		return err
	}
	if args[0] == "server" {
		if dir := os.Getenv("CREDENTIALS_DIRECTORY"); dir != "" {
			cfg.CA, cfg.Cert, cfg.Key = dir+"/ca", dir+"/cert", dir+"/key"
		}
	}
	t, err := credentials(cfg)
	if err != nil {
		return err
	}
	if args[0] == "server" {
		dir := os.Getenv("STATE_DIRECTORY")
		if dir == "" {
			return errors.New("missing private state directory")
		}
		return server(cfg, t, socket, filepath.Join(dir, "limits.json"))
	}
	ctx, cancel := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer cancel()
	return agent(ctx, cfg, t, args[2:])
}
func main() {
	if err := run(os.Args[1:]); err != nil {
		log.Fatal(err)
	}
}

// Observe expiry under mu before replacing a report, even between scrapes.
func (c *coordinator) observe(id string, now time.Time) observation {
	n := c.nodes[id]
	if n.granted && now.Sub(n.Seen) >= time.Duration(c.cfg.Lease)*time.Second {
		c.expirations++
		n.granted = false
		c.nodes[id] = n
	}
	return n
}

func (c *coordinator) metrics(w http.ResponseWriter, r *http.Request) {
	if r.Method != "GET" {
		http.Error(w, "GET required", http.StatusMethodNotAllowed)
		return
	}
	if r.TLS == nil || len(r.TLS.VerifiedChains) == 0 {
		http.Error(w, "certificate required", http.StatusForbidden)
		return
	}
	names := r.TLS.VerifiedChains[0][0].DNSNames
	if len(names) != 1 || names[0] != c.cfg.MetricsClient || c.cfg.Members[names[0]] != 0 {
		http.Error(w, "forbidden", http.StatusForbidden)
		return
	}
	c.mu.Lock()
	now := time.Now()
	nodes, total := c.snapshotLocked(now), c.expirations
	c.mu.Unlock()
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	counts := map[string]int{}
	for _, n := range nodes {
		counts[n.State]++
	}
	fmt.Fprintf(w, "# TYPE lx_cluster_nodes_registered gauge\nlx_cluster_nodes_registered %d\n", len(nodes)-counts["offline"])
	fmt.Fprintf(w, "# TYPE lx_cluster_nodes_ready gauge\nlx_cluster_nodes_ready %d\n", counts["ready"])
	fmt.Fprintf(w, "# TYPE lx_cluster_nodes_draining gauge\nlx_cluster_nodes_draining %d\n", counts["draining"])
	fmt.Fprintf(w, "# TYPE lx_cluster_lease_expirations_total counter\nlx_cluster_lease_expirations_total %d\n", total)
	for _, metric := range []string{"worker_capacity", "worker_active_jobs", "heartbeat_age_seconds"} {
		fmt.Fprintf(w, "# TYPE lx_cluster_%s gauge\n", metric)
		for id, n := range nodes {
			var value float64
			switch metric {
			case "worker_capacity":
				value = float64(n.Limit)
			case "worker_active_jobs":
				if n.State == "offline" || !n.SampleHealthy {
					continue
				}
				value = float64(n.Active)
			case "heartbeat_age_seconds":
				if n.LastSeen.IsZero() {
					continue
				}
				value = max(0, now.Sub(n.LastSeen).Seconds())
			}
			fmt.Fprintf(w, "lx_cluster_%s{node=%q} %g\n", metric, id, value)
		}
	}
}

# Go 1.26.12 carries the stdlib fixes govulncheck requires; NixOS 26.11's
# default Go (1.27.4) predates the matching 1.27.5 release. Move to the default
# `go` once nixos-26.11 ships Go 1.27.5 or newer.
{ runCommand, go_1_26 }:
runCommand "lx-cluster" { nativeBuildInputs = [ go_1_26 ]; } ''
  export HOME=$TMPDIR GO111MODULE=off GOPROXY=off CGO_ENABLED=0
  cp ${./main.go} main.go
  cp ${./main_test.go} main_test.go
  go test main.go main_test.go
  go build -trimpath -ldflags="-s -w" -o "$out/bin/lx-cluster" main.go
''

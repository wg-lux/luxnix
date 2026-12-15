{ runCommand, go }:
runCommand "lx-cluster" { nativeBuildInputs = [ go ]; } ''
  export HOME=$TMPDIR GO111MODULE=off GOPROXY=off CGO_ENABLED=0
  cp ${./main.go} main.go
  cp ${./main_test.go} main_test.go
  go test main.go main_test.go
  go build -trimpath -ldflags="-s -w" -o "$out/bin/lx-cluster" main.go
''

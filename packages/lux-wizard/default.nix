{ runCommand, go }:
runCommand "lux-wizard" { nativeBuildInputs = [ go ]; } ''
  export HOME=$TMPDIR GO111MODULE=off GOPROXY=off CGO_ENABLED=0 GOMAXPROCS=2
  cp ${./main.go} main.go
  cp ${./main_test.go} main_test.go
  cp ${./network.go} network.go
  cp ${./network_test.go} network_test.go
  go test .
  go build -trimpath -ldflags="-s -w" -o "$out/bin/lux-wizard" .
''

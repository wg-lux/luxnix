{
  runCommand,
  go,
  systemd,
}:
runCommand "lux-assets" { nativeBuildInputs = [ go ]; } ''
  export HOME=$TMPDIR GO111MODULE=off GOPROXY=off CGO_ENABLED=0
  cp ${./main.go} main.go
  cp ${./main_test.go} main_test.go
  cp ${./release.go} release.go
  cp ${./release_test.go} release_test.go
  go test .
  go build -trimpath -ldflags="-s -w -X main.systemctl=${systemd}/bin/systemctl" -o "$out/bin/lux-assets" main.go release.go
''

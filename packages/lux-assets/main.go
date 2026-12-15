// lux-assets publishes pinned local package trees without following external links.
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

var systemctl string
var pin = regexp.MustCompile("^[0-9a-f]{64}$")

func sum(reader io.Reader) (string, error) {
	h := sha256.New()
	if _, err := io.Copy(h, reader); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

// Hash a framed stream of relative paths and file digests in lexical walk order.
// With a destination, hash exactly the bytes written into the private snapshot.
func tree(path, dest string) (string, error) {
	root, err := os.OpenRoot(path)
	if err != nil {
		return "", err
	}
	defer root.Close()
	h := sha256.New()
	files := 0
	err = fs.WalkDir(root.FS(), ".", func(name string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if name == "." {
			return nil
		}
		target := filepath.Join(dest, name)
		if d.IsDir() {
			fmt.Fprintf(h, "d%d:%s", len(name), name)
			if dest != "" {
				return os.Mkdir(target, 0750)
			}
			return nil
		}
		if !d.Type().IsRegular() {
			return fmt.Errorf("unsupported entry %q", name)
		}
		f, err := root.Open(name)
		if err != nil {
			return err
		}
		defer f.Close()
		var input io.Reader = f
		var out *os.File
		if dest != "" {
			out, err = os.OpenFile(target, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0640)
			if err != nil {
				return err
			}
			input = io.TeeReader(f, out)
		}
		digest, err := sum(input)
		if out != nil {
			err = errors.Join(err, out.Sync(), out.Close())
		}
		if err != nil {
			return err
		}
		files++
		_, err = fmt.Fprintf(h, "f%d:%s%s", len(name), name, digest)
		return err
	})
	if err != nil {
		return "", err
	}
	if files == 0 {
		return "", errors.New("empty package")
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

func digest(path string) (string, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return "", err
	}
	if info.IsDir() {
		return tree(path, "")
	}
	if !info.Mode().IsRegular() || info.Size() == 0 {
		return "", errors.New("expected a nonempty regular file or package directory")
	}
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	return sum(f)
}

func publish(parent, source, expected string) error {
	if !pin.MatchString(expected) || !filepath.IsLocal(source) || filepath.Base(source) != source || source == "." {
		return errors.New("invalid package pin")
	}
	return snapshot(parent, filepath.Join(parent, source), expected)
}

func snapshot(parent, path, expected string) error {
	if !pin.MatchString(expected) {
		return errors.New("invalid snapshot pin")
	}
	target := filepath.Join(parent, "lux-"+expected)
	if info, err := os.Lstat(target); err == nil {
		if !info.IsDir() {
			return errors.New("invalid published directory")
		}
		got, err := tree(target, "")
		if err != nil {
			return err
		}
		if got != expected {
			return errors.New("published package changed")
		}
		return nil
	} else if !errors.Is(err, os.ErrNotExist) {
		return err
	}
	info, err := os.Lstat(path)
	if err != nil {
		return err
	}
	if !info.IsDir() {
		return errors.New("expected package directory")
	}
	stage, err := os.MkdirTemp(parent, ".lux-stage-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(stage)
	got, err := tree(path, stage)
	if err != nil {
		return err
	}
	if got != expected {
		return errors.New("package SHA-256 mismatch")
	}
	if err = os.Chmod(stage, 0750); err != nil {
		return err
	}
	return os.Rename(stage, target)
}

// The vocabulary is a singleton overlay, separate from versioned KB trees.
func vocabularyPin(path string) (string, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return "", err
	}
	if !info.Mode().IsRegular() || info.Size() > 1<<20 || !regexp.MustCompile(`^[a-zA-Z0-9_][a-zA-Z0-9_.+-]*\.ya?ml$`).MatchString(info.Name()) {
		return "", errors.New("expected a regular study vocabulary YAML file up to 1 MiB")
	}
	hash, err := digest(path)
	if err != nil {
		return "", err
	}
	data, err := json.Marshal(map[string]string{"source": info.Name(), "sha256": hash})
	if err != nil {
		return "", err
	}
	return "luxnix.lxAnnotateLocal.runtime.assets.studyVocabulary: " + string(data), nil
}

func weightFile(info fs.FileInfo) bool {
	if !info.Mode().IsRegular() || info.Size() == 0 {
		return false
	}
	switch filepath.Ext(info.Name()) {
	case ".safetensors", ".pt", ".pth":
		return true
	}
	return false
}

// Only list one directory. Never read or deserialize a checkpoint while browsing.
type weightListing struct {
	Directory      string
	Folders, Files []string
}

func browseWeights(dir string) (weightListing, error) {
	var err error
	if dir == "" {
		dir, err = os.UserHomeDir()
		if err != nil {
			return weightListing{}, err
		}
	}
	if !filepath.IsAbs(dir) || filepath.Clean(dir) != dir {
		return weightListing{}, errors.New("choose an absolute directory")
	}
	real, err := filepath.EvalSymlinks(dir)
	if err != nil || real != dir {
		return weightListing{}, errors.New("choose an accessible, symlink-free directory")
	}
	entries, err := os.ReadDir(dir)
	if err != nil {
		return weightListing{}, err
	}
	result := weightListing{dir, []string{}, []string{}}
	for _, entry := range entries {
		name := entry.Name()
		if !utf8.ValidString(name) || strings.IndexFunc(name, func(r rune) bool { return !unicode.IsPrint(r) }) >= 0 {
			continue
		}
		if entry.IsDir() {
			result.Folders = append(result.Folders, name)
		} else if info, err := entry.Info(); err == nil && weightFile(info) {
			result.Files = append(result.Files, name)
		}
	}
	return result, nil
}

// JSON flow mappings can be pasted directly into an inventory YAML list.
func inventory(args []string) (string, error) {
	if len(args) != 3 && len(args) != 6 {
		return "", errors.New("pin PATH NAME VERSION [MODEL_TYPE LABELSET LABELSET_VERSION]")
	}
	path, name, version := args[0], args[1], args[2]
	info, err := os.Lstat(path)
	if err != nil {
		return "", err
	}
	entry := map[string]any{"name": name, "version": version, "source": info.Name()}
	kind := "dtypes"
	if !info.IsDir() {
		if len(args) != 6 || !weightFile(info) {
			return "", errors.New("choose nonempty .safetensors, .pt or .pth weights and provide all model fields")
		}
		if !regexp.MustCompile("^[a-zA-Z0-9_][a-zA-Z0-9_.+-]*$").MatchString(info.Name()) ||
			!regexp.MustCompile("^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$").MatchString(name) ||
			!regexp.MustCompile("^[a-zA-Z0-9][a-zA-Z0-9_.+-]*$").MatchString(version) {
			return "", errors.New("invalid model filename, name or version for inventory")
		}
		for _, field := range args[1:5] {
			if field == "" || strings.TrimSpace(field) != field || utf8.RuneCountInString(field) > 255 ||
				strings.IndexFunc(field, func(r rune) bool { return !unicode.IsPrint(r) }) >= 0 {
				return "", errors.New("supply the exact model name, version, catalogue model type and ordered label set")
			}
		}
		labelVersion, err := strconv.ParseUint(args[5], 10, 31)
		if err != nil {
			return "", err
		}
		kind = "models"
		entry["model_type"], entry["labelset"], entry["labelset_version"] = args[3], args[4], labelVersion
	} else if len(args) != 3 {
		return "", errors.New("unexpected model fields for package directory")
	}
	entry["sha256"], err = digest(path)
	if err != nil {
		return "", err
	}
	data, err := json.Marshal(entry)
	if err != nil {
		return "", err
	}
	return fmt.Sprintf("luxnix.lxAnnotateLocal.runtime.assets.%s:\n  - %s", kind, data), nil
}

func run(args []string) error {

	switch {
	case (len(args) == 1 || len(args) == 2) && args[0] == "browse-weights":
		var dir string
		if len(args) == 2 {
			dir = args[1]
		}
		listing, err := browseWeights(dir)
		if err != nil {
			return err
		}
		return json.NewEncoder(os.Stdout).Encode(listing)
	case len(args) > 0 && args[0] == "release":
		return release(args[1:])
	case len(args) == 2 && args[0] == "pin-vocabulary":
		text, err := vocabularyPin(args[1])
		if err == nil {
			fmt.Println(text)
		}
		return err
	case len(args) > 0 && args[0] == "pin":
		text, err := inventory(args[1:])
		if err == nil {
			fmt.Println(text)
		}
		return err
	case len(args) == 2 && args[0] == "digest":
		value, err := digest(args[1])
		if err == nil {
			fmt.Println(value)
		}
		return err
	case len(args) == 4 && args[0] == "snapshot-from":
		return snapshot(args[1], args[2], args[3])
	case len(args) == 4 && args[0] == "snapshot":
		return publish(args[1], args[2], args[3])
	case len(args) == 1 && (args[0] == "apply" || args[0] == "status"):
		action := "status"
		if args[0] == "apply" {
			action = "restart"
		}
		cmd := exec.Command(systemctl, action, "lx-annotate-assets.service")
		cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
		return cmd.Run()
	default:
		return errors.New("usage: lux-assets release plan | release apply SHA256 [--ask-sudo-password] | browse-weights [DIR] | digest PATH | pin-vocabulary FILE.yml | pin PATH NAME VERSION [MODEL_TYPE LABELSET LABELSET_VERSION] | apply | status")
	}
}
func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "lux-assets:", err)
		os.Exit(1)
	}
}

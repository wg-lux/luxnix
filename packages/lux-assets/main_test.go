package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestVerifiedSnapshot(t *testing.T) {
	parent := t.TempDir()
	input := filepath.Join(parent, "input")
	if err := os.MkdirAll(filepath.Join(input, "data"), 0700); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(input, "data", "config.yaml")
	write := func(path, value string) {
		t.Helper()
		if err := os.WriteFile(path, []byte(value), 0600); err != nil {
			t.Fatal(err)
		}
	}
	write(file, "abc")
	if got, err := digest(file); err != nil || got != "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" {
		t.Fatal(got, err)
	}
	expected, err := digest(input)
	if err != nil {
		t.Fatal(err)
	}
	if publish(parent, "input", strings.Repeat("0", 64)) == nil {
		t.Fatal("accepted incorrect pin")
	}
	entries, err := os.ReadDir(parent)
	if err != nil || len(entries) != 1 {
		t.Fatal("failed publication left debris", err)
	}
	if err := publish(parent, "input", expected); err != nil {
		t.Fatal(err)
	}
	write(file, "changed")
	if err := publish(parent, "input", expected); err != nil {
		t.Fatal(err)
	}
	write(filepath.Join(parent, "lux-"+expected, "data", "config.yaml"), "tampered")
	if publish(parent, "input", expected) == nil {
		t.Fatal("ignored snapshot corruption")
	}
}
func TestRejectUnsafeInputs(t *testing.T) {
	parent := t.TempDir()
	if _, err := digest(parent); err == nil {
		t.Fatal("accepted empty tree")
	}
	if err := os.Symlink("/etc/passwd", filepath.Join(parent, "link")); err != nil {
		t.Fatal(err)
	}
	if _, err := digest(parent); err == nil {
		t.Fatal("followed symlink")
	}
	for _, source := range []string{"..", "../escape", "a/b", "/absolute", ".", "link"} {
		if publish(parent, source, strings.Repeat("1", 64)) == nil {
			t.Fatal(source)
		}
	}
}

func TestVocabularyPin(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "study.yml")
	if err := os.WriteFile(path, []byte("abc"), 0600); err != nil {
		t.Fatal(err)
	}
	got, err := vocabularyPin(path)
	if err != nil || got != `luxnix.lxAnnotateLocal.runtime.assets.studyVocabulary: {"sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad","source":"study.yml"}` {
		t.Fatal(got, err)
	}
	link := filepath.Join(dir, "link.yaml")
	if err := os.Symlink(path, link); err != nil {
		t.Fatal(err)
	}
	for _, invalid := range []string{dir, link} {
		if _, err := vocabularyPin(invalid); err == nil {
			t.Fatal("accepted", invalid)
		}
	}
	for _, size := range []int64{0, 1<<20 + 1} {
		if err := os.Truncate(path, size); err != nil {
			t.Fatal(err)
		}
		if _, err := vocabularyPin(path); err == nil {
			t.Fatal("accepted size", size)
		}
	}
}

func TestInventory(t *testing.T) {
	dir := t.TempDir()
	file := filepath.Join(dir, "net.pt")
	if err := os.WriteFile(file, []byte("abc"), 0600); err != nil {
		t.Fatal(err)
	}
	model, err := inventory([]string{file, "net", "2", "classifier", "classes", "1"})
	if err != nil || !strings.Contains(model, "assets.models:") || !strings.Contains(model, `"version":"2"`) || !strings.Contains(model, `"labelset_version":1`) {
		t.Fatal(model, err)
	}
	pkg, err := inventory([]string{dir, "terms", "1.0.0"})
	if err != nil || !strings.Contains(pkg, "assets.dtypes:") {
		t.Fatal(pkg, err)
	}
	if _, err := inventory([]string{file, "net", "2"}); err == nil {
		t.Fatal("missing model metadata")
	}
}

func TestWeightPicker(t *testing.T) {
	root := t.TempDir()
	t.Setenv("HOME", root)
	folder := filepath.Join(root, "staging area")
	if err := os.Mkdir(folder, 0700); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"a.pt", "b.pth", "net.safetensors", "note.txt", "bad\nname.pt"} {
		if err := os.WriteFile(filepath.Join(root, name), []byte("synthetic"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.WriteFile(filepath.Join(root, "empty.pt"), nil, 0600); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"a.pt", "staging area"} {
		if err := os.Symlink(filepath.Join(root, name), filepath.Join(root, "link-"+name)); err != nil {
			t.Fatal(err)
		}
	}
	result, err := browseWeights("")
	if err != nil || result.Directory != root || strings.Join(result.Folders, ",") != "staging area" ||
		strings.Join(result.Files, ",") != "a.pt,b.pth,net.safetensors" {
		t.Fatal(result, err)
	}
	for _, bad := range []string{".", root + "/../", filepath.Join(root, "link-staging area")} {
		if _, err := browseWeights(bad); err == nil {
			t.Fatal(bad)
		}
	}
	pin := []string{filepath.Join(root, "net.safetensors"), "demo", "1", "classifier", "labels", "2"}
	if _, err := inventory(pin); err != nil {
		t.Fatal(err)
	}
	for i, bad := range []string{filepath.Join(root, "link-a.pt"), "-demo", "1 beta", " ", "labels\nother", "-1"} {
		change := append([]string(nil), pin...)
		change[i] = bad
		if _, err := inventory(change); err == nil {
			t.Fatal(change)
		}
	}
}

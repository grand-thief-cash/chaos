package logging

import (
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/logging/rotation"
)

func TestFileCleanup(t *testing.T) {
	for _, rotate := range []bool{false, true} {
		dir := t.TempDir()
		l := New(&Config{Enabled: true, Output: "file", FileConfig: &FileConfig{Dir: dir, Filename: "test"}, RotateConfig: &rotation.Config{Enabled: rotate, RotateInterval: time.Hour}})
		if err := l.Start(t.Context()); err != nil {
			t.Fatal(err)
		}
		if err := l.Stop(t.Context()); err != nil {
			t.Fatal(err)
		}
		if l.sink != nil || L() == l {
			t.Fatal("logger retained after stop")
		}
		files, err := os.ReadDir(dir)
		if err != nil || len(files) != 1 {
			t.Fatalf("%v %v", files, err)
		}
		if err := os.Rename(filepath.Join(dir, files[0].Name()), filepath.Join(dir, "closed")); err != nil {
			t.Fatal(err)
		}
	}
}

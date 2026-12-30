package telemetry

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
)

func TestFileExporter(t *testing.T) {
	path := filepath.Join(t.TempDir(), "logs", "telemetry.json")
	c := New(&Config{Enabled: true, Exporter: ExporterFile, ServiceName: "fixture", StdoutFile: path, SampleRatio: 1})
	if err := c.Start(t.Context()); err != nil {
		t.Fatal(err)
	}
	defer c.Stop(t.Context())
	w, err := c.fileWriter()
	if err != nil || w == nil || w != c.writer || len(c.shutdownFuncs) != 3 {
		t.Fatalf("writer reuse: %v", err)
	}
	_, span := c.Tracer("test").Start(t.Context(), "file-export-test")
	span.End()
	counter, err := c.mp.Meter("test").Int64Counter("file_counter")
	if err != nil {
		t.Fatal(err)
	}
	counter.Add(t.Context(), 1)
	if err := c.Stop(t.Context()); err != nil {
		t.Fatal(err)
	}
	if c.writer != nil || c.IsActive() {
		t.Fatal("writer retained")
	}
	if err := os.Rename(path, path+".closed"); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(path + ".closed")
	if err != nil || !bytes.Contains(data, []byte("file-export-test")) || !bytes.Contains(data, []byte("file_counter")) {
		t.Fatalf("incomplete flush: %v", err)
	}
}

// Package exporter owns the file output used by both telemetry pipelines.
package exporter

import (
	"fmt"
	"io"
	"os"
	"path/filepath"

	"gopkg.in/natefinch/lumberjack.v2"
)

func OpenFile(path string, sizeMB, ageDays, backups int) (io.WriteCloser, error) {
	if path == "" {
		return nil, fmt.Errorf("file exporter requires stdout_file")
	}
	if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
		return nil, fmt.Errorf("create telemetry log dir: %w", err)
	}
	return &lumberjack.Logger{Filename: path, MaxSize: sizeMB, MaxAge: ageDays, MaxBackups: backups, Compress: true, LocalTime: true}, nil
}

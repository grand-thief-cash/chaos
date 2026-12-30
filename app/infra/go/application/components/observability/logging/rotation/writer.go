package rotation

import (
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
)

// Writer rotates log file based on configured interval (RotateInterval).
// Filenames follow pattern: <base>.log.YYYYMMDD (if interval >= 24h) else <base>.log.YYYYMMDDHHmmss
// This keeps the previously requested daily style while supporting arbitrary intervals.
type Writer struct {
	mu        sync.Mutex
	dir       string
	baseName  string
	rotateCfg *Config

	closed      bool
	currentFile *os.File
	currentTag  string    // date or timestamp tag used in filename
	openedAt    time.Time // time when current file opened
}

var (
	dateFileRegex     = regexp.MustCompile(`^.+\.log\.[0-9]{8}$`)
	dateTimeFileRegex = regexp.MustCompile(`^.+\.log\.[0-9]{14}$`)
)

func New(dir, baseName string, rc *Config) (*Writer, error) {
	if rc == nil || rc.RotateInterval <= 0 {
		return nil, fmt.Errorf("invalid rotate interval: %v", rc)
	}
	w := &Writer{dir: dir, baseName: baseName, rotateCfg: rc}
	if err := w.rotateIfNeededLocked(time.Now()); err != nil {
		return nil, err
	}
	return w, nil
}

func (w *Writer) filenameTag(t time.Time) string {
	if w.rotateCfg.RotateInterval >= 24*time.Hour { // daily style
		return t.Format("20060102")
	}
	return t.Format("20060102150405")
}

func (w *Writer) filePathFor(tag string) string {
	return filepath.Join(w.dir, fmt.Sprintf("%s.log.%s", w.baseName, tag))
}

func (w *Writer) Write(p []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return 0, os.ErrClosed
	}
	if err := w.rotateIfNeededLocked(time.Now()); err != nil {
		return 0, err
	}
	return w.currentFile.Write(p)
}

func (w *Writer) Sync() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.currentFile != nil {
		return w.currentFile.Sync()
	}
	return nil
}

func (w *Writer) rotateIfNeededLocked(now time.Time) error {
	if w.currentFile != nil {
		elapsed := now.Sub(w.openedAt)
		if elapsed < w.rotateCfg.RotateInterval {
			return nil // still within interval
		}
		_ = w.currentFile.Sync()
		_ = w.currentFile.Close()
	}
	// open new file
	tag := w.filenameTag(now)
	path := w.filePathFor(tag)
	f, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0666)
	if err != nil {
		return fmt.Errorf("open rotated log file: %w", err)
	}
	w.currentFile = f
	w.currentTag = tag
	w.openedAt = now

	// cleanup
	if w.rotateCfg.CleanupEnabled && w.rotateCfg.MaxAge > 0 {
		w.cleanupOldLocked(now)
	}
	return nil
}

func (w *Writer) cleanupOldLocked(now time.Time) {
	entries, err := os.ReadDir(w.dir)
	if err != nil {
		return
	}
	cutoff := now.Add(-w.rotateCfg.MaxAge)
	prefix := w.baseName + ".log."
	for _, e := range entries {
		name := e.Name()
		if !strings.HasPrefix(name, prefix) {
			continue
		}
		if !(dateFileRegex.MatchString(name) || dateTimeFileRegex.MatchString(name)) {
			continue
		}
		stamp := strings.TrimPrefix(name, prefix)
		layout := "20060102"
		if len(stamp) == 14 { // with time
			layout = "20060102150405"
		}
		parsed, err := time.Parse(layout, stamp)
		if err != nil {
			continue
		}
		if parsed.Before(cutoff) {
			_ = os.Remove(filepath.Join(w.dir, name))
		}
	}
}

func (w *Writer) Close() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.closed = true
	if w.currentFile == nil {
		return nil
	}
	f := w.currentFile
	w.currentFile = nil
	return f.Close()
}

type Config struct {
	Enabled        bool          `yaml:"enabled" json:"enabled"`                 // 是否启用轮转
	RotateInterval time.Duration `yaml:"rotate_interval" json:"rotate_interval"` // 轮转时间间隔 (必须 >0 当 Enabled=true)
	MaxAge         time.Duration `yaml:"max_age" json:"max_age"`                 // 日志保留时间
	CleanupEnabled bool          `yaml:"cleanup_enabled" json:"cleanup_enabled"` // 是否启用清理
}

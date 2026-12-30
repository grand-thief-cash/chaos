package config

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"

	"gopkg.in/yaml.v3"
)

// Load decodes a single document. Supply a non-nil pointer to validate typed business settings.
func Load(path string, biz any, settings map[string]any) (*AppConfig, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	ext := strings.ToLower(filepath.Ext(path))
	var decode func([]byte, any) error
	var encode func(any) ([]byte, error)
	switch ext {
	case ".yaml", ".yml":
		decode = func(b []byte, v any) error {
			d := yaml.NewDecoder(bytes.NewReader(b))
			d.KnownFields(true)
			return singleDocument(d.Decode, v)
		}
		encode = yaml.Marshal
	case ".json":
		decode = func(b []byte, v any) error {
			d := json.NewDecoder(bytes.NewReader(b))
			d.UseNumber()
			d.DisallowUnknownFields()
			return singleDocument(d.Decode, v)
		}
		encode = json.Marshal
	default:
		return nil, fmt.Errorf("unsupported configuration extension %q", ext)
	}
	var sections map[string]any
	if err := decode(data, &sections); err != nil {
		return nil, fmt.Errorf("decode %s: %w", path, err)
	}
	if sections == nil {
		return nil, fmt.Errorf("expected configuration object in %s", path)
	}
	if biz != nil && (reflect.ValueOf(biz).Kind() != reflect.Pointer || reflect.ValueOf(biz).IsNil()) {
		return nil, fmt.Errorf("biz_config needs a non-nil pointer")
	}
	cfg := &AppConfig{BizConfig: biz, Sections: settings}
	for _, key := range slices.Sorted(maps.Keys(sections)) {
		value := sections[key]
		var dest any
		switch key {
		case "app_info":
			dest = &cfg.Info
		case "biz_config":
			if biz == nil {
				cfg.BizConfig = value
				continue
			}
			dest = biz
		default:
			var found bool
			dest, found = settings[key]
			if !found {
				return nil, fmt.Errorf("unknown configuration section %q", key)
			}
		}
		if value == nil {
			return nil, fmt.Errorf("%s: null section", key)
		}
		raw, err := encode(value)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", key, err)
		}
		if err := decode(raw, dest); err != nil {
			return nil, fmt.Errorf("%s: %w", key, err)
		}
	}
	return cfg, nil
}

func singleDocument(decode func(any) error, target any) error {
	if err := decode(target); err != nil {
		return err
	}
	if err := decode(new(any)); err != io.EOF {
		return fmt.Errorf("expected exactly one configuration document")
	}
	return nil
}

package logging

import (
	"fmt"
	"strings"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

const Name = "logging"

func Provider() registry.Provider {
	return registry.Define(Name, func() *Config { return &Config{} }, prepare, func(v *Config, c *core.Container) (core.Component, error) {
		if !v.Enabled {
			return core.NewBaseComponent(Name), nil
		}
		return New(v), nil
	})
}

func prepare(v *Config, info config.AppInfo) (bool, error) {
	if !v.Enabled {
		return true, nil
	}
	if v.Level == "" {
		v.Level = "INFO"
	}
	if v.Format == "" {
		v.Format = "json"
	}
	if v.Output == "" {
		v.Output = "stdout"
	}
	if strings.EqualFold(v.Output, "file") {
		if v.FileConfig == nil {
			v.FileConfig = &FileConfig{}
		}
		if v.FileConfig.Dir == "" {
			v.FileConfig.Dir = "./logs"
		}
		if v.FileConfig.Filename == "" {
			v.FileConfig.Filename = info.APPName
		}
		if v.FileConfig.Filename == "" {
			v.FileConfig.Filename = "app"
		}
	}
	if r := v.RotateConfig; r != nil && r.Enabled && (r.RotateInterval <= 0 || r.MaxAge < 0) {
		return false, fmt.Errorf("invalid rotation interval or max age")
	}
	return true, nil
}

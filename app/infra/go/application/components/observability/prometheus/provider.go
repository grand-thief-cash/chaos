package prometheus

import (
	"fmt"
	"strings"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

const Name = "prometheus"

func Provider() registry.Provider {
	return registry.Define(Name, func() *Config { return &Config{CollectGoMetrics: true, CollectProcess: true} }, prepare, func(v *Config, c *core.Container) (core.Component, error) {
		return New(v), nil
	})
}

func prepare(v *Config, info config.AppInfo) (bool, error) {
	if !v.Enabled {
		return false, nil
	}
	if v.Path != "" && (!strings.HasPrefix(v.Path, "/") || strings.ContainsAny(v.Path, "{} \t\r\n")) {
		return false, fmt.Errorf("invalid metrics path")
	}
	return true, core.ValidateAddress(v.Address)
}

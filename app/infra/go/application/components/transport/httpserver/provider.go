package httpserver

import (
	"fmt"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

const Name = "http_server"

func Provider() registry.Provider {
	return registry.Define(Name, func() *Config { return &Config{} }, prepare, func(v *Config, c *core.Container) (core.Component, error) {
		return New(v, c), nil
	})
}

func prepare(v *Config, info config.AppInfo) (bool, error) {
	if !v.Enabled {
		return false, nil
	}
	if v.ReadTimeout < 0 || v.WriteTimeout < 0 || v.IdleTimeout < 0 || v.GracefulTimeout < 0 {
		return false, fmt.Errorf("negative timeout")
	}
	v.ServiceName = info.APPName
	return true, core.ValidateAddress(v.Address)
}

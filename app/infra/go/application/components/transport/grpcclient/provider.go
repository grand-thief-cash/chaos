package grpcclient

import (
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

const Name = "grpc_clients"

func Provider() registry.Provider {
	return registry.Define(Name, func() *Config { return &Config{} }, prepare, func(v *Config, c *core.Container) (core.Component, error) {
		return New(v), nil
	})
}

func prepare(v *Config, info config.AppInfo) (bool, error) {
	if !v.Enabled {
		return false, nil
	}
	return true, v.normalize()
}

package grpcserver

import (
	"fmt"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

const Name = "grpc_server"

func Provider() registry.Provider {
	return registry.Define(Name, func() *Config { return &Config{} }, prepare, func(v *Config, c *core.Container) (core.Component, error) {
		return New(v, c), nil
	})
}

func prepare(v *Config, info config.AppInfo) (bool, error) {
	if !v.Enabled {
		return false, nil
	}
	if v.GracefulTimeout < 0 || v.MaxRecvMsgSize < 0 || v.MaxSendMsgSize < 0 {
		return false, fmt.Errorf("invalid timeout or message size")
	}
	return true, core.ValidateAddress(v.Address)
}

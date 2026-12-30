// Package application connects the framework to the built-in components.
package application

import (
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

// App is the service returned by Load and New.
type App = framework.App

// Load reads a configuration file using the built-in and additional providers.
func Load(path string, biz any, extra ...registry.Provider) (*App, error) {
	return framework.Load(path, biz, append(components.Builtins(), extra...))
}

// New creates a service from programmatic settings.
func New(cfg *config.AppConfig, extra ...registry.Provider) (*App, error) {
	return framework.New(cfg, append(components.Builtins(), extra...))
}

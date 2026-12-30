package neo4j

import (
	"fmt"
	"strings"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

const Name = "neo4j"

func Provider() registry.Provider {
	return registry.Define(Name, func() *Config { return &Config{} }, prepare, func(v *Config, c *core.Container) (core.Component, error) {
		return New(v), nil
	})
}

func prepare(v *Config, info config.AppInfo) (bool, error) {
	if !v.Enabled {
		return false, nil
	}
	setDefaults(v)
	if v.Encrypted && !strings.HasPrefix(v.URI, "neo4j+s://") && !strings.HasPrefix(v.URI, "bolt+s://") {
		return false, fmt.Errorf("encrypted Neo4j requires neo4j+s or bolt+s URI")
	}
	return true, nil
}

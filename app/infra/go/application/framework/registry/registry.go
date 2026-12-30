// Package registry holds construction rules scoped to one application.
package registry

import (
	"errors"
	"fmt"
	"sync"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

type BuilderFunc func(*config.AppConfig, *core.Container) (bool, core.Component, error)

type builder struct {
	name  string
	build BuilderFunc
}
type Registry struct {
	mu       sync.Mutex
	builders []builder
	frozen   bool
}

func New() *Registry {
	return &Registry{}
}

// RegisterAuto appends a constructor. Resolve dependencies through infra tags after construction.
func (r *Registry) RegisterAuto(fn BuilderFunc) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.frozen {
		return errors.New("registry already built")
	}
	if fn == nil {
		return errors.New("nil builder")
	}
	r.builders = append(r.builders, builder{build: fn})
	return nil
}

func (r *Registry) BuildAndRegisterAll(cfg *config.AppConfig, c *core.Container) error {
	r.mu.Lock()
	if r.frozen {
		r.mu.Unlock()
		return errors.New("registry already built")
	}
	r.frozen = true
	r.mu.Unlock()
	if cfg == nil || c == nil {
		return errors.New("nil configuration or container")
	}
	for i, b := range r.builders {
		name := b.name
		if name == "" {
			name = fmt.Sprintf("auto[%d]", i)
		}
		enabled, comp, err := b.build(cfg, c)
		if err != nil {
			return fmt.Errorf("build %s: %w", name, err)
		}
		if !enabled {
			continue
		}
		if b.name != "" && !core.IsNil(comp) && comp.Name() != b.name {
			return fmt.Errorf("provider %s produced component %q", name, comp.Name())
		}
		if err := c.Provide(comp); err != nil {
			return fmt.Errorf("register %s: %w", name, err)
		}
	}
	return nil
}

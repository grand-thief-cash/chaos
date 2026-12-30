package registry

import (
	"fmt"
	"maps"
	"slices"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

// A Provider associates a configuration section with a typed constructor.
// prepare validates and normalizes settings without I/O and decides whether to build.
type Provider struct {
	name     string
	defaults func() any
	bind     func(any, config.AppInfo) (BuilderFunc, error)
}

func Define[T any](name string, defaults func() *T, prepare func(*T, config.AppInfo) (bool, error), build func(*T, *core.Container) (core.Component, error)) Provider {
	if defaults == nil || prepare == nil || build == nil {
		return Provider{name: name}
	}
	return Provider{
		name: name,
		defaults: func() any {
			v := defaults()
			if v == nil {
				return nil
			}
			return v
		},
		bind: func(value any, info config.AppInfo) (BuilderFunc, error) {
			cfg, ok := value.(*T)
			if !ok || cfg == nil {
				return nil, fmt.Errorf("expected %T, got %T", new(T), value)
			}
			enabled, err := prepare(cfg, info)
			if err != nil || !enabled {
				return nil, err
			}
			return func(_ *config.AppConfig, c *core.Container) (bool, core.Component, error) {
				comp, err := build(cfg, c)
				return true, comp, err
			}, nil
		},
	}
}

func (p Provider) Name() string { return p.name }

// Settings allocates new section defaults and rejects duplicate or reserved names.
func Settings(providers []Provider) (map[string]any, error) {
	return settingsFor(providers, nil)
}

func settingsFor(providers []Provider, supplied map[string]any) (map[string]any, error) {
	sections := make(map[string]any, len(providers))
	for _, p := range providers {
		if p.name == "" || p.name == "app_info" || p.name == "biz_config" {
			return nil, fmt.Errorf("invalid provider name %q", p.name)
		}
		if _, exists := sections[p.name]; exists {
			return nil, fmt.Errorf("duplicate provider %q", p.name)
		}
		if p.defaults == nil || p.bind == nil {
			return nil, fmt.Errorf("incomplete provider %q", p.name)
		}
		v, ok := supplied[p.name]
		if !ok {
			v = p.defaults()
			if v == nil {
				return nil, fmt.Errorf("nil defaults for provider %q", p.name)
			}
		}
		sections[p.name] = v
	}
	return sections, nil
}

// Configure binds validated settings before constructors or external I/O can run.
func Configure(cfg *config.AppConfig, providers []Provider) (*Registry, error) {
	if cfg == nil {
		return nil, fmt.Errorf("nil application configuration")
	}
	settings, err := settingsFor(providers, cfg.Sections)
	if err != nil {
		return nil, err
	}
	for _, key := range slices.Sorted(maps.Keys(cfg.Sections)) {
		if _, ok := settings[key]; !ok {
			return nil, fmt.Errorf("unknown configuration section %q", key)
		}
	}
	cfg.Sections = settings
	r := New()
	for _, p := range providers {
		fn, err := p.bind(settings[p.name], cfg.Info)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", p.name, err)
		}
		if fn != nil {
			r.builders = append(r.builders, builder{name: p.name, build: fn})
		}
	}
	return r, nil
}

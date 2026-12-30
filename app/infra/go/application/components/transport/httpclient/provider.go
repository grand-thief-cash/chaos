package httpclient

import (
	"fmt"
	"net/url"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

const Name = "http_clients"

func Provider() registry.Provider {
	return registry.Define(Name, func() *Config { return &Config{} }, prepare, func(v *Config, c *core.Container) (core.Component, error) {
		return New(v), nil
	})
}

func prepare(v *Config, info config.AppInfo) (bool, error) {
	if !v.Enabled {
		return false, nil
	}
	for name, c := range v.Clients {
		if name == "" || c == nil || c.Timeout < 0 || c.IdleConnTimeout < 0 || c.MaxIdleConns < 0 || c.MaxIdleConnsPerHost < 0 {
			return false, fmt.Errorf("invalid client %q", name)
		}
		if c.BaseURL != "" {
			u, err := url.Parse(c.BaseURL)
			if err != nil || u.Host == "" || (u.Scheme != "http" && u.Scheme != "https") {
				return false, fmt.Errorf("invalid URL for %q", name)
			}
		}
		if r := c.Retry; r != nil && (r.MaxAttempts < 0 || r.InitialBackoff < 0 || r.MaxBackoff < 0 || r.BackoffMultiplier < 0) {
			return false, fmt.Errorf("invalid retry for %q", name)
		}
	}
	return true, nil
}

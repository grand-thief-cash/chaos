package registry

import (
	"testing"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

func TestBuilderIsolation(t *testing.T) {
	for _, tc := range []struct {
		name    string
		enabled bool
		comp    core.Component
		ok      bool
	}{
		{"disabled", false, nil, true},
		{"nil", true, nil, false},
		{"typed nil", true, (*core.BaseComponent)(nil), false},
		{"duplicate", true, core.NewBaseComponent("logging"), false},
		{"valid", true, core.NewBaseComponent("custom"), true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r := New()
			if err := r.RegisterAuto(func(*config.AppConfig, *core.Container) (bool, core.Component, error) {
				return tc.enabled, tc.comp, nil
			}); err != nil {
				t.Fatal(err)
			}
			c := core.NewContainer()
			if err := c.Provide(core.NewBaseComponent("logging")); err != nil {
				t.Fatal(err)
			}
			err := r.BuildAndRegisterAll(&config.AppConfig{}, c)
			if (err == nil) != tc.ok {
				t.Fatal(err)
			}
			if r.RegisterAuto(nil) == nil {
				t.Fatal("late register succeeded")
			}
		})
	}
}

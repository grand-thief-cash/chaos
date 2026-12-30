package framework_test

import (
	"context"
	"os"
	"path/filepath"
	"testing"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/hooks"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

func TestExplicitProviders(t *testing.T) {
	path := filepath.Join(t.TempDir(), "service.yaml")
	if err := os.WriteFile(path, []byte("worker: {enabled: true}"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := framework.Load(path, nil, nil); err == nil {
		t.Fatal("accepted an unregistered section")
	}
	type settings struct{ Enabled bool }
	worker := core.NewBaseComponent("worker")
	provider := registry.Define("worker", func() *settings { return &settings{} },
		func(s *settings, _ config.AppInfo) (bool, error) { return s.Enabled, nil },
		func(*settings, *core.Container) (core.Component, error) { return worker, nil })
	app, err := framework.Load(path, nil, []registry.Provider{provider})
	if err != nil {
		t.Fatal(err)
	}
	if err := app.AddHook("check", hooks.AfterStart, func(context.Context) error {
		defer app.Shutdown()
		got, err := app.GetComponent("worker")
		if err != nil {
			return err
		}
		if got != worker || !worker.IsActive() {
			t.Error("worker not started")
		}
		return nil
	}, 0); err != nil {
		t.Fatal(err)
	}
	if err := app.RunWithContext(t.Context()); err != nil {
		t.Fatal(err)
	}
	if worker.IsActive() {
		t.Fatal("worker not stopped")
	}
	cfg := &config.AppConfig{}
	if _, err := framework.New(cfg, nil); err != nil {
		t.Fatal(err)
	}
	if len(cfg.Sections) != 0 {
		t.Fatalf("implicit sections: %v", cfg.Sections)
	}
}

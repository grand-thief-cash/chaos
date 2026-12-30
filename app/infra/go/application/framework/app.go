// Package framework assembles and runs services with an explicit set of providers.
package framework

import (
	"context"
	"errors"
	"os"
	"os/signal"
	"sync"
	"syscall"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/autowire"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/hooks"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/lifecycle"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

// App owns the registry, container and lifecycle of a single run.
type App struct {
	Registry  *registry.Registry
	cfg       *config.AppConfig
	container *core.Container
	lifecycle *lifecycle.Manager
	mu        sync.Mutex
	used      bool
	cancel    context.CancelFunc
}

// Load decodes a file using registered schemas and validates it before startup.
func Load(path string, biz any, providers []registry.Provider) (*App, error) {
	sections, err := registry.Settings(providers)
	if err != nil {
		return nil, err
	}
	cfg, err := config.Load(path, biz, sections)
	if err != nil {
		return nil, err
	}
	return New(cfg, providers)
}

// New consumes a programmatic configuration. Each section must be a pointer to its component's Config.
func New(cfg *config.AppConfig, providers []registry.Provider) (*App, error) {
	r, err := registry.Configure(cfg, providers)
	if err != nil {
		return nil, err
	}
	c := core.NewContainer()
	return &App{cfg: cfg, Registry: r, container: c, lifecycle: lifecycle.New(c)}, nil
}

func (a *App) SetShutdownTimeout(d time.Duration) { a.lifecycle.SetShutdownTimeout(d) }

func (a *App) AddHook(name string, phase hooks.Phase, fn hooks.HookFunc, priority int) error {
	return a.lifecycle.AddHook(name, phase, fn, priority)
}

func (a *App) GetComponent(name string) (core.Component, error) { return a.container.Resolve(name) }

func (a *App) ProvideComponent(comp core.Component) error {
	return a.container.Provide(comp)
}

func (a *App) Run() error {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	return a.RunWithContext(ctx)
}

func (a *App) RunWithContext(parent context.Context) error {
	a.mu.Lock()
	if a.used {
		a.mu.Unlock()
		return errors.New("application already run")
	}
	ctx, cancel := context.WithCancel(parent)
	a.used, a.cancel = true, cancel
	a.mu.Unlock()
	defer cancel()
	if err := ctx.Err(); err != nil {
		return err
	}
	if err := a.Registry.BuildAndRegisterAll(a.cfg, a.container); err != nil {
		return err
	}
	a.container.Freeze()
	if err := autowire.InjectAll(a.container); err != nil {
		return err
	}
	if err := a.lifecycle.StartAll(ctx); err != nil {
		return err
	}
	var failure error
	select {
	case <-ctx.Done():
	case failure = <-a.lifecycle.Failures():
	}
	cancel()
	return errors.Join(failure, a.lifecycle.StopAll(context.Background()))
}

// Shutdown requests cancellation. Wait for Run or RunWithContext for the cleanup result.
func (a *App) Shutdown() {
	a.mu.Lock()
	cancel := a.cancel
	a.mu.Unlock()
	if cancel != nil {
		cancel()
	}
}

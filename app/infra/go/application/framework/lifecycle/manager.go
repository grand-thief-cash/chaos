package lifecycle

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/hooks"
)

// Manager owns the exact startup sequence including partially started components.
type Manager struct {
	container       *core.Container
	hooks           *hooks.Manager
	mu              sync.Mutex
	started         []core.Component
	used, stopped   bool
	stopErr         error
	shutdownTimeout time.Duration
	failures        chan error
}

func New(c *core.Container) *Manager {
	return &Manager{container: c, hooks: hooks.NewManager(), shutdownTimeout: 30 * time.Second, failures: make(chan error, 1)}
}

func (lm *Manager) SetShutdownTimeout(d time.Duration) {
	lm.mu.Lock()
	defer lm.mu.Unlock()
	if !lm.used && d > 0 {
		lm.shutdownTimeout = d
	}
}

func (lm *Manager) AddHook(name string, phase hooks.Phase, fn hooks.HookFunc, priority int) error {
	return lm.hooks.Register(&hooks.Hook{Name: name, Phase: phase, Function: fn, Priority: priority})
}

func (lm *Manager) Failures() <-chan error { return lm.failures }

func (lm *Manager) StartAll(ctx context.Context) error {
	lm.mu.Lock()
	defer lm.mu.Unlock()
	if lm.used || lm.stopped {
		return errors.New("lifecycle already used")
	}
	lm.used = true
	lm.container.Freeze()
	if err := lm.start(ctx); err != nil {
		return errors.Join(err, lm.stop(context.Background()))
	}
	return nil
}

func (lm *Manager) start(ctx context.Context) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if err := lm.hooks.Execute(ctx, hooks.BeforeStart); err != nil {
		return err
	}
	ordered, err := lm.container.ValidateDependencies()
	if err != nil {
		return fmt.Errorf("dependency validation: %w", err)
	}
	for _, comp := range ordered {
		if err := ctx.Err(); err != nil {
			return err
		}
		if s, ok := comp.(interface{ ReportFailures(chan<- error) }); ok {
			s.ReportFailures(lm.failures)
		}
		start, cancel := context.WithTimeout(ctx, 30*time.Second)
		err := comp.Start(start)
		if err == nil {
			err = start.Err()
		}
		cancel()
		if err == nil || comp.IsActive() {
			lm.started = append(lm.started, comp)
		}
		if err != nil {
			return fmt.Errorf("start %s: %w", comp.Name(), err)
		}
		select {
		case err := <-lm.failures:
			return err
		default:
		}
	}
	if err := lm.hooks.Execute(ctx, hooks.AfterStart); err != nil {
		return err
	}
	lm.container.SetReady(true)
	return nil
}

func (lm *Manager) StopAll(ctx context.Context) error {
	lm.mu.Lock()
	defer lm.mu.Unlock()
	return lm.stop(ctx)
}

func (lm *Manager) stop(parent context.Context) error {
	if lm.stopped {
		return lm.stopErr
	}
	lm.stopped = true
	lm.container.SetReady(false)
	ctx, cancel := context.WithTimeout(parent, lm.shutdownTimeout)
	defer cancel()
	errs := []error{lm.hooks.Execute(ctx, hooks.BeforeShutdown)}
	for i := len(lm.started) - 1; i >= 0; i-- {
		comp := lm.started[i]
		if err := comp.Stop(ctx); err != nil {
			errs = append(errs, fmt.Errorf("stop %s: %w", comp.Name(), err))
		}
	}
	lm.started = nil
	errs = append(errs, lm.hooks.Execute(ctx, hooks.AfterShutdown), ctx.Err())
	lm.stopErr = errors.Join(errs...)
	return lm.stopErr
}

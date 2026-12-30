package lifecycle

import (
	"context"
	"errors"
	"net"
	"reflect"
	"testing"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/hooks"
)

type recorded struct {
	*core.BaseComponent
	stop func(context.Context) error
}

func (c *recorded) Stop(ctx context.Context) error {
	c.SetActive(false)
	return c.stop(ctx)
}

func TestStopBudgetAndErrors(t *testing.T) {
	c := core.NewContainer()
	lm := New(c)
	lm.SetShutdownTimeout(50 * time.Millisecond)
	var order []string
	var deadline time.Time
	check := func(name string) func(context.Context) error {
		return func(ctx context.Context) error {
			d, ok := ctx.Deadline()
			if !ok {
				t.Fatal("stop deadline absent")
			}
			if deadline.IsZero() {
				deadline = d
			}
			if !deadline.Equal(d) {
				t.Error("per-component budget reset")
			}
			order = append(order, name)
			if name == "second" {
				<-ctx.Done()
			}
			return nil
		}
	}
	first := &recorded{core.NewBaseComponent("first"), check("first")}
	second := &recorded{core.NewBaseComponent("second", "first"), check("second")}
	for _, comp := range []core.Component{first, second} {
		if err := c.Provide(comp); err != nil {
			t.Fatal(err)
		}
	}
	failure := errors.New("hook failure")
	lm.AddHook("failure", hooks.BeforeShutdown, func(context.Context) error { return failure }, 0)
	lm.AddHook("before", hooks.BeforeShutdown, check("before"), 1)
	lm.AddHook("after", hooks.AfterShutdown, check("after"), 1)
	if err := lm.StartAll(t.Context()); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		err := lm.StopAll(t.Context())
		if !errors.Is(err, failure) || !errors.Is(err, context.DeadlineExceeded) {
			t.Fatal(err)
		}
	}
	if !reflect.DeepEqual(order, []string{"before", "second", "first", "after"}) {
		t.Fatal(order)
	}
}

type failedServer struct {
	core.Server
	fail chan struct{}
	err  error
}

func (s *failedServer) Start(ctx context.Context) error {
	return s.Listen(ctx, "127.0.0.1:0", func(net.Listener) error { <-s.fail; return s.err })
}

func TestServeFailure(t *testing.T) {
	c := core.NewContainer()
	s := &failedServer{core.Server{BaseComponent: core.NewBaseComponent("server")}, make(chan struct{}), errors.New("serve failed")}
	if err := c.Provide(s); err != nil {
		t.Fatal(err)
	}
	lm := New(c)
	if err := lm.StartAll(t.Context()); err != nil {
		t.Fatal(err)
	}
	close(s.fail)
	select {
	case err := <-lm.Failures():
		if !errors.Is(err, s.err) || s.HealthCheck() == nil {
			t.Fatal(err)
		}
	case <-time.After(time.Second):
		t.Fatal("failure not delivered")
	}
	if err := lm.StopAll(t.Context()); err != nil {
		t.Fatal(err)
	}
}

func TestAfterStartRollback(t *testing.T) {
	c := core.NewContainer()
	a := core.NewBaseComponent("a")
	if err := c.Provide(a); err != nil {
		t.Fatal(err)
	}
	lm := New(c)
	sentinel := errors.New("setup failed")
	lm.AddHook("setup", hooks.AfterStart, func(context.Context) error { return sentinel }, 0)
	if err := lm.StartAll(t.Context()); !errors.Is(err, sentinel) || a.IsActive() {
		t.Fatalf("err=%v active=%v", err, a.IsActive())
	}
	if c.Provide(core.NewBaseComponent("late")) == nil {
		t.Fatal("container not frozen")
	}
}

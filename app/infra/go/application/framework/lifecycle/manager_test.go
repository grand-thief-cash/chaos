package lifecycle

import (
	"context"
	"fmt"
	"testing"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

// mockFailComponent is a component whose Start always fails.
type mockFailComponent struct {
	*core.BaseComponent
	startErr error
}

func (m *mockFailComponent) Start(ctx context.Context) error {
	_ = m.BaseComponent.Start(ctx)
	return m.startErr
}

func TestLifecycleManager_StartAll_FailureCleanup(t *testing.T) {
	c := core.NewContainer()
	compA := core.NewBaseComponent("a")
	compB := &mockFailComponent{
		BaseComponent: core.NewBaseComponent("b", "a"),
		startErr:      fmt.Errorf("intentional start failure"),
	}

	_ = c.Register("a", compA)
	_ = c.Register("b", compB)

	lm := New(c)
	err := lm.StartAll(context.Background())
	if err == nil {
		t.Fatal("expected StartAll to fail")
	}

	// "a" should have been stopped during cleanup
	if compA.IsActive() {
		t.Fatal("component 'a' should have been stopped during cleanup")
	}
}

func TestLifecycleManager_StopAll_Idempotent(t *testing.T) {
	c := core.NewContainer()
	comp := core.NewBaseComponent("a")
	_ = c.Register("a", comp)

	lm := New(c)
	_ = lm.StartAll(context.Background())

	// StopAll should be idempotent
	ctx := context.Background()
	lm.StopAll(ctx)
	lm.StopAll(ctx) // second call should be a no-op
}

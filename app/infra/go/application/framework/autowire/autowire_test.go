package autowire

import (
	"slices"
	"testing"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

func TestInjectDependencies(t *testing.T) {
	type service struct {
		*core.BaseComponent
		Required core.Component      `infra:"dep:db"`
		Same     *core.BaseComponent `infra:"dep:db"`
		Optional *core.BaseComponent `infra:"dep:absent?"`
	}
	c := core.NewContainer()
	s := &service{BaseComponent: core.NewBaseComponent("service")}
	if err := c.Provide(s); err != nil {
		t.Fatal(err)
	}
	if err := InjectAll(c); err == nil {
		t.Fatal("missing required dependency")
	}
	db := core.NewBaseComponent("db")
	if err := c.Provide(db); err != nil {
		t.Fatal(err)
	}
	c.Freeze()
	for range 2 {
		if err := InjectAll(c); err != nil {
			t.Fatal(err)
		}
		if s.Required != db || s.Same != db || s.Optional != nil || !slices.Equal(s.Dependencies(), []string{"db"}) {
			t.Fatalf("dependencies = %v", s.Dependencies())
		}
	}
}

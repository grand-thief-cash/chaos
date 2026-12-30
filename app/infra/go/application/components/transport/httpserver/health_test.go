package httpserver

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/telemetry"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/lifecycle"
)

func TestReadiness(t *testing.T) {
	c := core.NewContainer()
	dep := core.NewBaseComponent(logging.Name)
	h := New(&Config{Enabled: true, Address: "127.0.0.1:0", EnableHealth: true}, c)
	for _, comp := range []core.Component{dep, core.NewBaseComponent(telemetry.Name), h} {
		if err := c.Provide(comp); err != nil {
			t.Fatal(err)
		}
	}
	lm := lifecycle.New(c)
	if err := lm.StartAll(t.Context()); err != nil {
		t.Fatal(err)
	}
	check := func(path string, want int) {
		t.Helper()
		w := httptest.NewRecorder()
		h.Router().ServeHTTP(w, httptest.NewRequest(http.MethodGet, path, nil))
		if w.Code != want {
			t.Errorf("%s: %d want %d", path, w.Code, want)
		}
	}
	check("/readyz", 200)
	dep.SetActive(false)
	check("/readyz", 503)
	check("/livez", 200)
	if err := lm.StopAll(t.Context()); err != nil {
		t.Fatal(err)
	}
	if c.Ready() {
		t.Fatal("ready after stop")
	}
}

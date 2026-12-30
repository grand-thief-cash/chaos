package httpserver

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"time"

	"github.com/go-chi/chi/v5"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/telemetry"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/transport/httpserver/middleware"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

type Component struct {
	core.Server
	cfg       *Config
	container *core.Container
	router    chi.Router
	server    *http.Server
	extras    []RouteRegisterFunc
}

func New(cfg *Config, c *core.Container) *Component {
	return &Component{
		Server: core.Server{BaseComponent: core.NewBaseComponent(
			Name,
			logging.Name,
			telemetry.Name,
		)},
		cfg:       cfg,
		container: c,
	}
}

func (hc *Component) AddRouteRegistrar(fn RouteRegisterFunc) error {
	if fn == nil {
		return nil
	}
	if hc.IsActive() {
		return fmt.Errorf("cannot register route: http_server already started (use BeforeStart hook)")
	}
	hc.extras = append(hc.extras, fn)
	return nil
}

func (hc *Component) Router() chi.Router { return hc.router }

func (hc *Component) Start(ctx context.Context) error {

	if hc.cfg == nil || !hc.cfg.Enabled {
		return errors.New("http_server component enabled flag mismatch")
	}

	hc.applyDefaults()

	hc.router = chi.NewRouter()
	middleware.Install(hc.router, hc.cfg.ServiceName, hc.cfg.Address)

	if hc.cfg.EnableHealth {
		for _, path := range []string{"/healthz", "/heathz", "/livez", "/readyz"} {
			hc.router.Get(path, hc.healthHandler)
		}
	}

	if err := hc.registerAllRoutes(); err != nil {
		return err
	}

	hc.server = &http.Server{
		Addr:         hc.cfg.Address,
		ReadTimeout:  hc.cfg.ReadTimeout,
		WriteTimeout: hc.cfg.WriteTimeout,
		IdleTimeout:  hc.cfg.IdleTimeout,
		Handler:      hc.router,
	}

	return hc.Listen(ctx, hc.cfg.Address, hc.server.Serve)
}

func (hc *Component) Stop(ctx context.Context) error {
	hc.SetActive(false)
	if hc.server == nil {
		return nil
	}
	timeout := hc.cfg.GracefulTimeout
	if timeout <= 0 {
		timeout = 10 * time.Second
	}
	stopCtx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	if err := hc.server.Shutdown(stopCtx); err != nil {
		return errors.Join(err, hc.server.Close())
	}
	logging.Infof(ctx, "http_server server stopped")
	return nil
}

func (hc *Component) healthHandler(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path == "/readyz" && hc.container != nil {
		if !hc.container.Ready() {
			http.Error(w, "not ready", http.StatusServiceUnavailable)
			return
		}
		for _, comp := range hc.container.ListRegistered() {
			if !comp.IsActive() || comp.HealthCheck() != nil {
				http.Error(w, "not ready", http.StatusServiceUnavailable)
				return
			}
		}
	}
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write([]byte("ok"))
}

func (hc *Component) registerAllRoutes() error {
	for _, fn := range hc.extras {
		if err := fn(hc.router, hc.container); err != nil {
			return fmt.Errorf("route register failed: %w", err)
		}
	}
	return nil
}

func (hc *Component) applyDefaults() {
	if hc.cfg.Address == "" {
		hc.cfg.Address = ":8080"
	}
	if hc.cfg.ReadTimeout == 0 {
		hc.cfg.ReadTimeout = 15 * time.Second
	}
	if hc.cfg.WriteTimeout == 0 {
		hc.cfg.WriteTimeout = 15 * time.Second
	}
	if hc.cfg.IdleTimeout == 0 {
		hc.cfg.IdleTimeout = 60 * time.Second
	}
	if hc.cfg.GracefulTimeout == 0 {
		hc.cfg.GracefulTimeout = 10 * time.Second
	}
}

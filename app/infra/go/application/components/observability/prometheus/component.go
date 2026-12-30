package prometheus

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

type Component struct {
	core.Server
	cfg       *Config
	server    *http.Server
	registry  *prometheus.Registry
	namespace string
	subsystem string
}

func New(cfg *Config) *Component {
	return &Component{
		Server: core.Server{BaseComponent: core.NewBaseComponent(Name, logging.Name)},
		cfg:    cfg,
	}
}

func (c *Component) Start(ctx context.Context) error {

	// Apply defaults for missing config values
	if c.cfg == nil {
		return fmt.Errorf("nil prometheus config")
	}
	if c.cfg.Address == "" {
		c.cfg.Address = ":9090"
	}
	if c.cfg.Path == "" {
		c.cfg.Path = "/metrics"
	}

	c.registry = prometheus.NewRegistry()
	if c.cfg.CollectGoMetrics {
		_ = c.registry.Register(prometheus.NewGoCollector())
	}
	if c.cfg.CollectProcess {
		_ = c.registry.Register(prometheus.NewProcessCollector(prometheus.ProcessCollectorOpts{}))
	}
	c.namespace = c.cfg.Namespace
	c.subsystem = c.cfg.Subsystem

	mux := http.NewServeMux()
	mux.Handle(c.cfg.Path, promhttp.HandlerFor(c.registry, promhttp.HandlerOpts{}))

	c.server = &http.Server{
		Addr:              c.cfg.Address,
		Handler:           mux,
		ReadHeaderTimeout: 5 * time.Second,
	}

	return c.Listen(ctx, c.cfg.Address, c.server.Serve)
}

func (c *Component) Stop(ctx context.Context) error {
	c.SetActive(false)
	if c.server == nil {
		return nil
	}
	shutdownCtx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	if err := c.server.Shutdown(shutdownCtx); err != nil {
		return errors.Join(err, c.server.Close())
	}
	logging.Info(ctx, "prometheus component stopped")
	return nil
}

func (c *Component) Registry() *prometheus.Registry { return c.registry }

// Helpers to build fully qualified name.
func (c *Component) fqName(name string) string {
	if c.namespace == "" && c.subsystem == "" {
		return name
	}
	if c.namespace != "" && c.subsystem != "" {
		return c.namespace + "_" + c.subsystem + "_" + name
	}
	if c.namespace != "" {
		return c.namespace + "_" + name
	}
	return c.subsystem + "_" + name
}

// Public metric registration shortcuts.
func (c *Component) NewCounter(name, help string, labels []string) (*prometheus.CounterVec, error) {
	cv := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: c.fqName(name),
		Help: help,
	}, labels)
	if err := c.registry.Register(cv); err != nil {
		return nil, err
	}
	return cv, nil
}

func (c *Component) NewHistogram(name, help string, labels []string, buckets []float64) (*prometheus.HistogramVec, error) {
	hv := prometheus.NewHistogramVec(prometheus.HistogramOpts{
		Name:    c.fqName(name),
		Help:    help,
		Buckets: buckets,
	}, labels)
	if err := c.registry.Register(hv); err != nil {
		return nil, err
	}
	return hv, nil
}

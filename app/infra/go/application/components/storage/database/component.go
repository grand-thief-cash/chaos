// Package database owns the full lifecycle of named relational databases.
package database

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"maps"
	"slices"
	"sync"

	"gorm.io/gorm"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/logging"
	dbgorm "github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/gorm"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

type Component struct {
	*core.BaseComponent
	cfg   *Config
	mu    sync.RWMutex
	pools map[string]*gorm.DB
}

func New(cfg *Config) *Component {
	return &Component{BaseComponent: core.NewBaseComponent(Name, logging.Name), cfg: cfg}
}

// Start publishes the pools together. Database changes committed on an earlier source are durable.
func (c *Component) Start(ctx context.Context) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.IsActive() {
		return fmt.Errorf("database already started")
	}
	if c.cfg == nil || !c.cfg.Enabled {
		return fmt.Errorf("database disabled")
	}
	if err := c.cfg.Validate(); err != nil {
		return err
	}
	sink := dbgorm.Sink{Debugf: logging.Debugf, Infof: logging.Infof, Warnf: logging.Warnf, Errorf: logging.Errorf}
	log := dbgorm.NewLogger(sink, c.cfg.LogLevel, c.cfg.SlowThreshold)
	staged := make(map[string]*gorm.DB)
	for _, name := range slices.Sorted(maps.Keys(c.cfg.DataSources)) {
		pool, err := c.cfg.DataSources[name].open(ctx, name, log)
		if err != nil {
			return errors.Join(fmt.Errorf("open %s: %w", name, err), dbgorm.Close(staged))
		}
		staged[name] = pool
	}
	if err := ctx.Err(); err != nil {
		return errors.Join(err, dbgorm.Close(staged))
	}
	c.pools = staged
	c.SetActive(true)
	return nil
}

func (c *Component) Stop(context.Context) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.SetActive(false)
	return dbgorm.Close(c.pools)
}

func (c *Component) HealthCheck() error {
	c.mu.RLock()
	defer c.mu.RUnlock()
	if err := c.BaseComponent.HealthCheck(); err != nil {
		return err
	}
	return dbgorm.Ping(c.pools)
}

func (c *Component) GetDB(name string) (*gorm.DB, error) {
	c.mu.RLock()
	defer c.mu.RUnlock()
	if !c.IsActive() {
		return nil, errors.New("database inactive")
	}
	db, ok := c.pools[name]
	if !ok {
		return nil, fmt.Errorf("unknown datasource %q", name)
	}
	return db, nil
}

// GetSQLDB returns a borrowed handle. Only the component closes the pool.
func (c *Component) GetSQLDB(name string) (*sql.DB, error) {
	db, err := c.GetDB(name)
	if err != nil {
		return nil, err
	}
	return db.DB()
}

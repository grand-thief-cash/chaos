package database

import (
	"fmt"
	"maps"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect/postgres"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/migration"
)

type Config struct {
	Enabled       bool                   `yaml:"enabled" json:"enabled"`
	DataSources   map[string]*DataSource `yaml:"data_sources" json:"data_sources"`
	LogLevel      string                 `yaml:"log_level" json:"log_level"`
	SlowThreshold time.Duration          `yaml:"slow_threshold" json:"slow_threshold"`
}

type DataSource struct {
	dialect.Connection     `yaml:",inline"`
	Driver                 migration.Dialect `yaml:"driver" json:"driver"`
	Pool                   Pool              `yaml:"pool" json:"pool"`
	Migration              Migration         `yaml:"migration" json:"migration"`
	Postgres               *postgres.Options `yaml:"postgres" json:"postgres"`
	PingOnStart            bool              `yaml:"ping_on_start" json:"ping_on_start"`
	SkipDefaultTransaction bool              `yaml:"skip_default_tx" json:"skip_default_tx"`
	PrepareStmt            bool              `yaml:"prepare_stmt" json:"prepare_stmt"`
}

type Pool struct {
	MaxOpenConns int           `yaml:"max_open_conns" json:"max_open_conns"`
	MaxIdleConns int           `yaml:"max_idle_conns" json:"max_idle_conns"`
	ConnMaxLife  time.Duration `yaml:"conn_max_life" json:"conn_max_life"`
	ConnMaxIdle  time.Duration `yaml:"conn_max_idle" json:"conn_max_idle"`
}

type Migration struct {
	Enabled bool   `yaml:"enabled" json:"enabled"`
	BaseDir string `yaml:"base_dir" json:"base_dir"`
}

func (c *Config) Validate() error {
	if c == nil || len(c.DataSources) == 0 {
		return fmt.Errorf("at least one datasource required")
	}
	if c.SlowThreshold < 0 {
		return fmt.Errorf("negative slow_threshold")
	}
	for _, name := range slices.Sorted(maps.Keys(c.DataSources)) {
		ds := c.DataSources[name]
		if ds == nil || strings.TrimSpace(name) == "" || !filepath.IsLocal(name) || name == "." || strings.ContainsAny(name, "/\\:") {
			return fmt.Errorf("invalid datasource %q", name)
		}
		if err := ds.validate(); err != nil {
			return fmt.Errorf("datasource %s: %w", name, err)
		}
	}
	return nil
}

func (ds *DataSource) validate() error {
	if err := ds.Connection.Validate(); err != nil {
		return err
	}
	p := ds.Pool
	if p.MaxOpenConns < 0 || p.MaxIdleConns < 0 || p.ConnMaxLife < 0 || p.ConnMaxIdle < 0 || p.MaxOpenConns > 0 && p.MaxIdleConns > p.MaxOpenConns {
		return fmt.Errorf("invalid connection pool limits")
	}
	if ds.Migration.Enabled && strings.TrimSpace(ds.Migration.BaseDir) == "" {
		return fmt.Errorf("migration.base_dir required")
	}
	switch ds.Driver {
	case migration.DialectMySQL:
		if ds.Postgres != nil {
			return fmt.Errorf("postgres options on mysql source")
		}
	case migration.DialectPostgres:
		if ds.Postgres != nil {
			return ds.Postgres.Validate()
		}
	default:
		return fmt.Errorf("unsupported driver %q", ds.Driver)
	}
	return nil
}

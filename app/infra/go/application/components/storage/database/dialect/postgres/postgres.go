package postgres

import (
	"context"
	"database/sql"
	"fmt"
	"net/url"
	"strings"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/stdlib"
	pg "gorm.io/driver/postgres"
	"gorm.io/gorm"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/migration"
)

type Options struct {
	Schemas    []string   `yaml:"schemas" json:"schemas"`
	Extensions Extensions `yaml:"extensions" json:"extensions"`
}

type Extensions struct {
	TimescaleDB     bool   `yaml:"timescaledb" json:"timescaledb"`
	TimescaleSchema string `yaml:"timescale_schema" json:"timescale_schema"`
	Vector          bool   `yaml:"vector" json:"vector"`
}

func (ds Options) names() ([]string, error) {
	names, err := migration.SchemaNames(strings.Join(ds.Schemas, ","))
	if err != nil {
		return nil, err
	}
	if len(names) != len(ds.Schemas) {
		return nil, fmt.Errorf("each postgres.schemas entry must be one identifier")
	}
	return names, nil
}

func (ds Options) Validate() error {
	if _, err := ds.names(); err != nil {
		return err
	}
	if s := ds.Extensions.TimescaleSchema; s != "" {
		names, err := migration.SchemaNames(s)
		if !ds.Extensions.TimescaleDB || err != nil || len(names) != 1 {
			return fmt.Errorf("timescale_schema requires timescaledb and one identifier")
		}
	}
	return nil
}

func (ds Options) Open(c dialect.Connection) (*sql.DB, gorm.Dialector, error) {
	dsn := c.DSN
	if strings.TrimSpace(dsn) == "" {
		u := url.URL{Scheme: "postgres", Host: c.Address(5432), User: url.UserPassword(c.User, c.Password), Path: "/" + c.Database}
		q := url.Values{}
		for k, v := range c.Params {
			q.Set(k, v)
		}
		u.RawQuery = q.Encode()
		dsn = u.String()
	}
	cfg, err := pgx.ParseConfig(dsn)
	if err != nil {
		return nil, nil, fmt.Errorf("invalid PostgreSQL DSN")
	}
	names, err := ds.names()
	if err != nil {
		return nil, nil, err
	}
	if len(names) > 0 {
		cfg.RuntimeParams["search_path"] = strings.Join(names, ",")
	}
	pool := stdlib.OpenDB(*cfg)
	return pool, pg.New(pg.Config{Conn: pool}), nil
}

// Prepare serializes schema and extension creation before migration history is inspected.
func (ds Options) Prepare(ctx context.Context, db *sql.DB) (string, error) {
	names, err := ds.names()
	if err != nil {
		return "", err
	}
	if len(names) == 0 && !ds.Extensions.TimescaleDB && !ds.Extensions.Vector {
		return "", nil
	}
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return "", err
	}
	defer tx.Rollback()
	if _, err = tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(1296648018, 2)"); err != nil {
		return "", err
	}
	if err = prepareObjects(ctx, tx, ds, names); err != nil {
		return "", err
	}
	return strings.Join(names, ","), tx.Commit()
}

type sqlExecutor interface {
	ExecContext(context.Context, string, ...any) (sql.Result, error)
}

func prepareObjects(ctx context.Context, db sqlExecutor, ds Options, names []string) error {
	for _, schema := range names {
		if _, err := db.ExecContext(ctx, "CREATE SCHEMA IF NOT EXISTS "+schema); err != nil {
			return fmt.Errorf("prepare schema %s: %w", schema, err)
		}
	}
	if ds.Extensions.TimescaleDB {
		q := "CREATE EXTENSION IF NOT EXISTS timescaledb"
		if s := strings.TrimSpace(ds.Extensions.TimescaleSchema); s != "" {
			if parts, err := migration.SchemaNames(s); err != nil || len(parts) != 1 {
				return fmt.Errorf("invalid timescale schema %q", s)
			}
			if _, err := db.ExecContext(ctx, "CREATE SCHEMA IF NOT EXISTS "+s); err != nil {
				return err
			}
			q += " SCHEMA " + s
		}
		if _, err := db.ExecContext(ctx, q); err != nil {
			return fmt.Errorf("prepare timescaledb: %w", err)
		}
	}
	if ds.Extensions.Vector {
		if _, err := db.ExecContext(ctx, "CREATE EXTENSION IF NOT EXISTS vector"); err != nil {
			return fmt.Errorf("prepare pgvector: %w", err)
		}
	}
	return nil
}

// EnsureHypertable delegates identifier and interval parsing to PostgreSQL.
func EnsureHypertable(ctx context.Context, db *sql.DB, table, column, interval string) error {
	if table == "" || column == "" {
		return fmt.Errorf("table and time column required")
	}
	query := "SELECT create_hypertable($1::regclass,$2::name,if_not_exists => TRUE"
	args := []any{table, column}
	if strings.TrimSpace(interval) != "" {
		query += ",chunk_time_interval => $3::interval"
		args = append(args, interval)
	}
	_, err := db.ExecContext(ctx, query+")", args...)
	return err
}

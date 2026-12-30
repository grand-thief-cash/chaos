package database

import (
	"context"
	"database/sql"
	"errors"
	"net"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"

	driver "github.com/go-sql-driver/mysql"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect"
)

func TestStagedPools(t *testing.T) {
	cfg := &Config{Enabled: true, DataSources: map[string]*DataSource{
		"a": {Driver: "mysql", Connection: dialect.Connection{DSN: "app@tcp(localhost:3306)/app"}},
		"b": {Driver: "postgres", Connection: dialect.Connection{DSN: "host='unterminated"}},
	}}
	c := New(cfg)
	if err := c.Start(t.Context()); err == nil || !strings.Contains(err.Error(), "open b") {
		t.Fatalf("unexpected failure: %v", err)
	}
	if c.IsActive() || len(c.pools) != 0 {
		t.Fatal("published partial pools")
	}
	delete(cfg.DataSources, "b")
	canceled, cancel := context.WithCancel(t.Context())
	cancel()
	if err := c.Start(canceled); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	if err := c.Start(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := c.Start(t.Context()); err == nil {
		t.Fatal("duplicate start")
	}
	if _, err := c.GetDB("missing"); err == nil {
		t.Fatal("unknown source")
	}
	if err := c.Stop(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := c.Stop(t.Context()); err != nil {
		t.Fatal(err)
	}
}

func TestMixedSourcesIntegration(t *testing.T) {
	pg, my := os.Getenv("APPLICATION_TEST_POSTGRES_DSN"), os.Getenv("APPLICATION_TEST_MYSQL_DSN")
	if pg == "" || my == "" {
		t.Skip("requires disposable PostgreSQL and MySQL databases")
	}
	opts, err := driver.ParseDSN(my)
	if err != nil {
		t.Fatal(err)
	}
	host, port, err := net.SplitHostPort(opts.Addr)
	if err != nil {
		t.Fatal(err)
	}
	number, err := strconv.Atoi(port)
	if err != nil {
		t.Fatal(err)
	}
	cfg := &Config{Enabled: true, DataSources: map[string]*DataSource{
		"mysql": {Driver: "mysql", Connection: dialect.Connection{Host: host, User: opts.User, Password: opts.Passwd, Port: number, Database: opts.DBName}, Pool: Pool{MaxOpenConns: 3}, PingOnStart: true},
		"pg":    {Driver: "postgres", Connection: dialect.Connection{DSN: pg}, Pool: Pool{MaxOpenConns: 4}, PingOnStart: true, PrepareStmt: true},
	}}
	c := New(cfg)
	if err := c.Start(t.Context()); err != nil {
		t.Fatal(err)
	}
	defer c.Stop(t.Context())
	if err := c.HealthCheck(); err != nil {
		t.Fatal(err)
	}
	var handles []*sql.DB
	for name, source := range cfg.DataSources {
		db, err := c.GetDB(name)
		if err != nil {
			t.Fatal(err)
		}
		raw, err := c.GetSQLDB(name)
		if err != nil {
			t.Fatal(err)
		}
		backing, err := db.DB()
		if err != nil || backing != raw || raw.Stats().MaxOpenConnections != source.Pool.MaxOpenConns {
			t.Fatalf("pool %s: %v", name, err)
		}
		var n int
		if err := db.WithContext(t.Context()).Raw("SELECT 42").Scan(&n).Error; err != nil || n != 42 {
			t.Fatalf("%s query: %d %v", name, n, err)
		}
		handles = append(handles, raw)
	}
	if err := c.Stop(t.Context()); err != nil {
		t.Fatal(err)
	}
	if c.HealthCheck() == nil {
		t.Fatal("stopped component healthy")
	}
	for _, db := range handles {
		if db.PingContext(t.Context()) == nil {
			t.Fatal("retained pool after shutdown")
		}
	}
}

func TestStartupRollbackIntegration(t *testing.T) {
	dsn := os.Getenv("APPLICATION_TEST_POSTGRES_DSN")
	if dsn == "" {
		t.Skip("requires disposable PostgreSQL database")
	}
	observer, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer observer.Close()
	cfg := &Config{Enabled: true, DataSources: map[string]*DataSource{
		"first": {Driver: "postgres", Connection: dialect.Connection{DSN: dsn}, PingOnStart: true},
		"last":  {Driver: "mysql", Connection: dialect.Connection{DSN: "invalid"}},
	}}
	// Tag the first pool so other tests can use the same disposable server.
	if strings.HasPrefix(dsn, "postgres://") || strings.HasPrefix(dsn, "postgresql://") {
		sep := "?"
		if strings.Contains(dsn, "?") {
			sep = "&"
		}
		cfg.DataSources["first"].DSN += sep + "application_name=infra_rollback"
	} else {
		cfg.DataSources["first"].DSN += " application_name=infra_rollback"
	}
	c := New(cfg)
	if err := c.Start(t.Context()); err == nil || !strings.Contains(err.Error(), "open last") {
		t.Fatalf("unexpected failure: %v", err)
	}
	if c.IsActive() || len(c.pools) != 0 {
		t.Fatal("published partial pools")
	}
	deadline := time.Now().Add(3 * time.Second)
	for {
		var n int
		if err := observer.QueryRowContext(t.Context(), "SELECT COUNT(*) FROM pg_stat_activity WHERE application_name='infra_rollback'").Scan(&n); err != nil {
			t.Fatal(err)
		}
		if n == 0 {
			return
		}
		if time.Now().After(deadline) {
			t.Fatalf("%d leaked PostgreSQL sessions", n)
		}
		time.Sleep(20 * time.Millisecond)
	}
}

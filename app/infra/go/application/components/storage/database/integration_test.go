package database

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect/postgres"
)

func TestPostgresComponentIntegration(t *testing.T) {
	dsn := os.Getenv("APPLICATION_TEST_POSTGRES_DSN")
	if dsn == "" {
		t.Skip("requires disposable PostgreSQL database")
	}
	dir := t.TempDir()
	path := filepath.Join(dir, "postgresql", "test")
	if err := os.MkdirAll(path, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(path, "001.sql"), []byte("CREATE TABLE sample(id INTEGER); INSERT INTO sample VALUES (1);"), 0600); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		c := New(&Config{Enabled: true, DataSources: map[string]*DataSource{"test": {Driver: "postgres", Connection: dialect.Connection{DSN: dsn}, Postgres: &postgres.Options{Schemas: []string{"infra_first", "infra_second"}}, Migration: Migration{Enabled: true, BaseDir: dir}}}})
		if err := c.Start(t.Context()); err != nil {
			t.Fatal(err)
		}
		db, err := c.GetSQLDB("test")
		if err != nil {
			t.Fatal(err)
		}
		var n int
		if err := db.QueryRowContext(t.Context(), "SELECT COUNT(*) FROM sample").Scan(&n); err != nil || n != 1 {
			t.Fatalf("%v rows=%d", err, n)
		}
		if err := c.Stop(t.Context()); err != nil {
			t.Fatal(err)
		}
		if _, err := c.GetDB("test"); err == nil {
			t.Fatal("returned closed database")
		}
	}
}

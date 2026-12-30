package migration

import (
	"context"
	"database/sql"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	_ "github.com/go-sql-driver/mysql"
	_ "github.com/jackc/pgx/v5/stdlib"
)

// Only point the opt-in DSNs at disposable, empty databases.
func TestMigrationIntegration(t *testing.T) {
	for _, d := range []Dialect{DialectPostgres, DialectMySQL} {
		t.Run(string(d), func(t *testing.T) {
			key := "APPLICATION_TEST_" + strings.ToUpper(string(d)) + "_DSN"
			dsn := os.Getenv(key)
			if dsn == "" {
				t.Skip("set " + key + " to an empty disposable database")
			}
			driver := map[Dialect]string{DialectPostgres: "pgx", DialectMySQL: "mysql"}[d]
			db, err := sql.Open(driver, dsn)
			if err != nil {
				t.Fatal(err)
			}
			defer db.Close()
			ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
			defer cancel()
			dir := t.TempDir()
			schema, prefix := "", ""
			if d == DialectPostgres {
				if _, err := db.ExecContext(ctx, "CREATE SCHEMA infra_fixture"); err != nil {
					t.Fatal(err)
				}
				schema, prefix = "infra_fixture,public", "infra_fixture."
			}
			statement := "CREATE TABLE events (id INT, note VARCHAR(30)); INSERT INTO events VALUES(1,'a;b');"
			if d == DialectPostgres {
				statement += " DO $test$ BEGIN PERFORM 1; END; $test$;"
			}
			writeFile(t, dir, "001.sql", statement)
			start := make(chan struct{})
			results := make(chan error, 4)
			for range 4 {
				go func() { <-start; _, err := Run(ctx, db, d, dir, schema); results <- err }()
			}
			close(start)
			for range 4 {
				if err := <-results; err != nil {
					t.Error(err)
				}
			}
			if t.Failed() {
				return
			}
			checkCount(t, db, prefix+"events", 1)
			checkCount(t, db, prefix+"_migrations", 1)
			r, err := Run(ctx, db, d, dir, schema)
			if err != nil || len(r.Skipped) != 1 || len(r.Applied) != 0 {
				t.Fatalf("replay: %+v %v", r, err)
			}
			if d == DialectPostgres {
				_, err := db.ExecContext(ctx, "ALTER TABLE infra_fixture._migrations ADD CONSTRAINT reject_file CHECK (filename <> '002.sql')")
				if err != nil {
					t.Fatal(err)
				}
				writeFile(t, dir, "002.sql", "INSERT INTO events VALUES(2,'rollback');")
			} else {
				writeFile(t, dir, "002.sql", "CREATE TABLE partial_effect(id INT); INSERT INTO absent_table VALUES (1);")
			}
			if _, err := Run(ctx, db, d, dir, schema); err == nil {
				t.Fatal("missing injected failure")
			}
			_, err = Run(ctx, db, d, dir, schema)
			if err == nil {
				t.Fatal("unexpected replay")
			}
			if d == DialectMySQL && !strings.Contains(err.Error(), "pending migration") {
				t.Fatal(err)
			}
			checkCount(t, db, prefix+"events", 1)
			if d == DialectPostgres {
				checkCount(t, db, prefix+"_migrations", 1)
			}
		})
	}
}

func TestMySQLAutocommitIntegration(t *testing.T) {
	dsn := os.Getenv("APPLICATION_TEST_MYSQL_DSN")
	if dsn == "" {
		t.Skip("requires disposable MySQL database")
	}
	db, err := sql.Open("mysql", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	db.SetMaxOpenConns(1)
	if _, err = db.ExecContext(t.Context(), "SET SESSION autocommit=0"); err != nil {
		t.Fatal(err)
	}
	if _, err = Run(t.Context(), db, DialectMySQL, t.TempDir(), ""); err == nil || !strings.Contains(err.Error(), "autocommit") {
		t.Fatalf("expected autocommit error: %v", err)
	}
}

func checkCount(t *testing.T, db *sql.DB, table string, want int) {
	t.Helper()
	var n int
	if err := db.QueryRowContext(t.Context(), fmt.Sprintf("SELECT COUNT(*) FROM %s", table)).Scan(&n); err != nil || n != want {
		t.Fatalf("%s count=%d want %d: %v", table, n, want, err)
	}
}
func writeFile(t *testing.T, dir, name, q string) {
	t.Helper()
	if err := os.WriteFile(filepath.Join(dir, name), []byte(q), 0600); err != nil {
		t.Fatal(err)
	}
}

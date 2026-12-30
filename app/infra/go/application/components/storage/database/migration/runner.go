// Package migration provides a shared, version-tracked SQL migration runner
// for MySQL and PostgreSQL databases.
package migration

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"
)

// Dialect indicates the SQL dialect for minor syntax differences.
type Dialect string

const (
	DialectMySQL    Dialect = "mysql"
	DialectPostgres Dialect = "postgres"
)

// ResolveMigrateDir builds the canonical migration directory path from a base
// directory, dialect, and datasource name.
//
// Convention:
//
//	{base}/{dialect}/{datasource}/
//
// Example:
//
//	ResolveMigrateDir("./migrations", DialectPostgres, "kg")
//	→ "migrations/postgresql/kg"
//
//	ResolveMigrateDir("./migrations", DialectMySQL, "security")
//	→ "migrations/mysql/security"
func ResolveMigrateDir(base string, dialect Dialect, datasource string) string {
	return filepath.Join(base, dialectDirName(dialect), datasource)
}

// dialectDirName maps a Dialect to the canonical sub-directory name.
func dialectDirName(d Dialect) string {
	switch d {
	case DialectMySQL:
		return "mysql"
	case DialectPostgres:
		return "postgresql"
	default:
		return string(d)
	}
}

// Result holds statistics from a migration run.
type Result struct {
	Applied []string      // filenames of newly applied migrations
	Skipped []string      // filenames already applied (skipped)
	Elapsed time.Duration // total wall time
}

var identifier = regexp.MustCompile("^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")

func SchemaNames(schema string) ([]string, error) {
	if strings.TrimSpace(schema) == "" {
		return nil, nil
	}
	names := strings.Split(schema, ",")
	for i, n := range names {
		names[i] = strings.TrimSpace(n)
		if !identifier.MatchString(names[i]) {
			return nil, fmt.Errorf("invalid schema identifier %q", n)
		}
	}
	return names, nil
}

// Run serializes migrations in the database. It never retries failed SQL outside a transaction.
func Run(ctx context.Context, db *sql.DB, dialect Dialect, dir, schema string) (res *Result, err error) {
	start := time.Now()
	res = &Result{}
	defer func() { res.Elapsed = time.Since(start) }()
	if strings.TrimSpace(dir) == "" || db == nil {
		return res, errors.New("migration needs a database and directory")
	}
	files, err := listMigrationFiles(dir)
	if err != nil {
		return res, err
	}
	names, err := SchemaNames(schema)
	if err != nil {
		return res, err
	}
	switch dialect {
	case DialectPostgres:
		return res, runPostgres(ctx, db, files, names, res)
	case DialectMySQL:
		if len(names) != 0 {
			return res, errors.New("select MySQL database in DSN")
		}
		return res, runMySQL(ctx, db, files, res)
	default:
		return res, fmt.Errorf("unsupported dialect %q", dialect)
	}
}

func (r *Result) record(path string, applied bool) {
	if applied {
		r.Applied = append(r.Applied, filepath.Base(path))
	} else {
		r.Skipped = append(r.Skipped, filepath.Base(path))
	}
}

func execute(ctx context.Context, tx *sql.Tx, stmts []string) error {
	for i, q := range stmts {
		if _, err := tx.ExecContext(ctx, q); err != nil {
			return fmt.Errorf("statement %d: %w", i+1, err)
		}
	}
	return nil
}

func listMigrationFiles(dir string) ([]string, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, fmt.Errorf("read dir %s: %w", dir, err)
	}
	var files []string
	for _, e := range entries {
		if e.IsDir() {
			continue
		}
		if strings.HasSuffix(strings.ToLower(e.Name()), ".sql") {
			files = append(files, filepath.Join(dir, e.Name()))
		}
	}
	sort.Strings(files)
	return files, nil
}

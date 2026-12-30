package migration

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"path/filepath"
	"strings"
)

func runPostgres(ctx context.Context, db *sql.DB, files, names []string, res *Result) error {
	table := "_migrations"
	if len(names) > 0 {
		table = names[0] + "." + table
	}
	if len(files) == 0 {
		_, err := pgFile(ctx, db, table, names, "", true)
		return err
	}
	for i, path := range files {
		applied, err := pgFile(ctx, db, table, names, path, i == 0)
		if err != nil {
			return fmt.Errorf("migration %s: %w", filepath.Base(path), err)
		}
		res.record(path, applied)
	}
	return nil
}

func pgFile(ctx context.Context, db *sql.DB, table string, names []string, path string, first bool) (bool, error) {
	tx, err := db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return false, err
	}
	defer tx.Rollback()
	// A database-wide transaction lock also protects first-time creation of the history table.
	if _, err = tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(1296648018, 1)"); err != nil {
		return false, err
	}
	if len(names) > 0 {
		if _, err = tx.ExecContext(ctx, "SET LOCAL search_path TO "+strings.Join(names, ",")); err != nil {
			return false, err
		}
	}
	if first {
		if err = ensureTrackingTable(ctx, tx, DialectPostgres, table); err != nil {
			return false, err
		}
	}
	if path == "" {
		return false, tx.Commit()
	}
	name := filepath.Base(path)
	var one int
	err = tx.QueryRowContext(ctx, "SELECT 1 FROM "+table+" WHERE filename=$1", name).Scan(&one)
	if err == nil {
		return false, tx.Commit()
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return false, err
	}
	stmts, err := readSQL(path, DialectPostgres)
	if err != nil {
		return false, err
	}
	if err = execute(ctx, tx, stmts); err != nil {
		return false, err
	}
	if _, err = tx.ExecContext(ctx, "INSERT INTO "+table+" (filename) VALUES ($1)", name); err != nil {
		return false, fmt.Errorf("record: %w", err)
	}
	return true, tx.Commit()
}

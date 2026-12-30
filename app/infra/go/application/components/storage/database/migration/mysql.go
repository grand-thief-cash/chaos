package migration

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"fmt"
	"path/filepath"
	"time"
)

const mysqlLock = "chaos.application.migrations"

// MySQL DDL may commit implicitly. Keep an independently committed marker until the whole file succeeds.
func runMySQL(ctx context.Context, db *sql.DB, files []string, res *Result) (err error) {
	conn, err := db.Conn(ctx)
	if err != nil {
		return err
	}
	defer conn.Close()
	var ok int
	if err = conn.QueryRowContext(ctx, "SELECT GET_LOCK(?, 30)", mysqlLock).Scan(&ok); err != nil {
		discard(conn)
		return err
	}
	if ok != 1 {
		return errors.New("MySQL migration lock timeout")
	}
	defer func() {
		unlock, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		var released int
		e := conn.QueryRowContext(unlock, "SELECT RELEASE_LOCK(?)", mysqlLock).Scan(&released)
		if e != nil || released != 1 {
			discard(conn)
			err = errors.Join(err, errors.New("MySQL migration unlock failed"), e)
		}
	}()
	var autocommit int
	if err = conn.QueryRowContext(ctx, "SELECT @@SESSION.autocommit").Scan(&autocommit); err != nil {
		return err
	}
	if autocommit != 1 {
		return errors.New("MySQL migrations require autocommit for durable pending markers")
	}
	if err = ensureTrackingTable(ctx, conn, DialectMySQL, "_migrations"); err != nil {
		return err
	}
	var dirty string
	err = conn.QueryRowContext(ctx, "SELECT filename FROM _migrations WHERE checksum='pending' LIMIT 1").Scan(&dirty)
	if err == nil {
		return fmt.Errorf("pending migration %s requires manual reconciliation", dirty)
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return err
	}
	for _, path := range files {
		applied, e := mysqlFile(ctx, conn, path)
		if e != nil {
			return fmt.Errorf("migration %s: %w", filepath.Base(path), e)
		}
		res.record(path, applied)
	}
	return nil
}

func discard(conn *sql.Conn) {
	_ = conn.Raw(func(any) error { return driver.ErrBadConn })
}

func mysqlFile(ctx context.Context, conn *sql.Conn, path string) (bool, error) {
	name := filepath.Base(path)
	var one int
	err := conn.QueryRowContext(ctx, "SELECT 1 FROM _migrations WHERE filename=?", name).Scan(&one)
	if err == nil {
		return false, nil
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return false, err
	}
	stmts, err := readSQL(path, DialectMySQL)
	if err != nil {
		return false, err
	}
	if _, err = conn.ExecContext(ctx, "INSERT INTO _migrations (filename, checksum) VALUES (?, 'pending')", name); err != nil {
		return false, err
	}
	tx, err := conn.BeginTx(ctx, nil)
	if err != nil {
		return false, err
	}
	defer tx.Rollback()
	if err = execute(ctx, tx, stmts); err != nil {
		return false, err
	}
	result, err := tx.ExecContext(ctx, "UPDATE _migrations SET checksum='' WHERE filename=? AND checksum='pending'", name)
	if err != nil {
		return false, err
	}
	if rows, e := result.RowsAffected(); e != nil || rows != 1 {
		return false, errors.New("missing MySQL migration marker")
	}
	return true, tx.Commit()
}

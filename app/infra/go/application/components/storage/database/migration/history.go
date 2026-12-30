package migration

import (
	"context"
	"database/sql"
	"fmt"
)

type executor interface {
	ExecContext(context.Context, string, ...any) (sql.Result, error)
}

func ensureTrackingTable(ctx context.Context, db executor, dialect Dialect, tableName string) error {
	var ddl string
	switch dialect {
	case DialectMySQL:
		ddl = fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			id         INT AUTO_INCREMENT PRIMARY KEY,
			filename   VARCHAR(512) NOT NULL UNIQUE,
			applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
			checksum   VARCHAR(64) DEFAULT ''
		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4`, tableName)
	case DialectPostgres:
		ddl = fmt.Sprintf(`CREATE TABLE IF NOT EXISTS %s (
			id         BIGSERIAL PRIMARY KEY,
			filename   VARCHAR(512) NOT NULL UNIQUE,
			applied_at TIMESTAMP NOT NULL DEFAULT NOW(),
			checksum   VARCHAR(64) DEFAULT ''
		)`, tableName)
	default:
		return fmt.Errorf("unsupported dialect: %s", dialect)
	}

	_, err := db.ExecContext(ctx, ddl)
	return err
}

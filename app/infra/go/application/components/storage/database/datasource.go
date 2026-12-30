package database

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"

	"gorm.io/gorm"
	"gorm.io/gorm/logger"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect/mysql"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect/postgres"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/migration"
)

func (ds *DataSource) dialect() dialect.Dialect {
	if ds.Driver == migration.DialectMySQL {
		return mysql.Dialect{}
	}
	if ds.Postgres != nil {
		return *ds.Postgres
	}
	return postgres.Options{}
}

func (ds *DataSource) open(ctx context.Context, name string, log logger.Interface) (result *gorm.DB, err error) {
	if err = ctx.Err(); err != nil {
		return nil, err
	}
	d := ds.dialect()
	pool, adapter, err := d.Open(ds.Connection)
	if err != nil {
		return nil, err
	}
	defer func() {
		if err != nil {
			err = errors.Join(err, pool.Close())
		}
	}()
	ds.Pool.apply(pool)
	if ds.PingOnStart {
		check, cancel := context.WithTimeout(ctx, 5*time.Second)
		err = pool.PingContext(check)
		cancel()
		if err != nil {
			return nil, fmt.Errorf("ping: %w", err)
		}
	}
	db, err := gorm.Open(adapter, &gorm.Config{
		Logger:                                   log,
		DisableAutomaticPing:                     true,
		SkipDefaultTransaction:                   ds.SkipDefaultTransaction,
		PrepareStmt:                              ds.PrepareStmt,
		DisableForeignKeyConstraintWhenMigrating: ds.Driver == migration.DialectMySQL,
	})
	if err != nil {
		return nil, err
	}
	schema, err := d.Prepare(ctx, pool)
	if err != nil {
		return nil, fmt.Errorf("prepare: %w", err)
	}
	if ds.Migration.Enabled {
		dir := migration.ResolveMigrateDir(ds.Migration.BaseDir, ds.Driver, name)
		if _, err = migration.Run(ctx, pool, ds.Driver, dir, schema); err != nil {
			return nil, fmt.Errorf("migrate: %w", err)
		}
	}
	return db, nil
}

func (p Pool) apply(db *sql.DB) {
	if p.MaxOpenConns == 0 {
		p.MaxOpenConns = 50
	}
	if p.MaxIdleConns == 0 {
		p.MaxIdleConns = 10
	}
	if p.ConnMaxLife == 0 {
		p.ConnMaxLife = time.Hour
	}
	db.SetMaxOpenConns(p.MaxOpenConns)
	db.SetMaxIdleConns(p.MaxIdleConns)
	db.SetConnMaxLifetime(p.ConnMaxLife)
	db.SetConnMaxIdleTime(p.ConnMaxIdle)
}

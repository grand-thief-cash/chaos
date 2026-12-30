package mysql

import (
	"context"
	"database/sql"
	"fmt"
	"net/url"
	"strings"

	driver "github.com/go-sql-driver/mysql"
	mysqlgorm "gorm.io/driver/mysql"
	"gorm.io/gorm"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database/dialect"
)

type Dialect struct{}

func (Dialect) Open(c dialect.Connection) (*sql.DB, gorm.Dialector, error) {
	dsn := c.DSN
	if strings.TrimSpace(dsn) == "" {
		opts := driver.NewConfig()
		opts.Net = "tcp"
		opts.Addr = c.Address(3306)
		opts.User, opts.Passwd, opts.DBName = c.User, c.Password, c.Database
		q := url.Values{"parseTime": {"true"}, "charset": {"utf8mb4"}, "loc": {"Local"}}
		for k, v := range c.Params {
			q.Set(k, v)
		}
		dsn = opts.FormatDSN() + "?" + q.Encode()
	}
	parsed, err := driver.ParseDSN(dsn)
	if err != nil {
		return nil, nil, fmt.Errorf("invalid MySQL DSN")
	}
	connector, err := driver.NewConnector(parsed)
	if err != nil {
		return nil, nil, fmt.Errorf("create MySQL connector: %w", err)
	}
	pool := sql.OpenDB(connector)
	return pool, mysqlgorm.New(mysqlgorm.Config{Conn: pool, SkipInitializeWithVersion: true}), nil
}

func (Dialect) Prepare(context.Context, *sql.DB) (string, error) { return "", nil }

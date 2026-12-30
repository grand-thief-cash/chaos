// Package dialect defines database-specific operations used by the pool owner.
package dialect

import (
	"context"
	"database/sql"
	"errors"
	"net"
	"strconv"
	"strings"

	"gorm.io/gorm"
)

type Connection struct {
	DSN      string            `yaml:"dsn" json:"dsn"`
	Host     string            `yaml:"host" json:"host"`
	Port     int               `yaml:"port" json:"port"`
	User     string            `yaml:"user" json:"user"`
	Password string            `yaml:"password" json:"password"`
	Database string            `yaml:"database" json:"database"`
	Params   map[string]string `yaml:"params" json:"params"`
}

func (c Connection) Validate() error {
	if strings.TrimSpace(c.DSN) != "" {
		if c.Host != "" || c.Port != 0 || c.User != "" || c.Password != "" || c.Database != "" || len(c.Params) > 0 {
			return errors.New("use either dsn or individual connection fields")
		}
		return nil
	}
	if c.Host == "" || c.User == "" || c.Database == "" || c.Port < 0 || c.Port > 65535 {
		return errors.New("host, user, database and a valid port required without dsn")
	}
	return nil
}

func (c Connection) Address(defaultPort int) string {
	if c.Port == 0 {
		c.Port = defaultPort
	}
	return net.JoinHostPort(c.Host, strconv.Itoa(c.Port))
}

type Dialect interface {
	Open(Connection) (*sql.DB, gorm.Dialector, error)
	Prepare(context.Context, *sql.DB) (string, error)
}

package gorm

import (
	"context"
	"errors"
	"fmt"
	"time"

	"gorm.io/gorm"
)

func Close(pools map[string]*gorm.DB) error {
	var errs []error
	for name, pool := range pools {
		db, err := pool.DB()
		if err == nil {
			err = db.Close()
		}
		if err != nil {
			errs = append(errs, fmt.Errorf("close %s: %w", name, err))
		}
		delete(pools, name)
	}
	return errors.Join(errs...)
}

func Ping(pools map[string]*gorm.DB) error {
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	for name, pool := range pools {
		db, err := pool.DB()
		if err == nil {
			err = db.PingContext(ctx)
		}
		if err != nil {
			return fmt.Errorf("ping %s: %w", name, err)
		}
	}
	return nil
}

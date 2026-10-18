package dao

import (
	"context"
	"errors"
	"fmt"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"gorm.io/gorm"
	"sort"
	"time"
)

// NewDomainObservationDaoWithDB supports standalone consumers with an explicit
// connection. Infrastructure-managed services continue using the normal ctor.
func NewDomainObservationDaoWithDB(dsName string, db *gorm.DB) *DomainObservationDao {
	d := NewDomainObservationDao(dsName)
	d.db = db
	return d
}

func (d *DomainObservationDao) SaveMacroRiskReleases(ctx context.Context, input []model.MacroRiskRelease) (int, error) {
	rows := append([]model.MacroRiskRelease(nil), input...)
	sort.SliceStable(rows, func(i, j int) bool {
		a, b := string(rows[i].Source)+rows[i].EventKey, string(rows[j].Source)+rows[j].EventKey
		if a != b {
			return a < b
		}
		return rows[i].FirstSeenAt.Before(rows[j].FirstSeenAt)
	})
	inserted := 0
	err := d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		// Tiny CPI batches share one lock; no multi-stream lock ordering/deadlock.
		if err := tx.Exec("SELECT pg_advisory_xact_lock(70861018)").Error; err != nil {
			return err
		}
		for _, row := range rows {
			// Stamp after the write lock: queued requests cannot backdate a later
			// commit into a previously returned as-of page.
			row.ReceivedAt = time.Now().UTC().Truncate(time.Microsecond)
			var existing model.MacroRiskRelease
			err := tx.Where("observation_id = ?", row.ObservationID).Take(&existing).Error
			if err == nil {
				continue
			}
			if !errors.Is(err, gorm.ErrRecordNotFound) {
				return err
			}
			var prior model.MacroRiskRelease
			err = tx.Where("event_key = ? AND source = ? AND reference_period IS NOT DISTINCT FROM ?", row.EventKey, row.Source, row.ReferencePeriod).
				Order("first_seen_at DESC, received_at DESC").Take(&prior).Error
			if err == nil {
				if prior.ContentHash == row.ContentHash {
					continue
				}
				if !row.FirstSeenAt.After(prior.FirstSeenAt) {
					return fmt.Errorf("%w: %s", model.ErrMacroReleaseCaptureConflict, row.Metric)
				}
			} else if !errors.Is(err, gorm.ErrRecordNotFound) {
				return err
			}
			if err := tx.Create(&row).Error; err != nil {
				return err
			}
			inserted++
		}
		return nil
	})
	if err != nil {
		return 0, err
	}
	return inserted, nil
}

func (d *DomainObservationDao) MacroRiskReleases(ctx context.Context, start, asOf time.Time, limit, offset int) ([]model.MacroRiskRelease, error) {
	rows := []model.MacroRiskRelease{}
	err := d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		// Await writers already stamped before asOf. Later writers obtain a
		// newer receipt under the exclusive lock, preserving pagination.
		if err := tx.Exec("SELECT pg_advisory_xact_lock_shared(70861018)").Error; err != nil {
			return err
		}
		return tx.Where("scheduled_at >= ? AND first_seen_at <= ? AND received_at <= ?", start, asOf, asOf).
			Order("first_seen_at ASC, observation_id ASC").Offset(offset).Limit(limit).Find(&rows).Error
	})
	return rows, err
}

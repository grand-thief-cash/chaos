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

func (d *DomainObservationDao) SaveUSRiskObservations(ctx context.Context, input []model.USRiskObservation) (int, error) {
	rows := append([]model.USRiskObservation(nil), input...)
	sort.SliceStable(rows, func(i, j int) bool {
		if rows[i].StreamKey != rows[j].StreamKey {
			return rows[i].StreamKey < rows[j].StreamKey
		}
		return rows[i].FirstSeenAt.Before(rows[j].FirstSeenAt)
	})
	inserted := 0
	err := d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if e := tx.Exec("SELECT pg_advisory_xact_lock(70861019)").Error; e != nil {
			return e
		}
		for _, row := range rows {
			var existing model.USRiskObservation
			e := tx.Where("observation_id = ?", row.ObservationID).Take(&existing).Error
			if e == nil {
				continue
			}
			if !errors.Is(e, gorm.ErrRecordNotFound) {
				return e
			}
			var prior model.USRiskObservation
			e = tx.Where("stream_key = ?", row.StreamKey).Order("first_seen_at DESC").Take(&prior).Error
			if e == nil {
				if prior.ContentHash == row.ContentHash {
					continue
				}
				if !row.FirstSeenAt.After(prior.FirstSeenAt) {
					return fmt.Errorf("%w: %s", model.ErrUSRiskCaptureConflict, row.Metric)
				}
			} else if !errors.Is(e, gorm.ErrRecordNotFound) {
				return e
			}
			row.ReceivedAt = time.Now().UTC().Truncate(time.Microsecond)
			if e = tx.Create(&row).Error; e != nil {
				return e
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

func (d *DomainObservationDao) USRiskObservations(ctx context.Context, metric, frequency string, start string, asOf time.Time, limit, offset int, latest bool) ([]model.USRiskObservation, error) {
	rows := []model.USRiskObservation{}
	err := d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if e := tx.Exec("SELECT pg_advisory_xact_lock_shared(70861019)").Error; e != nil {
			return e
		}
		query := tx.Model(&model.USRiskObservation{}).Where("observation_date >= ? AND first_seen_at <= ? AND received_at <= ? AND (source_at IS NULL OR source_at <= ?)", start, asOf, asOf, asOf)
		if metric != "" {
			query = query.Where("metric = ?", metric)
		}
		if frequency != "" {
			query = query.Where("frequency = ?", frequency)
		}
		if latest {
			return query.Select("DISTINCT ON (metric,source,provider_identity,frequency) *").Order("metric,source,provider_identity,frequency,observation_date DESC,source_at DESC NULLS LAST,first_seen_at DESC").Find(&rows).Error
		}
		return query.Order("first_seen_at ASC,observation_id ASC").Offset(offset).Limit(limit).Find(&rows).Error
	})
	return rows, err
}

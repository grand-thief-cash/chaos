package dao

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
	"time"
)

func (d *DomainObservationDao) SaveMacroRiskObservations(ctx context.Context, rows []model.MacroRiskObservation) error {
	return d.db.WithContext(ctx).Clauses(clause.OnConflict{DoNothing: true}).CreateInBatches(rows, 200).Error
}
func (d *DomainObservationDao) MacroRiskObservations(ctx context.Context, start time.Time) ([]model.MacroRiskObservation, error) {
	rows := []model.MacroRiskObservation{}
	// The latest received revision wins; retries do not overwrite first availability.
	err := d.db.WithContext(ctx).Raw(`WITH versions AS (
 SELECT DISTINCT ON (series_code,source,observed_at) *
 FROM ods.macro_risk_observation WHERE observed_at >= ?
 ORDER BY series_code,source,observed_at DESC,received_at DESC
), ranked AS (
 SELECT versions.*, row_number() OVER (PARTITION BY series_code,source ORDER BY observed_at DESC) AS position
 FROM versions
) SELECT observation_id,series_code,source,observed_at,received_at,value,unit,frequency,metadata
 FROM ranked WHERE position <= 1500 ORDER BY series_code,observed_at DESC`, start).Scan(&rows).Error
	return rows, err
}
func (d *DomainObservationDao) LatestMacroRiskSnapshot(ctx context.Context) (*model.MacroRiskSnapshot, error) {
	var row model.MacroRiskSnapshot
	err := d.db.WithContext(ctx).Order("evaluated_at DESC").Take(&row).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, nil
	}
	return &row, err
}
func (d *DomainObservationDao) MacroRiskAlerts(ctx context.Context, limit int) ([]model.MacroRiskAlert, error) {
	rows := []model.MacroRiskAlert{}
	err := d.db.WithContext(ctx).Order("created_at DESC,alert_id").Limit(limit).Find(&rows).Error
	return rows, err
}
func (d *DomainObservationDao) SaveMacroRiskSnapshot(ctx context.Context, row *model.MacroRiskSnapshot) error {
	return d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if err := tx.Exec("SELECT pg_advisory_xact_lock(70861017)").Error; err != nil {
			return err
		}
		var prior model.MacroRiskSnapshot
		e := tx.Order("evaluated_at DESC").Take(&prior).Error
		if e != nil && !errors.Is(e, gorm.ErrRecordNotFound) {
			return e
		}
		if e == nil && row.EvaluatedAt.Before(prior.EvaluatedAt) {
			return nil
		}
		result := tx.Clauses(clause.OnConflict{DoNothing: true}).Create(row)
		if result.Error != nil {
			return result.Error
		}
		if result.RowsAffected == 0 {
			return nil
		}
		type factor struct {
			Code  string `json:"code"`
			Level string `json:"level"`
			Title string `json:"title"`
		}
		type body struct {
			Factors []factor `json:"factors"`
		}
		var old, newBody body
		if e == nil {
			if err := json.Unmarshal(prior.Payload, &old); err != nil {
				return err
			}
		}
		if err := json.Unmarshal(row.Payload, &newBody); err != nil {
			return err
		}
		levels := map[string]string{}
		for _, f := range old.Factors {
			levels[f.Code] = f.Level
		}
		for _, f := range newBody.Factors {
			before := levels[f.Code]
			if f.Level == "UNKNOWN" || before == f.Level || (before == "" && f.Level == "NORMAL") {
				continue
			}
			event := "OPEN"
			if f.Level == "NORMAL" {
				event = "RESOLVE"
			} else if before != "" && before != "NORMAL" {
				event = "UPDATE"
			}
			digest := sha256.Sum256([]byte(row.SnapshotID + ":" + f.Code + ":" + f.Level))
			alert := model.MacroRiskAlert{AlertID: hex.EncodeToString(digest[:]), SnapshotID: row.SnapshotID, CreatedAt: row.EvaluatedAt, FactorCode: f.Code, EventType: event, Severity: f.Level, Evidence: row.Payload}
			if err := tx.Create(&alert).Error; err != nil {
				return err
			}
		}
		return nil
	})
}

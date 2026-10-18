package dao

import (
	"context"
	"encoding/json"
	"errors"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"gorm.io/gorm"
	"time"
)

func (d *DomainObservationDao) SaveUSRiskDaily(ctx context.Context, input model.USRiskDailyWrite) (bool, error) {
	input.Events = append([]model.USRiskNotice(nil), input.Events...)
	inserted := false
	e := d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if e := tx.Exec("SELECT pg_advisory_xact_lock(70861020)").Error; e != nil {
			return e
		}
		var exact model.USRiskDailyState
		e := tx.Where("state_id=?", input.State.StateID).Take(&exact).Error
		if e == nil {
			return nil
		}
		if !errors.Is(e, gorm.ErrRecordNotFound) {
			return e
		}
		var prior model.USRiskDailyState
		e = tx.Where("asset=? AND rule_version=?", input.State.Asset, input.State.RuleVersion).Order("source_session DESC").Take(&prior).Error
		if e == nil {
			if input.State.ParentStateID == nil || *input.State.ParentStateID != prior.StateID || input.State.SourceSession <= prior.SourceSession || input.State.EvaluatedAt.Before(prior.EvaluatedAt) {
				return model.ErrUSRiskStateConflict
			}
		} else if errors.Is(e, gorm.ErrRecordNotFound) {
			if input.State.ParentStateID != nil {
				return model.ErrUSRiskStateConflict
			}
		} else {
			return e
		}
		if !input.State.Bootstrap {
			var old, newBody struct {
				Lifecycle struct {
					Active  bool   `json:"active"`
					Level   int    `json:"level"`
					Episode string `json:"episode_id"`
				} `json:"lifecycle"`
			}
			if json.Unmarshal(prior.Payload, &old) != nil || json.Unmarshal(input.State.Payload, &newBody) != nil {
				return model.ErrUSRiskDailyInput
			}
			expected := ""
			if !old.Lifecycle.Active && newBody.Lifecycle.Active {
				expected = "OPEN"
			}
			if old.Lifecycle.Active && !newBody.Lifecycle.Active {
				expected = "RESOLVE"
			}
			if old.Lifecycle.Active && newBody.Lifecycle.Active && newBody.Lifecycle.Level > old.Lifecycle.Level {
				expected = "UPGRADE"
			}
			if (expected == "" && len(input.Events) != 0) || (expected != "" && (len(input.Events) != 1 || input.Events[0].Transition != expected)) {
				return model.ErrUSRiskDailyInput
			}
			if expected == "OPEN" && newBody.Lifecycle.Episode != input.State.Asset+":"+input.State.SourceSession+":R26_HYBRID_HALF" {
				return model.ErrUSRiskDailyInput
			}
			if old.Lifecycle.Active && newBody.Lifecycle.Episode != old.Lifecycle.Episode {
				return model.ErrUSRiskDailyInput
			}
		}
		var observation model.USRiskObservation
		if e = tx.Where("observation_id=?", input.State.ObservationID).Take(&observation).Error; e != nil {
			return e
		}
		identities := map[string]string{"SPX": "SP500", "NDX": "NASDAQ100", "SOX": "NASDAQSOX"}
		s := input.State
		if observation.Metric != s.Asset || string(observation.Source) != "fred" || observation.ProviderIdentity != identities[s.Asset] || observation.Frequency != "daily" || observation.Unit != "index_points" || observation.ObservationDate != s.SourceSession || observation.FirstSeenAt.After(s.EvaluatedAt) || observation.ReceivedAt.After(s.EvaluatedAt) {
			return model.ErrUSRiskDailyInput
		}
		received := time.Now().UTC().Truncate(time.Microsecond)
		input.State.ReceivedAt = received
		if e = tx.Create(&input.State).Error; e != nil {
			return e
		}
		for i := range input.Events {
			input.Events[i].ReceivedAt = received
			if e = tx.Create(&input.Events[i]).Error; e != nil {
				return e
			}
		}
		inserted = true
		return nil
	})
	return inserted, e
}

func (d *DomainObservationDao) USRiskDailyStates(ctx context.Context, asOf time.Time) ([]model.USRiskDailyState, error) {
	rows := []model.USRiskDailyState{}
	e := d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if e := tx.Exec("SELECT pg_advisory_xact_lock_shared(70861020)").Error; e != nil {
			return e
		}
		return tx.Where("received_at<=? AND evaluated_at<=?", asOf, asOf).Select("DISTINCT ON (asset,rule_version) *").Order("asset,rule_version,source_session DESC").Find(&rows).Error
	})
	return rows, e
}
func (d *DomainObservationDao) USRiskNotices(ctx context.Context, asOf time.Time, limit int) ([]model.USRiskNotice, error) {
	rows := []model.USRiskNotice{}
	e := d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if e := tx.Exec("SELECT pg_advisory_xact_lock_shared(70861020)").Error; e != nil {
			return e
		}
		return tx.Where("received_at<=?", asOf).Order("received_at DESC,notice_id").Limit(limit).Find(&rows).Error
	})
	return rows, e
}

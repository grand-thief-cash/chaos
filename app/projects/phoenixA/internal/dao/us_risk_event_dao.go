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
	"math"
	"time"
)

func eventDigest(value any) string {
	b, _ := json.Marshal(value)
	hash := sha256.Sum256(b)
	return hex.EncodeToString(hash[:])
}
func (d *DomainObservationDao) SaveUSRiskEvents(ctx context.Context, inputs []model.USRiskEventInput) ([]model.USRiskEventNotice, error) {
	inserted := []model.USRiskEventNotice{}
	err := d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if e := tx.Exec("SELECT pg_advisory_xact_lock(70861021)").Error; e != nil {
			return e
		}
		if e := tx.Exec("SELECT pg_advisory_xact_lock_shared(70861020)").Error; e != nil {
			return e
		}
		for _, input := range inputs {
			var event *model.USRiskEventNotice
			var e error
			if input.Kind == "INTRADAY" {
				event, e = intradayEvent(tx, input)
			} else if input.Kind == "MACRO_CHANGE" {
				event, e = macroChangeEvent(tx, input)
			} else if input.Kind == "POLICY_ACTUAL" {
				event, e = policyEvent(tx, input)
			} else {
				event, e = cpiEvent(tx, input)
			}
			if e != nil {
				return e
			}
			if event == nil {
				continue
			}
			event.RulesetVersion = input.RulesetVersion
			event.ReceivedAt = time.Now().UTC().Truncate(time.Microsecond)
			event.NoticeID = eventDigest([]any{event.Kind, event.EventKey})
			result := tx.Clauses(clause.OnConflict{DoNothing: true}).Create(event)
			if result.Error != nil {
				return result.Error
			}
			if result.RowsAffected > 0 {
				inserted = append(inserted, *event)
			}
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return inserted, nil
}
func intradayEvent(tx *gorm.DB, input model.USRiskEventInput) (*model.USRiskEventNotice, error) {
	var quote model.USRiskObservation
	if e := tx.Where("observation_id=?", input.ObservationID).Take(&quote).Error; e != nil {
		return nil, model.ErrUSRiskEventInput
	}
	floors := map[string]float64{"SPX": 1, "NDX": 1.5}
	floor, ok := floors[quote.Metric]
	if !ok || quote.Frequency != "quote" || quote.SourceAt == nil || quote.Unit != "index_points" || quote.BaselineKind != "previous_close" || quote.BaselineValue == nil || *quote.BaselineValue <= 0 {
		return nil, model.ErrUSRiskEventInput
	}
	if quote.FirstSeenAt.After(input.EvaluatedAt) || quote.ReceivedAt.After(input.EvaluatedAt) || quote.SourceAt.After(input.EvaluatedAt) {
		return nil, model.ErrUSRiskEventInput
	}
	ny, _ := time.LoadLocation("America/New_York")
	local := input.EvaluatedAt.In(ny)
	source := quote.SourceAt.In(ny)
	if source.Format("2006-01-02") != quote.ObservationDate || source.Format("2006-01-02") != local.Format("2006-01-02") || source.Hour()*60+source.Minute() < 570 {
		return nil, nil
	}
	// The scheduler uses the verified cash calendar, including early closures.
	var latest model.USRiskObservation
	e := tx.Where("metric=? AND source=? AND provider_identity=? AND frequency='quote' AND first_seen_at<=? AND received_at<=? AND source_at<=?", quote.Metric, quote.Source, quote.ProviderIdentity, input.EvaluatedAt, input.EvaluatedAt, input.EvaluatedAt).Order("source_at DESC,first_seen_at DESC").Take(&latest).Error
	if e != nil {
		return nil, e
	}
	if latest.ObservationID != quote.ObservationID {
		return nil, nil
	}
	change := (quote.Value/(*quote.BaselineValue) - 1) * 100
	if math.IsNaN(change) || math.IsInf(change, 0) {
		return nil, model.ErrUSRiskEventInput
	}
	if change > -floor+1e-12 {
		return nil, nil
	}
	level := 1
	if change <= -2*floor+1e-12 {
		level = 2
	}
	scope := "SESSION:" + quote.Metric + ":" + quote.ObservationDate
	var stateID *string
	var prior model.USRiskDailyState
	e = tx.Where("asset=? AND rule_version='R33_DAILY_R26_V1' AND received_at<=? AND evaluated_at<=? AND source_session<=?", quote.Metric, input.EvaluatedAt, input.EvaluatedAt, quote.ObservationDate).Order("source_session DESC").Take(&prior).Error
	if e == nil {
		var state struct {
			Lifecycle struct {
				Active  bool   `json:"active"`
				Level   int    `json:"level"`
				Episode string `json:"episode_id"`
			} `json:"lifecycle"`
		}
		if json.Unmarshal(prior.Payload, &state) != nil {
			return nil, model.ErrUSRiskEventInput
		}
		if prior.SourceSession == quote.ObservationDate && !quote.SourceAt.After(prior.EvaluatedAt) {
			return nil, nil
		}
		stateID = &prior.StateID
		if state.Lifecycle.Active {
			if level <= state.Lifecycle.Level {
				return nil, nil
			}
			scope = "EPISODE:" + state.Lifecycle.Episode
		}
	} else if !errors.Is(e, gorm.ErrRecordNotFound) {
		return nil, e
	}
	var previous model.USRiskEventNotice
	e = tx.Where("kind='INTRADAY' AND scope_key=? AND ruleset_version=?", scope, input.RulesetVersion).Order("level DESC,received_at DESC").Take(&previous).Error
	transition := "OPEN"
	if e == nil {
		if previous.Level >= level {
			return nil, nil
		}
		transition = "UPGRADE"
	} else if !errors.Is(e, gorm.ErrRecordNotFound) {
		return nil, e
	}
	if stateID != nil && len(scope) > 8 && scope[:8] == "EPISODE:" {
		transition = "UPGRADE"
	}
	evidence, _ := json.Marshal(map[string]any{"metric": quote.Metric, "value": quote.Value, "previous_close": quote.BaselineValue, "daily_return_pct": change, "source": quote.Source, "provider_identity": quote.ProviderIdentity, "source_at": quote.SourceAt, "first_seen_at": quote.FirstSeenAt, "source_received_at": quote.ReceivedAt, "level": level, "rule_floor_pct": floor, "source_age_seconds": input.EvaluatedAt.Sub(*quote.SourceAt).Seconds()})
	event := &model.USRiskEventNotice{ScopeKey: scope, Kind: "INTRADAY", Asset: quote.Metric, Metric: quote.Metric, Level: level, Transition: transition, SourceSession: quote.ObservationDate, SourceAt: quote.SourceAt, InputObservationID: &quote.ObservationID, ReferenceStateID: stateID, EvaluatedAt: input.EvaluatedAt, Evidence: evidence}
	event.EventKey = eventDigest([]any{input.RulesetVersion, event.Kind, scope, level})
	return event, nil
}
func cpiEvent(tx *gorm.DB, input model.USRiskEventInput) (*model.USRiskEventNotice, error) {
	var row model.MacroRiskRelease
	if e := tx.Where("observation_id=?", input.ObservationID).Take(&row).Error; e != nil {
		return nil, model.ErrUSRiskEventInput
	}
	if row.FirstSeenAt.After(input.EvaluatedAt) || row.ReceivedAt.After(input.EvaluatedAt) {
		return nil, model.ErrUSRiskEventInput
	}
	prepareKind, releaseKind, updateKind, asset := "CPI_PREPARE", "CPI_RELEASE", "CPI_UPDATE", "CPI"
	employment := input.Kind == "ECON_PREPARE" || input.Kind == "ECON_ACTUAL"
	if employment {
		if row.Metric != "NFP_PAYROLL_CHANGE_SA" && row.Metric != "UNEMPLOYMENT_RATE_SA" {
			return nil, model.ErrUSRiskEventInput
		}
		prepareKind, releaseKind, updateKind, asset = "ECON_PREPARE", "ECON_RELEASE", "ECON_UPDATE", "JOBS"
	} else if row.Metric != "CPI_HEADLINE_MOM_SA" && row.Metric != "CPI_CORE_MOM_SA" && row.Metric != "CPI_HEADLINE_YOY_NSA" && row.Metric != "CPI_CORE_YOY_NSA" {
		return nil, model.ErrUSRiskEventInput
	}
	ny, _ := time.LoadLocation("America/New_York")
	event := &model.USRiskEventNotice{Kind: prepareKind, Asset: asset, Metric: row.Metric, Level: 0, Transition: "PREPARE", SourceSession: row.ScheduledAt.In(ny).Format("2006-01-02"), ScheduledAt: &row.ScheduledAt, ReleaseObservationID: &row.ObservationID, EvaluatedAt: input.EvaluatedAt}
	evidence := map[string]any{"metric": row.Metric, "unit": row.Unit, "scheduled_at": row.ScheduledAt, "reference_period": row.ReferencePeriod, "source": row.Source, "first_seen_at": row.FirstSeenAt, "source_received_at": row.ReceivedAt}
	if input.Kind == prepareKind {
		until := row.ScheduledAt.Sub(input.EvaluatedAt)
		if until <= 0 || until > 30*time.Minute {
			return nil, nil
		}
		event.ScopeKey = asset + ":" + row.ScheduledAt.UTC().Format(time.RFC3339)
		event.EventKey = eventDigest([]any{input.RulesetVersion, event.Kind, event.ScopeKey})
	} else {
		if row.Actual == nil || row.FirstSeenAt.Before(row.ScheduledAt) || input.EvaluatedAt.Before(row.ScheduledAt) {
			return nil, model.ErrUSRiskEventInput
		}
		event.ScopeKey = row.EventKey
		event.Kind = releaseKind
		event.Transition = "RELEASE"
		var previous model.USRiskEventNotice
		e := tx.Where("scope_key=? AND ruleset_version=? AND kind IN(?) AND (evidence->>'reference_period') IS NOT DISTINCT FROM ?", row.EventKey, input.RulesetVersion, []string{releaseKind, updateKind}, row.ReferencePeriod).Order("received_at DESC").Take(&previous).Error
		if e == nil {
			var p struct {
				Actual   float64  `json:"actual"`
				Previous *float64 `json:"previous"`
			}
			if json.Unmarshal(previous.Evidence, &p) != nil {
				return nil, model.ErrUSRiskEventInput
			}
			if p.Actual == *row.Actual && sameReleasePrevious(p.Previous, row.Previous) {
				return nil, nil
			}
			event.Kind = updateKind
			event.Transition = "UPDATE"
			evidence["previous_source_actual"] = p.Actual
			evidence["previous_source_previous"] = p.Previous
		} else if !errors.Is(e, gorm.ErrRecordNotFound) {
			return nil, e
		}
		var prior model.MacroRiskRelease
		e = tx.Where("event_key=? AND source=? AND reference_period IS NOT DISTINCT FROM ? AND actual IS NOT NULL AND first_seen_at<? AND received_at<=?", row.EventKey, row.Source, row.ReferencePeriod, row.FirstSeenAt, input.EvaluatedAt).Order("first_seen_at DESC").Take(&prior).Error
		if e == nil && prior.Actual != nil && (*prior.Actual != *row.Actual || !sameReleasePrevious(prior.Previous, row.Previous)) {
			event.Kind = updateKind
			event.Transition = "UPDATE"
			evidence["previous_source_actual"] = *prior.Actual
			evidence["previous_source_previous"] = prior.Previous
		} else if e != nil && !errors.Is(e, gorm.ErrRecordNotFound) {
			return nil, e
		}
		if event.Kind == releaseKind && input.EvaluatedAt.Sub(row.ScheduledAt) > 24*time.Hour {
			return nil, nil
		}
		if event.Kind == updateKind && input.EvaluatedAt.Sub(row.FirstSeenAt) > 24*time.Hour {
			return nil, nil
		}
		evidence["actual"] = *row.Actual
		evidence["previous"] = row.Previous
		evidence["pre_release_consensus"] = nil
		evidence["surprise_pp"] = nil
		evidence["surprise_value"] = nil
		evidence["surprise_unit"] = row.Unit
		if input.ConsensusObservationID != nil {
			var consensus model.MacroRiskRelease
			if e := tx.Where("observation_id=?", *input.ConsensusObservationID).Take(&consensus).Error; e != nil {
				return nil, model.ErrUSRiskEventInput
			}
			if consensus.EventKey != row.EventKey || consensus.Consensus == nil || !consensus.FirstSeenAt.Before(row.ScheduledAt) || !consensus.ReceivedAt.Before(row.ScheduledAt) {
				return nil, model.ErrUSRiskEventInput
			}
			if consensus.ReferencePeriod != nil {
				if row.ReferencePeriod == nil || *consensus.ReferencePeriod != *row.ReferencePeriod {
					return nil, model.ErrUSRiskEventInput
				}
			} else {
				// A forecast without a month cannot identify either member of a
				// combined release. Keep the raw forecast, never guess a surprise.
				var periods int64
				if e := tx.Model(&model.MacroRiskRelease{}).Where("event_key=? AND actual IS NOT NULL AND first_seen_at>=scheduled_at AND first_seen_at<=? AND received_at<=?", row.EventKey, input.EvaluatedAt, input.EvaluatedAt).Distinct("reference_period").Count(&periods).Error; e != nil {
					return nil, e
				}
				if periods > 1 {
					return nil, model.ErrUSRiskEventInput
				}
			}
			event.ConsensusObservationID = &consensus.ObservationID
			evidence["pre_release_consensus"] = *consensus.Consensus
			difference := math.Round((*row.Actual-*consensus.Consensus)*1e10) / 1e10
			evidence["surprise_value"] = difference
			if row.Unit == "percent" {
				evidence["surprise_pp"] = difference
				evidence["surprise_unit"] = "pp"
			}
		}
		event.EventKey = eventDigest([]any{input.RulesetVersion, event.Kind, event.ScopeKey, row.ObservationID})
	}
	event.Evidence, _ = json.Marshal(evidence)
	return event, nil
}
func sameReleasePrevious(a, b *float64) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return *a == *b
}
func (d *DomainObservationDao) USRiskEvents(ctx context.Context, at time.Time, limit int) ([]model.USRiskEventNotice, error) {
	rows := []model.USRiskEventNotice{}
	e := d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if e := tx.Exec("SELECT pg_advisory_xact_lock_shared(70861021)").Error; e != nil {
			return e
		}
		return tx.Where("received_at<=? AND evaluated_at<=?", at, at).Order("received_at DESC,notice_id").Limit(limit).Find(&rows).Error
	})
	return rows, e
}

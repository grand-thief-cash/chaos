package dao

import (
	"encoding/json"
	"errors"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"gorm.io/gorm"
	"time"
)

// Called under the event journal transaction lock: cursor and notice commit
// together, so concurrent workers and restarts cannot duplicate a crossing.
func macroChangeEvent(tx *gorm.DB, input model.USRiskEventInput) (*model.USRiskEventNotice, error) {
	var row model.USRiskObservation
	if err := tx.Where("observation_id=?", input.ObservationID).Take(&row).Error; err != nil {
		return nil, model.ErrUSRiskEventInput
	}
	if row.Metric != "US2Y" && row.Metric != "US10Y" && row.Metric != "US30Y" && row.Metric != "BRENT" && row.Metric != "DXY" {
		return nil, model.ErrUSRiskEventInput
	}
	if row.FirstSeenAt.After(input.EvaluatedAt) || row.ReceivedAt.After(input.EvaluatedAt) || (row.SourceAt != nil && row.SourceAt.After(input.EvaluatedAt)) {
		return nil, model.ErrUSRiskEventInput
	}
	var latest model.USRiskObservation
	err := tx.Where("metric=? AND source=? AND provider_identity=? AND frequency=? AND first_seen_at<=? AND received_at<=? AND (source_at IS NULL OR source_at<=?)", row.Metric, row.Source, row.ProviderIdentity, row.Frequency, input.EvaluatedAt, input.EvaluatedAt, input.EvaluatedAt).Order("observation_date DESC,source_at DESC NULLS LAST,first_seen_at DESC").Take(&latest).Error
	if err != nil {
		return nil, err
	}
	if latest.ObservationID != row.ObservationID {
		return nil, nil
	}
	movement, available := model.MacroDayMovement(row)
	key := eventDigest([]any{input.RulesetVersion, row.Metric, row.Source, row.ProviderIdentity, row.Frequency})
	var cursor model.MacroChangeCursor
	err = tx.Where("cursor_key=?", key).Take(&cursor).Error
	up, down := 0, 0
	if available && movement.Direction == "UP" {
		up = movement.Level
	}
	if available && movement.Direction == "DOWN" {
		down = movement.Level
	}
	if errors.Is(err, gorm.ErrRecordNotFound) {
		// Initial persisted baseline is visible in overview but is not a newly
		// occurring event merely because this consumer has just been enabled.
		cursor = model.MacroChangeCursor{CursorKey: key, RulesetVersion: input.RulesetVersion, LastObservationID: row.ObservationID, SourceSession: row.ObservationDate, MaxUpLevel: up, MaxDownLevel: down, UpdatedAt: time.Now().UTC()}
		return nil, tx.Create(&cursor).Error
	}
	if err != nil {
		return nil, err
	}
	if cursor.LastObservationID == row.ObservationID || row.ObservationDate < cursor.SourceSession {
		return nil, nil
	}
	if row.ObservationDate > cursor.SourceSession {
		cursor.MaxUpLevel = 0
		cursor.MaxDownLevel = 0
		cursor.SourceSession = row.ObservationDate
	}
	previous := cursor.MaxUpLevel
	if movement.Direction == "DOWN" {
		previous = cursor.MaxDownLevel
	}
	cursor.LastObservationID = row.ObservationID
	cursor.UpdatedAt = time.Now().UTC()
	// A newly received same-session quote remains a source fact even when the
	// provider is delayed. Preserve its source/receipt clocks; prior-session
	// archives cannot consume a current-session crossing.
	fresh := true
	ny, _ := time.LoadLocation("America/New_York")
	local := input.EvaluatedAt.In(ny)
	if row.Frequency == "quote" {
		fresh = row.SourceAt != nil && row.ObservationDate == local.Format("2006-01-02") && !row.SourceAt.After(input.EvaluatedAt)
	} else {
		// Daily facts retain their real source dates and never acquire quote clocks.
		fresh = local.Weekday() != time.Saturday && local.Weekday() != time.Sunday && row.ObservationDate >= local.AddDate(0, 0, -5).Format("2006-01-02")
	}
	if fresh {
		if up > cursor.MaxUpLevel {
			cursor.MaxUpLevel = up
		}
		if down > cursor.MaxDownLevel {
			cursor.MaxDownLevel = down
		}
	}
	if err = tx.Save(&cursor).Error; err != nil {
		return nil, err
	}
	if !fresh || !available || movement.Level == 0 || movement.Level <= previous {
		return nil, nil
	}
	transition := "OPEN"
	if previous > 0 {
		transition = "UPGRADE"
	}
	fact := map[string]any{"metric": row.Metric, "value": row.Value, "unit": row.Unit, "change_value": movement.Value, "change_unit": movement.Unit, "direction": movement.Direction, "level": movement.Level, "watch_band": movement.Low, "large_band": movement.High, "baseline_kind": movement.BaselineKind, "baseline_value": row.BaselineValue, "baseline_date": row.BaselineDate, "source": row.Source, "provider_identity": row.ProviderIdentity, "frequency": row.Frequency, "source_at": row.SourceAt, "source_date": row.ObservationDate, "first_seen_at": row.FirstSeenAt, "source_received_at": row.ReceivedAt}
	if row.SourceAt != nil {
		fact["source_age_seconds"] = input.EvaluatedAt.Sub(*row.SourceAt).Seconds()
	}
	evidence, _ := json.Marshal(fact)
	scope := "MACRO:" + row.Metric + ":" + string(row.Source) + ":" + row.ProviderIdentity + ":" + row.Frequency + ":" + row.ObservationDate + ":" + movement.Direction
	event := &model.USRiskEventNotice{Kind: "MACRO_CHANGE", Asset: row.Metric, Metric: row.Metric, ScopeKey: scope, Level: movement.Level, Transition: transition, SourceSession: row.ObservationDate, SourceAt: row.SourceAt, InputObservationID: &row.ObservationID, EvaluatedAt: input.EvaluatedAt, Evidence: evidence}
	event.EventKey = eventDigest([]any{input.RulesetVersion, event.Kind, scope, movement.Level})
	return event, nil
}

package dao

import (
	"encoding/json"
	"errors"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"gorm.io/gorm"
	"time"
)

func policyEvent(tx *gorm.DB, input model.USRiskEventInput) (*model.USRiskEventNotice, error) {
	// Pair reads must not straddle a release-journal transaction.
	if err := tx.Exec("SELECT pg_advisory_xact_lock_shared(70861018)").Error; err != nil {
		return nil, err
	}
	var upper model.MacroRiskRelease
	if tx.Where("observation_id=?", input.ObservationID).Take(&upper).Error != nil || upper.Metric != model.PolicyUpperMetric || upper.FirstSeenAt.After(input.EvaluatedAt) || upper.ReceivedAt.After(input.EvaluatedAt) {
		return nil, model.ErrUSRiskEventInput
	}
	decision, err := model.ReadPolicyDecision(upper)
	if err != nil {
		return nil, model.ErrUSRiskEventInput
	}
	if input.EvaluatedAt.Before(upper.ScheduledAt) || input.EvaluatedAt.Sub(upper.ScheduledAt) > 24*time.Hour {
		return nil, nil // Old statements initialize facts without broadcasting archives.
	}
	var latest, lower model.MacroRiskRelease
	query := tx.Where("metric=? AND source=? AND scheduled_at=? AND first_seen_at<=? AND received_at<=?", model.PolicyUpperMetric, upper.Source, upper.ScheduledAt, input.EvaluatedAt, input.EvaluatedAt)
	if err := query.Order("first_seen_at DESC, received_at DESC").Take(&latest).Error; err != nil {
		return nil, err
	}
	if latest.ObservationID != upper.ObservationID {
		return nil, nil
	}
	err = tx.Where("metric=? AND source=? AND scheduled_at=? AND first_seen_at=? AND received_at<=?", model.PolicyLowerMetric, upper.Source, upper.ScheduledAt, upper.FirstSeenAt, input.EvaluatedAt).Order("received_at DESC").Take(&lower).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, nil // Worker waits for both available rows before submitting.
	}
	if err != nil {
		return nil, err
	}
	lowDecision, err := model.ReadPolicyDecision(lower)
	if err != nil || eventDigest(lowDecision) != eventDigest(decision) {
		return nil, model.ErrUSRiskEventInput
	}
	scope := "FOMC:" + upper.ScheduledAt.UTC().Format(time.RFC3339)
	kind, transition := "POLICY_RELEASE", "RELEASE"
	evidence := map[string]any{"metric": "FED_POLICY_TARGET_RANGE", "unit": "percent", "actual": upper.Actual,
		"target_lower_percent": decision.Lower, "target_upper_percent": decision.Upper,
		"announced_change_bp": decision.ChangeBP, "action": decision.Action, "source": upper.Source,
		"statement_url": decision.ProviderURL, "announced_at": upper.ScheduledAt,
		"first_seen_at": upper.FirstSeenAt, "source_received_at": upper.ReceivedAt,
		"lower_observation_id": lower.ObservationID, "upper_observation_id": upper.ObservationID}
	var previous model.USRiskEventNotice
	err = tx.Where("scope_key=? AND ruleset_version=? AND kind IN(?)", scope, input.RulesetVersion, []string{"POLICY_RELEASE", "POLICY_UPDATE"}).Order("received_at DESC").Take(&previous).Error
	if err == nil {
		var old struct {
			Lower  float64 `json:"target_lower_percent"`
			Upper  float64 `json:"target_upper_percent"`
			Change float64 `json:"announced_change_bp"`
			Action string  `json:"action"`
		}
		if json.Unmarshal(previous.Evidence, &old) != nil {
			return nil, model.ErrUSRiskEventInput
		}
		if old.Lower == *decision.Lower && old.Upper == *decision.Upper && old.Change == *decision.ChangeBP && old.Action == decision.Action {
			return nil, nil
		}
		kind, transition = "POLICY_UPDATE", "UPDATE"
		evidence["previous_target_lower_percent"], evidence["previous_target_upper_percent"] = old.Lower, old.Upper
	} else if !errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, err
	}
	encoded, _ := json.Marshal(evidence)
	ny, _ := time.LoadLocation("America/New_York")
	event := &model.USRiskEventNotice{Kind: kind, ScopeKey: scope, Asset: "FOMC", Metric: "FED_POLICY_TARGET_RANGE",
		Level: 0, Transition: transition, SourceSession: upper.ScheduledAt.In(ny).Format("2006-01-02"),
		SourceAt: &upper.ScheduledAt, ScheduledAt: &upper.ScheduledAt, ReleaseObservationID: &upper.ObservationID,
		EvaluatedAt: input.EvaluatedAt, Evidence: encoded}
	event.EventKey = eventDigest([]any{input.RulesetVersion, kind, scope, upper.ObservationID, lower.ObservationID})
	return event, nil
}

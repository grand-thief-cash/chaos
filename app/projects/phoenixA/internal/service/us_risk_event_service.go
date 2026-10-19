package service

import (
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"time"
)

func PrepareUSRiskEventInput(row *model.USRiskEventInput, now time.Time) error {
	versions := map[string]string{"INTRADAY": "R35_EVENT_FACTS_V1", "CPI_PREPARE": "R35_EVENT_FACTS_V1", "CPI_ACTUAL": "R35_EVENT_FACTS_V1",
		"MACRO_CHANGE": "MACRO_CHANGES_V1", "ECON_PREPARE": "MACRO_RELEASES_V1", "ECON_ACTUAL": "MACRO_RELEASES_V1", "POLICY_ACTUAL": "FED_POLICY_FACTS_V1"}
	version, ok := versions[row.Kind]
	if !ok {
		return NewValidationError("unknown US event kind")
	}
	if row.RulesetVersion != version || len(row.ObservationID) != 64 {
		return NewValidationError("event rule/source identity required")
	}
	if row.ConsensusObservationID != nil && ((row.Kind != "CPI_ACTUAL" && row.Kind != "ECON_ACTUAL") || len(*row.ConsensusObservationID) != 64) {
		return NewValidationError("consensus reference belongs to release actual facts")
	}
	if row.EvaluatedAt.IsZero() || row.EvaluatedAt.After(now) || now.Sub(row.EvaluatedAt) > 5*time.Minute {
		return NewValidationError("live event evaluation must use the current processing time")
	}
	row.EvaluatedAt = row.EvaluatedAt.UTC().Truncate(time.Microsecond)
	return nil
}

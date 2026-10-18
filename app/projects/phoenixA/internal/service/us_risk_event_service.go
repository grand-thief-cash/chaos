package service

import (
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"time"
)

func PrepareUSRiskEventInput(row *model.USRiskEventInput, now time.Time) error {
	if row.Kind != "INTRADAY" && row.Kind != "CPI_PREPARE" && row.Kind != "CPI_ACTUAL" {
		return NewValidationError("unknown US event kind")
	}
	if row.RulesetVersion != "R35_EVENT_FACTS_V1" || len(row.ObservationID) != 64 {
		return NewValidationError("event rule/source identity required")
	}
	if row.ConsensusObservationID != nil && (row.Kind != "CPI_ACTUAL" || len(*row.ConsensusObservationID) != 64) {
		return NewValidationError("consensus reference belongs to CPI actual facts")
	}
	if row.EvaluatedAt.IsZero() || row.EvaluatedAt.After(now) || now.Sub(row.EvaluatedAt) > 5*time.Minute {
		return NewValidationError("live event evaluation must use the current processing time")
	}
	row.EvaluatedAt = row.EvaluatedAt.UTC().Truncate(time.Microsecond)
	return nil
}

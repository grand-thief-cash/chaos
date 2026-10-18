package model

import (
	"encoding/json"
	"errors"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"time"
)

var ErrMacroReleaseCaptureConflict = errors.New("conflicting or out-of-order release capture")

type MacroRiskRelease struct {
	ObservationID         string               `json:"observation_id" gorm:"primaryKey"`
	EventKey              string               `json:"event_key"`
	Metric                string               `json:"metric"`
	Unit                  string               `json:"unit"`
	Source                bizConsts.SourceCode `json:"source"`
	ReferencePeriod       *string              `json:"reference_period"`
	ScheduledAt           time.Time            `json:"scheduled_at"`
	FirstSeenAt           time.Time            `json:"first_seen_at"`
	ReceivedAt            time.Time            `json:"received_at"`
	SourceActualUpdatedAt *time.Time           `json:"source_actual_updated_at"`
	Actual                *float64             `json:"actual"`
	Consensus             *float64             `json:"consensus"`
	Previous              *float64             `json:"previous"`
	CapturePhase          string               `json:"capture_phase"`
	SourceTitle           string               `json:"source_title"`
	ContentHash           string               `json:"content_hash"`
	RawPayload            json.RawMessage      `json:"raw_payload" gorm:"type:jsonb"`
}

func (MacroRiskRelease) TableName() string { return "ods.macro_risk_release" }

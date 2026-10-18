package model

import (
	"encoding/json"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"time"
)

type MacroRiskObservation struct {
	ObservationID string               `json:"observation_id" gorm:"primaryKey"`
	SeriesCode    string               `json:"series_code"`
	Source        bizConsts.SourceCode `json:"source"`
	ObservedAt    time.Time            `json:"observed_at"`
	ReceivedAt    time.Time            `json:"received_at"`
	Value         float64              `json:"value"`
	Unit          string               `json:"unit"`
	Frequency     string               `json:"frequency"`
	Metadata      json.RawMessage      `json:"metadata" gorm:"type:jsonb"`
}

func (MacroRiskObservation) TableName() string { return "ods.macro_risk_observation" }

type MacroRiskSnapshot struct {
	SnapshotID     string          `json:"snapshot_id" gorm:"primaryKey"`
	EvaluatedAt    time.Time       `json:"evaluated_at"`
	RulesetVersion string          `json:"ruleset_version"`
	Payload        json.RawMessage `json:"payload" gorm:"type:jsonb"`
}

func (MacroRiskSnapshot) TableName() string { return "dwd.macro_risk_snapshot" }

type MacroRiskAlert struct {
	AlertID    string          `json:"alert_id" gorm:"primaryKey"`
	SnapshotID string          `json:"snapshot_id"`
	CreatedAt  time.Time       `json:"created_at"`
	FactorCode string          `json:"factor_code"`
	EventType  string          `json:"event_type"`
	Severity   string          `json:"severity"`
	Evidence   json.RawMessage `json:"evidence" gorm:"type:jsonb"`
}

func (MacroRiskAlert) TableName() string { return "dwd.macro_risk_alert" }

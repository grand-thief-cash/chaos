package model

import (
	"encoding/json"
	"errors"
	"time"
)

var ErrUSRiskEventInput = errors.New("invalid or unavailable US event input")

type USRiskEventInput struct {
	Kind                   string    `json:"kind"`
	ObservationID          string    `json:"observation_id"`
	ConsensusObservationID *string   `json:"consensus_observation_id"`
	EvaluatedAt            time.Time `json:"evaluated_at"`
	RulesetVersion         string    `json:"ruleset_version"`
}
type USRiskEventNotice struct {
	NoticeID               string          `json:"notice_id" gorm:"primaryKey"`
	EventKey               string          `json:"event_key"`
	ScopeKey               string          `json:"scope_key"`
	RulesetVersion         string          `json:"ruleset_version"`
	Kind                   string          `json:"kind"`
	Asset                  string          `json:"asset"`
	Metric                 string          `json:"metric"`
	Level                  int             `json:"level"`
	Transition             string          `json:"transition"`
	SourceSession          string          `json:"source_session"`
	SourceAt               *time.Time      `json:"source_at"`
	ScheduledAt            *time.Time      `json:"scheduled_at"`
	InputObservationID     *string         `json:"input_observation_id"`
	ReleaseObservationID   *string         `json:"release_observation_id"`
	ConsensusObservationID *string         `json:"consensus_observation_id"`
	ReferenceStateID       *string         `json:"reference_state_id"`
	EvaluatedAt            time.Time       `json:"evaluated_at"`
	ReceivedAt             time.Time       `json:"received_at"`
	Evidence               json.RawMessage `json:"evidence" gorm:"type:jsonb"`
}

func (USRiskEventNotice) TableName() string { return "dwd.us_risk_event_notice" }

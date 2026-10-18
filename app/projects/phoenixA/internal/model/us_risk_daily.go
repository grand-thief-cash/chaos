package model

import (
	"encoding/json"
	"errors"
	"time"
)

var ErrUSRiskStateConflict = errors.New("US daily state changed; reload or explicitly replay revised inputs")
var ErrUSRiskDailyInput = errors.New("state input must be an available daily cash-index close")

type USRiskDailyState struct {
	StateID       string          `json:"state_id" gorm:"primaryKey"`
	ParentStateID *string         `json:"parent_state_id"`
	Asset         string          `json:"asset"`
	RuleVersion   string          `json:"rule_version"`
	SourceSession string          `json:"source_session"`
	ObservationID string          `json:"observation_id"`
	EvaluatedAt   time.Time       `json:"evaluated_at"`
	ReceivedAt    time.Time       `json:"received_at"`
	Bootstrap     bool            `json:"bootstrap"`
	Payload       json.RawMessage `json:"payload" gorm:"type:jsonb"`
}

func (USRiskDailyState) TableName() string { return "dwd.us_risk_daily_state" }

type USRiskNotice struct {
	NoticeID      string          `json:"notice_id" gorm:"primaryKey"`
	EventKey      string          `json:"event_key"`
	StateID       string          `json:"state_id"`
	Asset         string          `json:"asset"`
	RuleVersion   string          `json:"rule_version"`
	SourceSession string          `json:"source_session"`
	Transition    string          `json:"transition"`
	ReceivedAt    time.Time       `json:"received_at"`
	Evidence      json.RawMessage `json:"evidence" gorm:"type:jsonb"`
}

func (USRiskNotice) TableName() string { return "dwd.us_risk_notice" }

type USRiskDailyWrite struct {
	State  USRiskDailyState `json:"state"`
	Events []USRiskNotice   `json:"events"`
}

package model

import (
	"encoding/json"
	"errors"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"time"
)

var ErrUSRiskCaptureConflict = errors.New("conflicting or out-of-order US risk capture")

type USRiskObservation struct {
	ObservationID        string               `json:"observation_id" gorm:"primaryKey"`
	StreamKey            string               `json:"stream_key"`
	Metric               string               `json:"metric"`
	Source               bizConsts.SourceCode `json:"source"`
	ProviderIdentity     string               `json:"provider_identity"`
	Frequency            string               `json:"frequency"`
	ObservationDate      string               `json:"observation_date"`
	SourceAt             *time.Time           `json:"source_at"`
	FirstSeenAt          time.Time            `json:"first_seen_at"`
	ReceivedAt           time.Time            `json:"received_at"`
	Value                float64              `json:"value"`
	Unit                 string               `json:"unit"`
	BaselineValue        *float64             `json:"baseline_value"`
	BaselineKind         string               `json:"baseline_kind"`
	BaselineDate         *string              `json:"baseline_date"`
	PublishedDayChangePP *float64             `json:"published_day_change_pp"`
	SourceTitle          string               `json:"source_title"`
	ContentHash          string               `json:"content_hash"`
	RawPayload           json.RawMessage      `json:"raw_payload" gorm:"type:jsonb"`
}

func (USRiskObservation) TableName() string { return "ods.us_risk_observation" }

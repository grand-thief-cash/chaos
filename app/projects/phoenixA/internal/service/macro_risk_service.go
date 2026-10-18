package service

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"math"
	"time"
)

var macroRiskUnits = map[string]string{
	"BRENT_QUOTE": "usd_per_barrel", "BRENT_DAILY": "usd_per_barrel",
	"US10Y_QUOTE": "percent", "US10Y_DAILY": "percent",
	"CPI_HEADLINE_SA": "index", "CPI_CORE_SA": "index", "CPI_HEADLINE_NSA": "index", "CPI_CORE_NSA": "index",
}

func PrepareMacroRiskObservation(row *model.MacroRiskObservation, now time.Time) error {
	unit, ok := macroRiskUnits[row.SeriesCode]
	if !ok || row.Unit != unit {
		return NewValidationError("unknown series or incorrect unit")
	}
	if row.Source != "eastmoney" && row.Source != "fred" {
		return NewValidationError("unsupported macro risk source")
	}
	if math.IsNaN(row.Value) || math.IsInf(row.Value, 0) || row.Value <= 0 {
		return NewValidationError("value must be positive and finite")
	}
	if row.ObservedAt.IsZero() || row.ObservedAt.After(now.Add(5*time.Minute)) {
		return NewValidationError("invalid observation time")
	}
	if row.Frequency != "quote" && row.Frequency != "daily" && row.Frequency != "monthly" {
		return NewValidationError("invalid frequency")
	}
	if len(row.Metadata) == 0 {
		row.Metadata = json.RawMessage(`{}`)
	}
	var meta map[string]any
	if json.Unmarshal(row.Metadata, &meta) != nil || meta == nil {
		return NewValidationError("metadata must be an object")
	}
	canonical, err := json.Marshal(meta)
	if err != nil {
		return err
	}
	row.Metadata = canonical
	row.ReceivedAt = now.UTC()
	raw, err := json.Marshal([]any{row.SeriesCode, row.Source, row.ObservedAt.UTC().Format(time.RFC3339Nano), row.Value, row.Unit, row.Frequency, meta})
	if err != nil {
		return err
	}
	sum := sha256.Sum256(raw)
	row.ObservationID = hex.EncodeToString(sum[:])
	return nil
}
func ValidateMacroRiskSnapshot(row *model.MacroRiskSnapshot, now time.Time) error {
	var body struct {
		Factors []struct {
			Code  string `json:"code"`
			Level string `json:"level"`
		} `json:"factors"`
	}
	if len(row.SnapshotID) != 64 || row.RulesetVersion == "" || row.EvaluatedAt.IsZero() || row.EvaluatedAt.After(now.Add(5*time.Minute)) {
		return NewValidationError("invalid snapshot identity or time")
	}
	if _, err := hex.DecodeString(row.SnapshotID); err != nil {
		return NewValidationError("invalid snapshot hash")
	}
	if err := json.Unmarshal(row.Payload, &body); err != nil || len(body.Factors) != 3 {
		return NewValidationError("three macro factors are required")
	}
	seen := map[string]bool{}
	for _, f := range body.Factors {
		if (f.Code != "BRENT" && f.Code != "US10Y" && f.Code != "CPI") || seen[f.Code] {
			return NewValidationError("invalid or repeated factor")
		}
		seen[f.Code] = true
		if f.Level != "NORMAL" && f.Level != "WATCH" && f.Level != "ELEVATED" && f.Level != "HIGH" && f.Level != "UNKNOWN" {
			return NewValidationError("invalid factor level")
		}
	}
	return nil
}

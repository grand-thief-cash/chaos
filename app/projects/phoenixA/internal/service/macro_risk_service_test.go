package service

import (
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"math"
	"testing"
	"time"
)

func TestMacroRiskObservationReplayKeepsIdentity(t *testing.T) {
	now := time.Now().UTC()
	row := model.MacroRiskObservation{SeriesCode: "US10Y_QUOTE", Source: "eastmoney", ObservedAt: now.Add(-time.Minute), Value: 5.0811, Unit: "percent", Frequency: "quote", Metadata: json.RawMessage(`{"instrument":"US10Y"}`)}
	if err := PrepareMacroRiskObservation(&row, now); err != nil {
		t.Fatal(err)
	}
	id := row.ObservationID
	if err := PrepareMacroRiskObservation(&row, now.Add(time.Minute)); err != nil {
		t.Fatal(err)
	}
	if id != row.ObservationID {
		t.Fatal("retrieval time changed the immutable identity")
	}
}
func TestMacroRiskObservationRejectsInvalidValueAndTime(t *testing.T) {
	now := time.Now().UTC()
	for _, v := range []float64{math.NaN(), math.Inf(1), 0, -1} {
		row := model.MacroRiskObservation{SeriesCode: "US10Y_QUOTE", Source: "eastmoney", ObservedAt: now, Value: v, Unit: "percent", Frequency: "quote"}
		if PrepareMacroRiskObservation(&row, now) == nil {
			t.Fatalf("accepted %v", v)
		}
	}
	row := model.MacroRiskObservation{SeriesCode: "US10Y_QUOTE", Source: "eastmoney", ObservedAt: now.Add(time.Hour), Value: 5, Unit: "percent", Frequency: "quote"}
	if PrepareMacroRiskObservation(&row, now) == nil {
		t.Fatal("accepted a future quote")
	}
}
func TestMacroSnapshotRejectsDuplicateFactor(t *testing.T) {
	row := model.MacroRiskSnapshot{SnapshotID: "0000000000000000000000000000000000000000000000000000000000000000", EvaluatedAt: time.Now(), RulesetVersion: "v1", Payload: json.RawMessage(`{"factors":[{"code":"CPI","level":"NORMAL"},{"code":"CPI","level":"NORMAL"},{"code":"US10Y","level":"WATCH"}]}`)}
	if ValidateMacroRiskSnapshot(&row, time.Now()) == nil {
		t.Fatal("duplicate factor accepted")
	}
}

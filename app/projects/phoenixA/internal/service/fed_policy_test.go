package service

import (
	"encoding/json"
	"fmt"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"strings"
	"testing"
	"time"
)

func policyFixture(t *testing.T, metric string) model.MacroRiskRelease {
	t.Helper()
	stamp := time.Date(2026, 9, 16, 18, 0, 0, 0, time.UTC)
	actual, previous := 4., 3.75
	if metric == model.PolicyLowerMetric {
		actual, previous = 3.75, 3.5
	}
	raw, _ := json.Marshal(map[string]any{"source_row": map[string]any{
		"target_lower_percent": 3.75, "target_upper_percent": 4., "announced_change_bp": 25., "action": "HIKE",
		"announced_at": stamp.Format(time.RFC3339), "provider_url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm"}})
	return model.MacroRiskRelease{Metric: metric, Source: "federalreserve", Unit: "percent", ScheduledAt: stamp,
		SourceActualUpdatedAt: &stamp, FirstSeenAt: stamp.Add(time.Second), Actual: &actual, Previous: &previous, RawPayload: raw}
}

func TestOfficialPolicyBoundsUsePercentAndStableSource22(t *testing.T) {
	for _, metric := range []string{model.PolicyLowerMetric, model.PolicyUpperMetric} {
		row := policyFixture(t, metric)
		if err := PrepareMacroRiskRelease(&row, time.Now()); err != nil {
			t.Fatal(err)
		}
		id, err := row.Source.ID()
		if err != nil || id != consts.SourceID(22) || len(row.ObservationID) != 64 {
			t.Fatal(row, id, err)
		}
		var code consts.SourceCode
		if err := code.Scan(int64(22)); err != nil || code != "federalreserve" {
			t.Fatal(code, err)
		}
	}
}

func TestPolicySemanticHashIgnoresTransportButRetainsCompanionBoundCorrections(t *testing.T) {
	row := policyFixture(t, model.PolicyUpperMetric)
	if err := PrepareMacroRiskRelease(&row, time.Now()); err != nil {
		t.Fatal(err)
	}
	original := row.ContentHash
	var raw map[string]any
	json.Unmarshal(row.RawPayload, &raw)
	raw["response_sha256"] = "cosmetic-page-or-header-change"
	fact := raw["source_row"].(map[string]any)
	fact["announced_at"] = "2026-09-17T02:00:00+08:00"
	row.RawPayload, _ = json.Marshal(raw)
	row.FirstSeenAt = row.FirstSeenAt.Add(time.Second)
	if err := PrepareMacroRiskRelease(&row, time.Now()); err != nil || row.ContentHash != original {
		t.Fatal("transport/timezone produced a new fact", err)
	}
	fact["target_lower_percent"] = 3.5
	row.RawPayload, _ = json.Marshal(raw)
	if err := PrepareMacroRiskRelease(&row, time.Now()); err != nil || row.ContentHash == original {
		t.Fatal("lower-bound-only change was lost", err)
	}
}

func TestInvalidPolicySourceClockBoundsAndInventedConsensusAreRejected(t *testing.T) {
	for _, test := range []string{"wrong-source", "wrong-unit", "missing-clock", "wrong-actual", "consensus", "reference-month", "mismatch-previous", "wrong-source-time"} {
		t.Run(test, func(t *testing.T) {
			row := policyFixture(t, model.PolicyUpperMetric)
			value := 2.
			switch test {
			case "wrong-source":
				row.Source = "fred"
			case "wrong-unit":
				row.Unit = "bp"
			case "missing-clock":
				row.SourceActualUpdatedAt = nil
			case "wrong-actual":
				row.Actual = &value
			case "consensus":
				row.Consensus = &value
			case "reference-month":
				month := "2026-09"
				row.ReferencePeriod = &month
			case "mismatch-previous":
				row.Previous = &value
			case "wrong-source-time":
				stamp := row.ScheduledAt.Add(time.Hour)
				row.SourceActualUpdatedAt = &stamp
			}
			if err := PrepareMacroRiskRelease(&row, time.Now()); err == nil {
				t.Fatal("invalid policy accepted", test)
			}
		})
	}
}

func TestPolicyEventRuleIsIndependentOfEquityPressureAndHasNoConsensusInput(t *testing.T) {
	now := time.Now().UTC()
	row := model.USRiskEventInput{Kind: "POLICY_ACTUAL", RulesetVersion: "FED_POLICY_FACTS_V1", ObservationID: strings.Repeat("a", 64), EvaluatedAt: now}
	if err := PrepareUSRiskEventInput(&row, now); err != nil {
		t.Fatal(err)
	}
	consensus := fmt.Sprintf("%064d", 1)
	row.ConsensusObservationID = &consensus
	if err := PrepareUSRiskEventInput(&row, now); err == nil {
		t.Fatal("unsupported forecast attached to official decision")
	}
}

package service

import (
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"strings"
	"testing"
	"time"
)

func TestEmploymentReleaseMetricUnitAndZeroNegativeFacts(t *testing.T) {
	now := time.Now().UTC().Truncate(time.Second)
	zero := 0.
	negative := -29.
	for _, actual := range []*float64{&zero, &negative} {
		row := model.MacroRiskRelease{Metric: "NFP_PAYROLL_CHANGE_SA", Source: "baidu", ScheduledAt: now, Actual: actual}
		if err := PrepareMacroRiskRelease(&row, now); err != nil || row.Unit != "thousand_persons" {
			t.Fatal(row, err)
		}
		row.Unit = "percent"
		if err := PrepareMacroRiskRelease(&row, now); err == nil {
			t.Fatal("payroll accepted as percent")
		}
	}
	row := model.MacroRiskRelease{Metric: "UNEMPLOYMENT_RATE_SA", Source: "baidu", ScheduledAt: now, Actual: &zero}
	if err := PrepareMacroRiskRelease(&row, now); err != nil || row.Unit != "percent" {
		t.Fatal(row, err)
	}
}

func TestMacroAndEmploymentEventRuleContracts(t *testing.T) {
	now := time.Now().UTC()
	id := strings.Repeat("a", 64)
	for kind, version := range map[string]string{"MACRO_CHANGE": "MACRO_CHANGES_V1", "ECON_PREPARE": "MACRO_RELEASES_V1", "ECON_ACTUAL": "MACRO_RELEASES_V1"} {
		row := model.USRiskEventInput{Kind: kind, RulesetVersion: version, ObservationID: id, EvaluatedAt: now}
		if err := PrepareUSRiskEventInput(&row, now); err != nil {
			t.Fatal(kind, err)
		}
		row.RulesetVersion = "R35_EVENT_FACTS_V1"
		if err := PrepareUSRiskEventInput(&row, now); err == nil {
			t.Fatal("wrong rule", kind)
		}
	}
}

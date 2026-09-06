package service

import (
	"testing"

	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
)

func float64Ptr(value float64) *float64 { return &value }

func TestValidateZhAMarketBreadthQuery(t *testing.T) {
	valid := []struct {
		asOf     string
		lookback int
	}{{"", 120}, {"2026-09-04", 1}, {"2024-02-29", 500}}
	for _, tc := range valid {
		if err := ValidateZhAMarketBreadthQuery(tc.asOf, tc.lookback); err != nil {
			t.Fatalf("expected valid query %+v, got %v", tc, err)
		}
	}
	invalid := []struct {
		asOf     string
		lookback int
	}{{"20260904", 120}, {"2026-02-30", 120}, {"", 0}, {"", 501}}
	for _, tc := range invalid {
		if err := ValidateZhAMarketBreadthQuery(tc.asOf, tc.lookback); err == nil {
			t.Fatalf("expected invalid query %+v", tc)
		}
	}
}

func TestClassifyZhAMarketBreadthQuality(t *testing.T) {
	row := &model.ZhAMarketBreadthRow{
		EligibleSecurityCount:       5000,
		ObservedSecurityCount:       4800,
		MA20ObservationCount:        4700,
		MA60ObservationCount:        4500,
		CorrelationObservationCount: 4400,
		CoverageRatio:               float64Ptr(0.96),
		MeanMarketCorrelation20D:    float64Ptr(0.42),
	}
	ClassifyZhAMarketBreadthQuality(row)
	if row.QualityStatus != "VALID" || len(row.QualityWarnings) != 0 {
		t.Fatalf("expected VALID, got status=%s warnings=%v", row.QualityStatus, row.QualityWarnings)
	}

	row.CoverageRatio = float64Ptr(0.50)
	row.MA60ObservationCount = 100
	ClassifyZhAMarketBreadthQuality(row)
	if row.QualityStatus != "DEGRADED" {
		t.Fatalf("expected DEGRADED, got %s", row.QualityStatus)
	}
	if len(row.QualityWarnings) < 2 {
		t.Fatalf("expected coverage warnings, got %v", row.QualityWarnings)
	}

	empty := &model.ZhAMarketBreadthRow{}
	ClassifyZhAMarketBreadthQuality(empty)
	if empty.QualityStatus != "UNKNOWN" {
		t.Fatalf("expected UNKNOWN, got %s", empty.QualityStatus)
	}
}

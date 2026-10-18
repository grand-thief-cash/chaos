package model

import (
	"math"
	"testing"
)

func TestMacroDayMovementUsesPhysicalUnitsAndBothDirections(t *testing.T) {
	cases := []struct {
		metric, unit string
		value, prior float64
		change       float64
		level        int
		direction    string
	}{
		{"US10Y", "percent", 4.1, 4, 10, 1, "UP"},
		{"US2Y", "percent", -.1, 0, -10, 1, "DOWN"},
		{"US30Y", "percent", 4, 4.2, -20, 2, "DOWN"},
		{"BRENT", "usd_per_barrel", 103, 100, 3, 1, "UP"},
		{"BRENT", "usd_per_barrel", 95, 100, -5, 2, "DOWN"},
		{"DXY", "index_points", 101.5, 100, 1.5, 2, "UP"},
	}
	for _, c := range cases {
		prior := c.prior
		got, ok := MacroDayMovement(USRiskObservation{Metric: c.metric, Unit: c.unit, Value: c.value, BaselineValue: &prior})
		if !ok || math.Abs(got.Value-c.change) > 1e-9 || got.Level != c.level || got.Direction != c.direction {
			t.Fatalf("%s: %+v %v", c.metric, got, ok)
		}
	}
}

func TestMacroPublishedChangeDoesNotInventBaseline(t *testing.T) {
	pp := -.2
	got, ok := MacroDayMovement(USRiskObservation{Metric: "US10Y", Unit: "percent", Value: 4.8, PublishedDayChangePP: &pp})
	if !ok || got.Value != -20 || got.Level != 2 || got.BaselineKind != "published_day_change" {
		t.Fatal(got, ok)
	}
}

func TestMacroUnavailableMovementStaysUnavailable(t *testing.T) {
	zero := 0.
	nan := math.NaN()
	for _, r := range []USRiskObservation{
		{Metric: "US10Y", Unit: "percent", Value: 4},
		{Metric: "BRENT", Unit: "usd_per_barrel", Value: 100, BaselineValue: &zero},
		{Metric: "US10Y", Unit: "percent", Value: 4, PublishedDayChangePP: &nan},
		{Metric: "SPX", Unit: "index_points", Value: 100, BaselineValue: &zero},
	} {
		if m, ok := MacroDayMovement(r); ok {
			t.Fatal("invented available macro change", m)
		}
	}
}

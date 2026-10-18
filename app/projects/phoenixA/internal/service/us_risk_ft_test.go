package service

import (
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"math"
	"os"
	"testing"
	"time"
)

func ftYield() model.USRiskObservation {
	at := time.Date(2026, 10, 16, 21, 5, 0, 0, time.UTC)
	pp := -.017
	return model.USRiskObservation{Metric: "US10Y", Source: "ft", ProviderIdentity: "US10YT", Frequency: "quote", ObservationDate: "2026-10-16", SourceAt: &at, FirstSeenAt: at.Add(time.Hour), Value: 5.08, Unit: "percent", PublishedDayChangePP: &pp}
}

func TestFTPublishedChangeIdentityAndNilCompatibility(t *testing.T) {
	now := time.Date(2026, 10, 18, 12, 0, 0, 0, time.UTC)
	first := ftYield()
	if err := PrepareUSRiskObservation(&first, now); err != nil {
		t.Fatal(err)
	}
	second := ftYield()
	pp := -.018
	second.PublishedDayChangePP = &pp
	if err := PrepareUSRiskObservation(&second, now); err != nil {
		t.Fatal(err)
	}
	if first.StreamKey != second.StreamKey || first.ContentHash == second.ContentHash || first.ObservationID == second.ObservationID {
		t.Fatal("source day-change revision lost")
	}
	for _, value := range []float64{0, -.1, 5.08} {
		row := ftYield()
		row.Value = value
		row.PublishedDayChangePP = nil
		if err := PrepareUSRiskObservation(&row, now); err != nil {
			t.Fatal(err)
		}
		if row.BaselineValue != nil {
			t.Fatal("invented a precise prior close")
		}
	}
	blob, err := os.ReadFile("testdata/us_risk_legacy_quote.json")
	if err != nil {
		t.Fatal(err)
	}
	var legacy model.USRiskObservation
	if err = json.Unmarshal(blob, &legacy); err != nil {
		t.Fatal(err)
	}
	id, hash, stream := legacy.ObservationID, legacy.ContentHash, legacy.StreamKey
	if id == "" || hash == "" || stream == "" {
		t.Fatal("incomplete golden legacy observation")
	}
	if err = PrepareUSRiskObservation(&legacy, legacy.FirstSeenAt.Add(time.Hour)); err != nil {
		t.Fatal(err)
	}
	if legacy.ObservationID != id || legacy.ContentHash != hash || legacy.StreamKey != stream {
		t.Fatal("old persisted observation identity changed")
	}
}

func TestPublishedPPRequiresQuotedFiniteYield(t *testing.T) {
	now := time.Date(2026, 10, 18, 12, 0, 0, 0, time.UTC)
	for _, value := range []float64{math.NaN(), math.Inf(1), math.Inf(-1)} {
		row := ftYield()
		row.PublishedDayChangePP = &value
		if PrepareUSRiskObservation(&row, now) == nil {
			t.Fatal("accepted nonfinite day change")
		}
	}
	row := riskQuote()
	pp := .1
	row.PublishedDayChangePP = &pp
	if PrepareUSRiskObservation(&row, now) == nil {
		t.Fatal("equity accepted yield day-change field")
	}
	row = ftYield()
	row.Source = "fred"
	row.ProviderIdentity = "DGS10"
	row.Frequency = "daily"
	row.SourceAt = nil
	if PrepareUSRiskObservation(&row, now) == nil {
		t.Fatal("daily accepted quote day-change field")
	}
}

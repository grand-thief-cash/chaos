package service

import (
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"math"
	"testing"
	"time"
)

func riskQuote() model.USRiskObservation {
	at := time.Date(2026, 10, 16, 20, 0, 0, 0, time.UTC)
	prior := 100.
	return model.USRiskObservation{Metric: "SPX", Source: "tencent", ProviderIdentity: ".INX", Frequency: "quote", ObservationDate: "2026-10-16", SourceAt: &at,
		FirstSeenAt: at.Add(time.Minute), Value: 98, Unit: "index_points", BaselineValue: &prior, BaselineKind: "previous_close"}
}

func TestCFIDollarNativeUnitsBaselineAndNoDailyRelabelling(t *testing.T) {
	now := time.Date(2026, 10, 18, 21, 0, 0, 0, time.UTC)
	at := time.Date(2026, 10, 16, 20, 58, 46, 0, time.UTC)
	baseline := 102.
	row := model.USRiskObservation{Metric: "DXY", Source: "cfi", ProviderIdentity: "14007:UDI", Frequency: "quote", ObservationDate: "2026-10-16", SourceAt: &at, FirstSeenAt: now, Value: 101.78, Unit: "index_points", BaselineValue: &baseline, BaselineKind: "previous_close"}
	if err := PrepareUSRiskObservation(&row, now); err != nil {
		t.Fatal(err)
	}
	move, ok := model.MacroDayMovement(row)
	if !ok || move.Unit != "percent" || math.Abs(move.Value-(-.2156862745098)) > 1e-9 {
		t.Fatal(move)
	}
	priceOnly := row
	priceOnly.BaselineValue = nil
	priceOnly.BaselineKind = ""
	if err := PrepareUSRiskObservation(&priceOnly, now); err != nil {
		t.Fatal("actual price needs no fabricated change", err)
	}
	for name, change := range map[string]func(*model.USRiskObservation){
		"other-index": func(r *model.USRiskObservation) { r.ProviderIdentity = "DTWEXBGS" },
		"rate-unit":   func(r *model.USRiskObservation) { r.Unit = "percent" },
		"daily":       func(r *model.USRiskObservation) { r.Frequency = "daily"; r.SourceAt = nil },
	} {
		t.Run(name, func(t *testing.T) {
			bad := row
			change(&bad)
			if PrepareUSRiskObservation(&bad, now) == nil {
				t.Fatal("mislabeled CFI quote")
			}
		})
	}
}
func TestUSRiskSignedYieldsAndZeroAreValid(t *testing.T) {
	now := time.Date(2026, 10, 18, 4, 0, 0, 0, time.UTC)
	for _, value := range []float64{0, -.1, 4.74} {
		previous, day := 0., "2026-10-15"
		row := model.USRiskObservation{Metric: "US2Y", Source: "eastmoney", ProviderIdentity: "EMG00001306", Frequency: "daily", ObservationDate: "2026-10-16",
			Value: value, Unit: "percent", BaselineValue: &previous, BaselineKind: "previous_source_observation", BaselineDate: &day}
		if e := PrepareUSRiskObservation(&row, now); e != nil {
			t.Fatal(e)
		}
		if row.SourceAt != nil || row.Value != value {
			t.Fatal("changed a yield/date-precision fact")
		}
	}
}
func TestUSRiskIdentityUnitsAndClockValidation(t *testing.T) {
	now := time.Date(2026, 10, 18, 4, 0, 0, 0, time.UTC)
	cases := map[string]func(*model.USRiskObservation){
		"wrongETFunit": func(r *model.USRiskObservation) { r.Metric = "SOXX"; r.ProviderIdentity = "SOXX.OQ" },
		"fakecashSOX":  func(r *model.USRiskObservation) { r.Metric = "SOX"; r.ProviderIdentity = "SOXX.OQ" },
		"wrongsource":  func(r *model.USRiskObservation) { r.Source = "fred" },
		"wrongdate":    func(r *model.USRiskObservation) { r.ObservationDate = "2026-10-15" },
		"fakedailyclock": func(r *model.USRiskObservation) {
			r.Source = "fred"
			r.ProviderIdentity = "SP500"
			r.Frequency = "daily"
		},
		"futurecapture":     func(r *model.USRiskObservation) { r.FirstSeenAt = now.Add(time.Hour) },
		"nonsourcebaseline": func(r *model.USRiskObservation) { r.BaselineKind = "previous_settlement" },
		"nonfinite":         func(r *model.USRiskObservation) { r.Value = math.NaN() },
		"negativeprice":     func(r *model.USRiskObservation) { r.Value = -1 },
		"zeroequity":        func(r *model.USRiskObservation) { r.Value = 0 },
		"nonsensicaldate":   func(r *model.USRiskObservation) { r.ObservationDate = "2026-02-30" },
		"rawarray":          func(r *model.USRiskObservation) { r.RawPayload = json.RawMessage(`[]`) },
	}
	for name, change := range cases {
		t.Run(name, func(t *testing.T) {
			r := riskQuote()
			change(&r)
			if PrepareUSRiskObservation(&r, now) == nil {
				t.Fatal("accepted invalid instrument/capture")
			}
		})
	}
	good := riskQuote()
	good.Metric = "SOXX"
	good.ProviderIdentity = "SOXX.OQ"
	good.Unit = "usd_per_share"
	if e := PrepareUSRiskObservation(&good, now); e != nil {
		t.Fatal(e)
	}
	dxy := model.USRiskObservation{Metric: "DXY", Source: "fred", ProviderIdentity: "DTWEXBGS", Frequency: "daily", ObservationDate: "2026-10-16", Value: 101, Unit: "index_points"}
	if PrepareUSRiskObservation(&dxy, now) == nil {
		t.Fatal("renamed Fed broad dollar as DXY")
	}
}
func TestUSRiskVersionIdentityKeepsContentAndCaptureSeparate(t *testing.T) {
	now := time.Date(2026, 10, 18, 4, 0, 0, 0, time.UTC)
	first := riskQuote()
	if e := PrepareUSRiskObservation(&first, now); e != nil {
		t.Fatal(e)
	}
	again := first
	again.FirstSeenAt = again.FirstSeenAt.Add(time.Second)
	again.RawPayload = json.RawMessage(`{"cosmetic":"changed"}`)
	if e := PrepareUSRiskObservation(&again, now); e != nil {
		t.Fatal(e)
	}
	if first.ContentHash != again.ContentHash || first.StreamKey != again.StreamKey || first.ObservationID == again.ObservationID {
		t.Fatal("content/capture identity contract failed")
	}
	revised := again
	revised.Value = 97
	if e := PrepareUSRiskObservation(&revised, now); e != nil {
		t.Fatal(e)
	}
	if revised.StreamKey != first.StreamKey || revised.ContentHash == first.ContentHash {
		t.Fatal("revision became a different source tick")
	}
}

func TestHighYieldUsesItsOwnDailyPercentSeries(t *testing.T) {
	now := time.Date(2026, 10, 19, 20, 0, 0, 0, time.UTC)
	row := model.USRiskObservation{Metric: "HY_OAS", Source: "fred", ProviderIdentity: "BAMLH0A0HYM2", Frequency: "daily", ObservationDate: "2026-10-16", Value: 5.8, Unit: "percent"}
	if err := PrepareUSRiskObservation(&row, now); err != nil {
		t.Fatal(err)
	}
	for _, key := range []string{"identity", "unit", "frequency", "source"} {
		bad := row
		switch key {
		case "identity":
			bad.ProviderIdentity = "DGS10"
		case "unit":
			bad.Unit = "index_points"
		case "frequency":
			bad.Frequency = "quote"
		case "source":
			bad.Source = "cboe"
		}
		if PrepareUSRiskObservation(&bad, now) == nil {
			t.Fatal(key)
		}
	}
}

func TestETFCashCorrectionChangesIdentity(t *testing.T) {
	now := time.Now()
	row := model.USRiskObservation{Metric: "ETF_CLOSE", Source: "tiingo", ProviderIdentity: "SPY", Frequency: "daily", ObservationDate: "2025-09-12", Unit: "usd_per_share", Value: 100}
	if PrepareUSRiskObservation(&row, now) == nil {
		t.Fatal("missing actions")
	}
	row.RawPayload = json.RawMessage(`{"source_row":{"splitFactor":1,"divCash":0,"currency":"USD","price_type":"RAW_CLOSE"}}`)
	if err := PrepareUSRiskObservation(&row, now); err != nil {
		t.Fatal(err)
	}
	old := row
	row.RawPayload = json.RawMessage(`{"source_row":{"splitFactor":1,"divCash":1,"currency":"USD","price_type":"RAW_CLOSE"}}`)
	if err := PrepareUSRiskObservation(&row, now); err != nil || old.StreamKey != row.StreamKey || old.ContentHash == row.ContentHash {
		t.Fatal("lost dividend revision", err)
	}
	row.ProviderIdentity = "BAD"
	if PrepareUSRiskObservation(&row, now) == nil {
		t.Fatal("unknown ETF")
	}
}

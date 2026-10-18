package service

import (
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"math"
	"testing"
	"time"
)

func releaseTestNumber(v float64) *float64 { return &v }
func releaseTestCapture() model.MacroRiskRelease {
	t := time.Date(2026, 10, 14, 12, 30, 0, 0, time.UTC)
	period := "2026-09"
	return model.MacroRiskRelease{Metric: "CPI_CORE_MOM_SA", Source: "baidu", Unit: "percent",
		ScheduledAt: t, FirstSeenAt: t.Add(-time.Minute), ReferencePeriod: &period,
		Consensus: releaseTestNumber(.2), Previous: releaseTestNumber(-.4)}
}

func TestPrepareReleaseAllowsZeroNegativeAndMissing(t *testing.T) {
	r := releaseTestCapture()
	r.Actual = releaseTestNumber(0)
	if err := PrepareMacroRiskRelease(&r, r.ScheduledAt.Add(time.Hour)); err != nil {
		t.Fatal(err)
	}
	if r.Actual == nil || *r.Actual != 0 || *r.Previous != -.4 || r.CapturePhase != "PRE_RELEASE" {
		t.Fatal("lost valid zero/negative fact")
	}
	if value, err := r.Source.Value(); err != nil || value != int64(16) {
		t.Fatalf("source registry mismatch: %v %v", value, err)
	}
	r = releaseTestCapture()
	r.Source = "forexfactory"
	r.ReferencePeriod = nil
	if err := PrepareMacroRiskRelease(&r, r.ScheduledAt.Add(time.Hour)); err != nil || r.Actual != nil {
		t.Fatalf("invalid calendar observation: %v", err)
	}
}

func TestIndependentEconomicSourcesRetainEventAndSourceIdentities(t *testing.T) {
	for source, id := range map[string]int64{"eastmoney": 1, "fred": 11} {
		old := releaseTestCapture()
		r := releaseTestCapture()
		r.Source = consts.SourceCode(source)
		r.Actual = releaseTestNumber(0)
		now := r.ScheduledAt.Add(time.Hour)
		if err := PrepareMacroRiskRelease(&old, now); err != nil {
			t.Fatal(err)
		}
		if err := PrepareMacroRiskRelease(&r, now); err != nil {
			t.Fatal(err)
		}
		value, err := r.Source.Value()
		if err != nil || value != id || r.EventKey != old.EventKey || r.ContentHash == old.ContentHash || *r.Actual != 0 {
			t.Fatalf("source/event contract lost: %v %v %v", source, r, err)
		}
	}
}

func TestReleaseCanonicalIdentityNormalizesTimezonesAndIgnoresRawCosmetics(t *testing.T) {
	a := releaseTestCapture()
	b := releaseTestCapture()
	now := a.ScheduledAt.Add(time.Hour)
	b.ScheduledAt = b.ScheduledAt.In(time.FixedZone("CST", 8*3600))
	b.ObservationID = "caller supplied"
	b.RawPayload = json.RawMessage(`{"cosmetic":1}`)
	if err := PrepareMacroRiskRelease(&a, now); err != nil {
		t.Fatal(err)
	}
	if err := PrepareMacroRiskRelease(&b, now); err != nil {
		t.Fatal(err)
	}
	if a.EventKey != b.EventKey || a.ContentHash != b.ContentHash || a.ObservationID != b.ObservationID {
		t.Fatal("equivalent facts acquired different identity")
	}
	// This independently captured event key is from the Python R25 source audit.
	if a.EventKey != "24bbf3bb7fbe0b200b498c2d1d9d742594c0f8347ea20af6583e37459ab0a3f2" {
		t.Fatal("Python/Go event identity differs")
	}
}

func TestUnchangedPollHasSameContentButDifferentCaptureID(t *testing.T) {
	a := releaseTestCapture()
	b := releaseTestCapture()
	b.FirstSeenAt = b.FirstSeenAt.Add(20 * time.Second)
	_ = PrepareMacroRiskRelease(&a, a.ScheduledAt.Add(time.Hour))
	_ = PrepareMacroRiskRelease(&b, b.ScheduledAt.Add(time.Hour))
	if a.ContentHash != b.ContentHash || a.ObservationID == b.ObservationID {
		t.Fatal("capture/content identities conflated")
	}
}

func TestPrefilledZeroNeedsPostScheduleCapture(t *testing.T) {
	a := releaseTestCapture()
	a.Actual = releaseTestNumber(0)
	b := a
	b.FirstSeenAt = b.ScheduledAt.Add(time.Second)
	_ = PrepareMacroRiskRelease(&a, a.ScheduledAt.Add(time.Hour))
	_ = PrepareMacroRiskRelease(&b, b.ScheduledAt.Add(time.Hour))
	if a.ContentHash == b.ContentHash || b.CapturePhase != "POST_SCHEDULE" {
		t.Fatal("post-release confirmation was deduplicated")
	}
}

func TestReleaseValidationRejectsWrongFactsAndFutureCapture(t *testing.T) {
	cases := map[string]func(*model.MacroRiskRelease){
		"index units":         func(r *model.MacroRiskRelease) { r.Unit = "index" },
		"unknown metric":      func(r *model.MacroRiskRelease) { r.Metric = "CPI_HEADLINE_SA" },
		"nonfinite":           func(r *model.MacroRiskRelease) { r.Actual = releaseTestNumber(math.Inf(1)) },
		"calendar actual":     func(r *model.MacroRiskRelease) { r.Source = "forexfactory"; r.Actual = releaseTestNumber(.3) },
		"future capture":      func(r *model.MacroRiskRelease) { r.FirstSeenAt = r.ScheduledAt.Add(2 * time.Hour) },
		"fractional schedule": func(r *model.MacroRiskRelease) { r.ScheduledAt = r.ScheduledAt.Add(time.Nanosecond) },
	}
	for name, mutate := range cases {
		t.Run(name, func(t *testing.T) {
			r := releaseTestCapture()
			now := r.ScheduledAt.Add(time.Hour)
			mutate(&r)
			if PrepareMacroRiskRelease(&r, now) == nil {
				t.Fatal("invalid release accepted")
			}
		})
	}
}

func TestReleaseSeparatesCaptureFromServerReceipt(t *testing.T) {
	r := releaseTestCapture()
	now := r.ScheduledAt.Add(time.Hour)
	r.ReceivedAt = r.FirstSeenAt
	if err := PrepareMacroRiskRelease(&r, now); err != nil {
		t.Fatal(err)
	}
	if !r.ReceivedAt.Equal(now) || !r.FirstSeenAt.Before(r.ScheduledAt) || r.SourceActualUpdatedAt != nil {
		t.Fatal("receipt/publication clocks conflated")
	}
}

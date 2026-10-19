package model

import (
	"encoding/json"
	"errors"
	"math"
	"net/url"
	"time"
)

const PolicyLowerMetric = "FED_POLICY_TARGET_LOWER"
const PolicyUpperMetric = "FED_POLICY_TARGET_UPPER"

// PolicyDecision is the paired numerical fact from one official statement.
// Both release rows include this identity so a bound-only correction is saved.
type PolicyDecision struct {
	Lower       *float64   `json:"target_lower_percent"`
	Upper       *float64   `json:"target_upper_percent"`
	ChangeBP    *float64   `json:"announced_change_bp"`
	Action      string     `json:"action"`
	AnnouncedAt *time.Time `json:"announced_at"`
	ProviderURL string     `json:"provider_url"`
}

func IsPolicyMetric(metric string) bool {
	return metric == PolicyLowerMetric || metric == PolicyUpperMetric
}

func ReadPolicyDecision(row MacroRiskRelease) (PolicyDecision, error) {
	var raw struct {
		Decision PolicyDecision `json:"source_row"`
	}
	bad := errors.New("invalid official FOMC numerical decision")
	if json.Unmarshal(row.RawPayload, &raw) != nil {
		return raw.Decision, bad
	}
	d := raw.Decision
	if row.Source != "federalreserve" || !IsPolicyMetric(row.Metric) || row.Unit != "percent" || row.Actual == nil || row.Consensus != nil || row.ReferencePeriod != nil || row.SourceActualUpdatedAt == nil || !row.SourceActualUpdatedAt.Equal(row.ScheduledAt) {
		return d, bad
	}
	for _, value := range []*float64{d.Lower, d.Upper, d.ChangeBP, row.Actual} {
		if value == nil || math.IsNaN(*value) || math.IsInf(*value, 0) {
			return d, bad
		}
	}
	if *d.Lower >= *d.Upper || d.AnnouncedAt == nil || !d.AnnouncedAt.Equal(row.ScheduledAt) || row.FirstSeenAt.Before(row.ScheduledAt) {
		return d, bad
	}
	if (d.Action == "HIKE" && *d.ChangeBP <= 0) || (d.Action == "CUT" && *d.ChangeBP >= 0) || (d.Action == "HOLD" && *d.ChangeBP != 0) || (d.Action != "HIKE" && d.Action != "CUT" && d.Action != "HOLD") {
		return d, bad
	}
	bound := d.Upper
	if row.Metric == PolicyLowerMetric {
		bound = d.Lower
	}
	if *row.Actual != *bound || (row.Previous != nil && math.Abs(*row.Previous-(*bound-*d.ChangeBP/100)) > 1e-9) {
		return d, bad
	}
	u, err := url.Parse(d.ProviderURL)
	ny, zoneErr := time.LoadLocation("America/New_York")
	if err != nil || zoneErr != nil || u.Scheme != "https" || u.Host != "www.federalreserve.gov" || u.RawQuery != "" || u.Fragment != "" || u.Path != "/newsevents/pressreleases/monetary"+row.ScheduledAt.In(ny).Format("20060102")+"a.htm" {
		return d, bad
	}
	canonicalAt := d.AnnouncedAt.UTC()
	d.AnnouncedAt = &canonicalAt
	return d, nil
}

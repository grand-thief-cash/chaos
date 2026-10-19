package service

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"math"
	"strings"
	"time"
)

var cpiReleaseMetrics = map[string]bool{
	"CPI_HEADLINE_MOM_SA": true, "CPI_CORE_MOM_SA": true,
	"CPI_HEADLINE_YOY_NSA": true, "CPI_CORE_YOY_NSA": true,
}
var employmentReleaseUnits = map[string]string{"NFP_PAYROLL_CHANGE_SA": "thousand_persons", "UNEMPLOYMENT_RATE_SA": "percent"}

func releaseDigest(value []byte) string {
	x := sha256.Sum256(value)
	return hex.EncodeToString(x[:])
}

func PrepareMacroRiskRelease(row *model.MacroRiskRelease, now time.Time) error {
	expectedUnit, employment := employmentReleaseUnits[row.Metric]
	policy := model.IsPolicyMetric(row.Metric)
	if !cpiReleaseMetrics[row.Metric] && !employment && !policy {
		return NewValidationError("unknown economic release metric")
	}
	if !employment {
		expectedUnit = "percent"
	}
	if row.Source != "baidu" && row.Source != "forexfactory" && row.Source != "eastmoney" && row.Source != "fred" && !(policy && row.Source == "federalreserve") {
		return NewValidationError("unsupported release source")
	}
	if row.Unit == "" {
		row.Unit = expectedUnit
	}
	if row.Unit != expectedUnit {
		return NewValidationError("economic release unit differs from metric")
	}
	if row.ScheduledAt.IsZero() || row.ScheduledAt.Nanosecond() != 0 {
		return NewValidationError("planned release time must specify whole seconds")
	}
	row.ScheduledAt = row.ScheduledAt.UTC()
	if row.FirstSeenAt.IsZero() {
		row.FirstSeenAt = now
	}
	if row.FirstSeenAt.After(now.Add(5 * time.Minute)) {
		return NewValidationError("capture time is in the future")
	}
	row.FirstSeenAt = row.FirstSeenAt.UTC().Truncate(time.Microsecond)
	row.ReceivedAt = now.UTC().Truncate(time.Microsecond)
	if row.SourceActualUpdatedAt != nil {
		if row.SourceActualUpdatedAt.IsZero() || row.SourceActualUpdatedAt.After(now.Add(5*time.Minute)) {
			return NewValidationError("invalid source update time")
		}
		t := row.SourceActualUpdatedAt.UTC().Truncate(time.Microsecond)
		row.SourceActualUpdatedAt = &t
	}
	if row.ReferencePeriod != nil {
		p, err := time.Parse("2006-01", *row.ReferencePeriod)
		if err != nil || p.After(row.ScheduledAt) {
			return NewValidationError("invalid release reference month")
		}
	}
	for _, v := range []*float64{row.Actual, row.Consensus, row.Previous} {
		if v != nil && (math.IsNaN(*v) || math.IsInf(*v, 0)) {
			return NewValidationError("release percentage must be finite")
		}
		if v != nil && *v == 0 {
			*v = 0
		}
	}
	if row.Source == "forexfactory" && row.Actual != nil {
		return NewValidationError("weekly calendar export has no actual field")
	}
	if len(row.RawPayload) == 0 {
		row.RawPayload = json.RawMessage(`{}`)
	}
	var payload map[string]any
	if json.Unmarshal(row.RawPayload, &payload) != nil || payload == nil {
		return NewValidationError("raw payload must be an object")
	}
	row.RawPayload, _ = json.Marshal(payload)
	row.SourceTitle = strings.TrimSpace(row.SourceTitle)
	var policyFact model.PolicyDecision
	if policy {
		var err error
		policyFact, err = model.ReadPolicyDecision(*row)
		if err != nil {
			return NewValidationError("%s", err.Error())
		}
		if row.Previous == nil {
			value := *row.Actual - *policyFact.ChangeBP/100
			row.Previous = &value
		}
	}
	row.CapturePhase = "POST_SCHEDULE"
	if row.FirstSeenAt.Before(row.ScheduledAt) {
		row.CapturePhase = "PRE_RELEASE"
	}
	stamp := strings.TrimSuffix(row.ScheduledAt.Format(time.RFC3339Nano), "Z") + "+00:00"
	row.EventKey = releaseDigest([]byte(row.Metric + "|" + stamp))
	fields := []any{row.Metric, row.Source, row.Unit, stamp, row.ReferencePeriod,
		row.Actual, row.Consensus, row.Previous, row.SourceActualUpdatedAt, row.CapturePhase, row.SourceTitle}
	if policy {
		fields = append(fields, policyFact)
	}
	content, err := json.Marshal(fields)
	if err != nil {
		return err
	}
	// Receipt timestamps and cosmetic/raw-page changes do not create new facts.
	row.ContentHash = releaseDigest(content)
	row.ObservationID = releaseDigest([]byte(row.ContentHash + "|" + row.FirstSeenAt.Format(time.RFC3339Nano)))
	return nil
}

package service

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"math"
	"strings"
	"time"
	_ "time/tzdata"
)

var usRiskUnits = map[string]string{
	"ETF_CLOSE": "usd_per_share", "HY_OAS": "percent", "US2Y": "percent", "US10Y": "percent", "US30Y": "percent",
	"BRENT": "usd_per_barrel", "DXY": "index_points",
	"SPX": "index_points", "NDX": "index_points", "SOX": "index_points", "VIX": "index_points",
	"SPY": "usd_per_share", "QQQ": "usd_per_share", "SOXX": "usd_per_share",
}
var usRiskIdentities = map[string]string{
	"HY_OAS|fred|daily": "BAMLH0A0HYM2",
	"DXY|cfi|quote":     "14007:UDI",
	"US2Y|ft|quote":     "US2YT", "US10Y|ft|quote": "US10YT",
	"SPX|tencent|quote": ".INX", "NDX|tencent|quote": ".NDX",
	"SPY|tencent|quote": "SPY.AM", "QQQ|tencent|quote": "QQQ.OQ", "SOXX|tencent|quote": "SOXX.OQ",
	"SPX|fred|daily": "SP500", "NDX|fred|daily": "NASDAQ100", "SOX|fred|daily": "NASDAQSOX",
	"VIX|cboe|daily": "VIX", "VIX|fred|daily": "VIXCLS",
	"US2Y|fred|daily": "DGS2", "US10Y|fred|daily": "DGS10", "US30Y|fred|daily": "DGS30",
	"US2Y|eastmoney|daily": "EMG00001306", "US10Y|eastmoney|daily": "EMG00001310", "US30Y|eastmoney|daily": "EMG00001312",
	"US2Y|eastmoney|quote": "171.US2Y", "US10Y|eastmoney|quote": "171.US10Y", "US30Y|eastmoney|quote": "171.US30Y",
	"BRENT|eastmoney|quote": "112.B00Y", "DXY|eastmoney|quote": "100.UDI", "DXY|eastmoney|daily": "100.UDI",
}

func etfSymbol(symbol string) bool {
	switch symbol {
	case "SPY", "QQQ", "IWM", "RSP", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY":
		return true
	}
	return false
}

func IsUSRiskMetric(metric string) bool { _, ok := usRiskUnits[metric]; return ok }
func usRiskDigest(b []byte) string      { x := sha256.Sum256(b); return hex.EncodeToString(x[:]) }

func PrepareUSRiskObservation(row *model.USRiskObservation, now time.Time) error {
	unit, ok := usRiskUnits[row.Metric]
	if !ok || row.Unit != unit {
		return NewValidationError("unknown US risk metric or unit")
	}
	key := row.Metric + "|" + string(row.Source) + "|" + row.Frequency
	identity, ok := usRiskIdentities[key]
	if row.Metric == "ETF_CLOSE" {
		if row.Source != "tiingo" || row.Frequency != "daily" || !etfSymbol(row.ProviderIdentity) {
			return NewValidationError("unsupported ETF source or symbol")
		}
	} else if !ok || row.ProviderIdentity != identity {
		return NewValidationError("unsupported source, frequency or instrument identity")
	}
	yield := row.Metric == "US2Y" || row.Metric == "US10Y" || row.Metric == "US30Y"
	validValue := func(v float64) bool {
		return !math.IsNaN(v) && !math.IsInf(v, 0) && (yield || (row.Metric == "VIX" && v >= 0) || v > 0)
	}
	if !validValue(row.Value) {
		return NewValidationError("invalid US risk value")
	}
	if row.Value == 0 {
		row.Value = 0
	}
	day, err := time.Parse("2006-01-02", row.ObservationDate)
	if err != nil {
		return NewValidationError("invalid observation date")
	}
	if row.FirstSeenAt.IsZero() {
		row.FirstSeenAt = now
	}
	if row.FirstSeenAt.After(now.Add(5 * time.Minute)) {
		return NewValidationError("capture is in the future")
	}
	row.FirstSeenAt = row.FirstSeenAt.UTC().Truncate(time.Microsecond)
	row.ReceivedAt = now.UTC().Truncate(time.Microsecond)
	ny, err := time.LoadLocation("America/New_York")
	if err != nil {
		return err
	}
	if day.Format("2006-01-02") > row.FirstSeenAt.In(ny).Format("2006-01-02") {
		return NewValidationError("observation date is after capture date")
	}
	if row.Frequency == "quote" {
		if row.SourceAt == nil || row.SourceAt.IsZero() || row.SourceAt.After(row.FirstSeenAt.Add(5*time.Minute)) {
			return NewValidationError("quote needs a valid source timestamp")
		}
		stamp := row.SourceAt.UTC().Truncate(time.Microsecond)
		row.SourceAt = &stamp
		if stamp.In(ny).Format("2006-01-02") != row.ObservationDate {
			return NewValidationError("quote date must match its New York source date")
		}
	} else if row.SourceAt != nil {
		return NewValidationError("daily observation has date precision, not a fabricated update time")
	}
	if row.BaselineValue == nil {
		if row.BaselineKind != "" || row.BaselineDate != nil {
			return NewValidationError("baseline metadata requires a value")
		}
	} else {
		if !validValue(*row.BaselineValue) {
			return NewValidationError("invalid source baseline")
		}
		if row.BaselineKind != "previous_close" && row.BaselineKind != "previous_settlement" && row.BaselineKind != "previous_source_observation" {
			return NewValidationError("invalid baseline kind")
		}
		if row.BaselineKind == "previous_settlement" && row.Metric != "BRENT" {
			return NewValidationError("settlement baseline belongs to Brent future")
		}
		if row.BaselineDate != nil {
			before, e := time.Parse("2006-01-02", *row.BaselineDate)
			if e != nil || !before.Before(day) {
				return NewValidationError("baseline date must precede observation date")
			}
		}
		if row.BaselineKind == "previous_source_observation" && row.BaselineDate == nil {
			return NewValidationError("previous source observation needs its date")
		}
		if *row.BaselineValue == 0 {
			*row.BaselineValue = 0
		}
	}

	if row.PublishedDayChangePP != nil {
		value := *row.PublishedDayChangePP
		if !yield || row.Frequency != "quote" || math.IsNaN(value) || math.IsInf(value, 0) {
			return NewValidationError("published day change in percentage points requires a finite quoted yield")
		}
		if value == 0 {
			*row.PublishedDayChangePP = 0
		}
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
	stream, _ := json.Marshal([]any{row.Metric, row.Source, row.ProviderIdentity, row.Frequency, row.ObservationDate, row.SourceAt})
	row.StreamKey = usRiskDigest(stream)

	contentFields := []any{row.StreamKey, row.Value, row.Unit, row.BaselineValue, row.BaselineKind, row.BaselineDate}
	if row.Metric == "ETF_CLOSE" {
		// Corporate action corrections can arrive with an unchanged market close.
		raw, _ := payload["source_row"].(map[string]any)
		split, splitOK := raw["splitFactor"].(float64)
		cash, cashOK := raw["divCash"].(float64)
		if !splitOK || !cashOK || split <= 0 || cash < 0 || raw["currency"] != "USD" || raw["price_type"] != "RAW_CLOSE" {
			return NewValidationError("ETF close needs explicit split and distribution evidence")
		}
		contentFields = append(contentFields, split, cash)
	}
	// Keep every existing no-published-change observation's immutable identity.
	if row.PublishedDayChangePP != nil {
		contentFields = append(contentFields, map[string]float64{"published_day_change_pp": *row.PublishedDayChangePP})
	}
	content, _ := json.Marshal(contentFields)
	row.ContentHash = usRiskDigest(content)
	row.ObservationID = usRiskDigest([]byte(row.ContentHash + "|" + row.FirstSeenAt.Format(time.RFC3339Nano)))
	return nil
}

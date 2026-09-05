package service

import (
	"context"
	"errors"
	"testing"

	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
)

func TestOptionQVIXRejectsMissingCloseBeforeDAO(t *testing.T) {
	svc := &OptionMarketDataService{}
	err := svc.BatchUpsertOptionQVIX(context.Background(), []*model.OptionQVIXDaily{{
		Symbol: "300INDEX", TradeDate: "2026-09-04",
	}})
	var validationErr *ValidationError
	if !errors.As(err, &validationErr) {
		t.Fatalf("got %T %v, want ValidationError", err, err)
	}
}

func TestCFFEXIndexOptionRejectsInvalidIdentityBeforeDAO(t *testing.T) {
	svc := &OptionMarketDataService{}
	err := svc.BatchUpsertCFFEXIndexOptions(
		context.Background(),
		[]*model.CFFEXIndexOptionDaily{{
			ContractCode:  "IO2609-X-4000",
			TradeDate:     "2026-09-04",
			ProductCode:   "IO",
			ContractMonth: "202609",
			OptionType:    "X",
			StrikePrice:   4000,
			SourceFile:    "20260904_1.csv",
		}},
	)
	var validationErr *ValidationError
	if !errors.As(err, &validationErr) {
		t.Fatalf("got %T %v, want ValidationError", err, err)
	}
}

func TestOptionQVIXDefaultsProviderLineage(t *testing.T) {
	closeValue := 18.25
	row := &model.OptionQVIXDaily{
		Symbol: "300ETF", TradeDate: "2026-09-04", Close: &closeValue,
	}
	normalizeOptionQVIXLineage(row)
	if row.Source != "OPTBBS" || row.Methodology != "PROVIDER_OHLC" {
		t.Fatalf("unexpected lineage defaults: %+v", row)
	}
}

func TestOptionQVIXInvalidProviderOHLCBecomesTraceableCloseOnly(t *testing.T) {
	open, high, low, closeValue := 22.0, 21.0, 22.0, 21.5
	row := &model.OptionQVIXDaily{
		Symbol: "100ETF", TradeDate: "2026-04-22",
		Open: &open, High: &high, Low: &low, Close: &closeValue,
		Source: "OPTBBS", Methodology: "PROVIDER_OHLC",
	}
	normalizeOptionQVIXQuality(row)
	if row.Open != nil || row.High != nil || row.Low != nil {
		t.Fatalf("invalid provider extrema were retained: %+v", row)
	}
	if row.Close == nil || *row.Close != closeValue || row.Methodology != "PROVIDER_CLOSE_ONLY_INVALID_OHLC" {
		t.Fatalf("close-only lineage is incorrect: %+v", row)
	}
}

func TestOptionQVIXValidProviderOHLCStaysComplete(t *testing.T) {
	open, high, low, closeValue := 20.0, 22.0, 19.0, 21.0
	row := &model.OptionQVIXDaily{
		Symbol: "300ETF", TradeDate: "2026-09-04",
		Open: &open, High: &high, Low: &low, Close: &closeValue,
		Source: "OPTBBS", Methodology: "PROVIDER_OHLC",
	}
	normalizeOptionQVIXQuality(row)
	if row.Open == nil || row.High == nil || row.Low == nil {
		t.Fatalf("valid provider OHLC was degraded: %+v", row)
	}
	if row.Methodology != "PROVIDER_OHLC" {
		t.Fatalf("valid provider lineage changed: %+v", row)
	}
}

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

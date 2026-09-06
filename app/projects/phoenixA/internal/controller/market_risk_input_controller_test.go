package controller

import (
	"net/http/httptest"
	"testing"
)

func TestParseZhAMarketBreadthQuery(t *testing.T) {
	req := httptest.NewRequest("GET", "/api/v2/market-risk-inputs/zh-a/daily?as_of_date=2026-09-04&lookback_days=90", nil)
	asOf, lookback, err := parseZhAMarketBreadthQuery(req)
	if err != nil || asOf != "2026-09-04" || lookback != 90 {
		t.Fatalf("unexpected parse result as_of=%q lookback=%d err=%v", asOf, lookback, err)
	}

	defaultReq := httptest.NewRequest("GET", "/api/v2/market-risk-inputs/zh-a/daily", nil)
	_, lookback, err = parseZhAMarketBreadthQuery(defaultReq)
	if err != nil || lookback != 120 {
		t.Fatalf("expected default lookback 120, got %d err=%v", lookback, err)
	}
}

func TestParseZhAMarketBreadthQueryRejectsInvalidInput(t *testing.T) {
	for _, target := range []string{
		"/api/v2/market-risk-inputs/zh-a/daily?lookback_days=abc",
		"/api/v2/market-risk-inputs/zh-a/daily?lookback_days=0",
		"/api/v2/market-risk-inputs/zh-a/daily?as_of_date=20260904",
	} {
		req := httptest.NewRequest("GET", target, nil)
		if _, _, err := parseZhAMarketBreadthQuery(req); err == nil {
			t.Fatalf("expected validation error for %s", target)
		}
	}
}

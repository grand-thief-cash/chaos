package controller

import (
	"net/http/httptest"
	"reflect"
	"testing"
)

func TestDomainDateFilters(t *testing.T) {
	req := httptest.NewRequest(
		"GET",
		"/api/v2/macro-indicators/akshare?start_date=2026-01-01&end_date=2026-08-22&series_ids=1,12&security_ids=5,9",
		nil,
	)
	filters, err := domainDateFilters(req)
	if err != nil {
		t.Fatalf("filters: %v", err)
	}
	if filters.StartDate != "2026-01-01" || filters.EndDate != "2026-08-22" {
		t.Fatalf("unexpected dates: %#v", filters)
	}
	if !reflect.DeepEqual(filters.SeriesIDs, []int16{1, 12}) {
		t.Fatalf("series ids = %#v", filters.SeriesIDs)
	}
	if !reflect.DeepEqual(filters.SecurityIDs, []uint64{5, 9}) {
		t.Fatalf("security ids = %#v", filters.SecurityIDs)
	}
}

func TestParseSeriesIDsRejectsInvalidValues(t *testing.T) {
	for _, value := range []string{"", "0", "32768", "1,nope"} {
		if _, err := parseSeriesIDs(value); err == nil {
			t.Fatalf("expected error for %q", value)
		}
	}
}

func TestParseSeriesIDs(t *testing.T) {
	ids, err := parseSeriesIDs("1,2,12")
	if err != nil {
		t.Fatalf("parse: %v", err)
	}
	if !reflect.DeepEqual(ids, []int16{1, 2, 12}) {
		t.Fatalf("ids = %#v", ids)
	}
}

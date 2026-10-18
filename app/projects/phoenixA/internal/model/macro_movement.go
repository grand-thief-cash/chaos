package model

import "math"

type MacroMovement struct {
	Value        float64 `json:"change_value"`
	Unit         string  `json:"change_unit"`
	Low          float64 `json:"watch_band"`
	High         float64 `json:"large_band"`
	Direction    string  `json:"direction"`
	Level        int     `json:"level"`
	BaselineKind string  `json:"baseline_kind"`
}

// MacroDayMovement measures the source's own day/previous-observation change.
// Magnitude bands are observation rules, never equity direction predictions.
func MacroDayMovement(row USRiskObservation) (MacroMovement, bool) {
	result := MacroMovement{BaselineKind: row.BaselineKind}
	rate := row.Metric == "US2Y" || row.Metric == "US10Y" || row.Metric == "US30Y"
	if rate && row.Unit == "percent" {
		result.Unit = "bp"
		result.Low = 10
		result.High = 20
		if row.PublishedDayChangePP != nil {
			result.Value = *row.PublishedDayChangePP * 100
			result.BaselineKind = "published_day_change"
		} else if row.BaselineValue != nil {
			result.Value = (row.Value - *row.BaselineValue) * 100
		} else {
			return result, false
		}
	} else if (row.Metric == "BRENT" && row.Unit == "usd_per_barrel") || (row.Metric == "DXY" && row.Unit == "index_points") {
		if row.BaselineValue == nil || *row.BaselineValue <= 0 || row.Value <= 0 {
			return result, false
		}
		result.Value = (row.Value/(*row.BaselineValue) - 1) * 100
		result.Unit = "percent"
		if row.Metric == "BRENT" {
			result.Low = 3
			result.High = 5
		} else {
			result.Low = 1
			result.High = 1.5
		}
	} else {
		return result, false
	}
	if math.IsNaN(result.Value) || math.IsInf(result.Value, 0) {
		return result, false
	}
	if result.Value > 0 {
		result.Direction = "UP"
	} else if result.Value < 0 {
		result.Direction = "DOWN"
	} else {
		result.Direction = "UNCHANGED"
	}
	if math.Abs(result.Value)+1e-9 >= result.Low {
		result.Level = 1
	}
	if math.Abs(result.Value)+1e-9 >= result.High {
		result.Level = 2
	}
	return result, true
}

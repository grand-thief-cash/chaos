package model

// ZhAMarketBreadthRow is one trading-day, cross-sectional aggregation over the
// point-in-time Shanghai/Shenzhen A-share stock universe. Ratios use decimal
// form (0..1); returns also use decimal form rather than percent points.
type ZhAMarketBreadthRow struct {
	TradeDate                   string   `json:"trade_date"`
	EligibleSecurityCount       int64    `json:"eligible_security_count"`
	ObservedSecurityCount       int64    `json:"observed_security_count"`
	ReturnObservationCount      int64    `json:"return_observation_count"`
	MA20ObservationCount        int64    `json:"ma20_observation_count"`
	MA60ObservationCount        int64    `json:"ma60_observation_count"`
	HighLow20ObservationCount   int64    `gorm:"column:high_low_20_observation_count" json:"high_low_20_observation_count"`
	CoverageRatio               *float64 `json:"coverage_ratio"`
	AdvanceCount                int64    `json:"advance_count"`
	DeclineCount                int64    `json:"decline_count"`
	FlatCount                   int64    `json:"flat_count"`
	AdvanceRatio                *float64 `json:"advance_ratio"`
	AboveMA20Count              int64    `json:"above_ma20_count"`
	AboveMA20Ratio              *float64 `json:"above_ma20_ratio"`
	AboveMA60Count              int64    `json:"above_ma60_count"`
	AboveMA60Ratio              *float64 `json:"above_ma60_ratio"`
	NewHigh20Count              int64    `gorm:"column:new_high_20_count" json:"new_high_20_count"`
	NewHigh20Ratio              *float64 `gorm:"column:new_high_20_ratio" json:"new_high_20_ratio"`
	NewLow20Count               int64    `gorm:"column:new_low_20_count" json:"new_low_20_count"`
	NewLow20Ratio               *float64 `gorm:"column:new_low_20_ratio" json:"new_low_20_ratio"`
	TotalAmount                 *float64 `json:"total_amount"`
	MedianReturn                *float64 `json:"median_return"`
	ReturnDispersion            *float64 `json:"return_dispersion"`
	MeanMarketCorrelation20D    *float64 `gorm:"column:mean_market_correlation_20d" json:"mean_market_correlation_20d"`
	CorrelationObservationCount int64    `json:"correlation_observation_count"`
	QualityStatus               string   `json:"quality_status"`
	QualityWarnings             []string `gorm:"-" json:"quality_warnings"`
}

type ZhAMarketBreadthResponse struct {
	Market             string                 `json:"market"`
	AssetType          string                 `json:"asset_type"`
	Exchanges          []string               `json:"exchanges"`
	RequestedAsOfDate  string                 `json:"requested_as_of_date,omitempty"`
	AsOfDate           string                 `json:"as_of_date,omitempty"`
	LookbackDays       int                    `json:"lookback_days"`
	BreadthScope       string                 `json:"breadth_scope"`
	MethodologyVersion string                 `json:"methodology_version"`
	SourceTable        string                 `json:"source_table"`
	CorrelationMethod  string                 `json:"correlation_method"`
	Cached             bool                   `json:"cached"`
	CacheTTLSeconds    int                    `json:"cache_ttl_seconds"`
	Rows               []*ZhAMarketBreadthRow `json:"rows"`
}

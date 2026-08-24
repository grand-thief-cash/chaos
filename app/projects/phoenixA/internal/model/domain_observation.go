package model

import (
	"encoding/json"

	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
)

type DomainDateFilters struct {
	StartDate   string
	EndDate     string
	SecurityIDs []uint64
	SeriesIDs   []int16
	SpotIDs     []int16
	MetricCodes []string
}

type DataSourceRegistry struct {
	SourceID    int16  `gorm:"column:source_id;primaryKey" json:"source_id"`
	SourceCode  string `gorm:"column:source_code" json:"source_code"`
	DisplayName string `gorm:"column:display_name" json:"display_name"`
	Enabled     bool   `gorm:"column:enabled" json:"enabled"`
}

func (DataSourceRegistry) TableName() string {
	return "govern.data_source_registry"
}

type MacroSeriesRegistry struct {
	SeriesID    int16           `gorm:"column:series_id;primaryKey" json:"series_id"`
	SeriesCode  string          `gorm:"column:series_code" json:"series_code"`
	NameZH      string          `gorm:"column:name_zh" json:"name_zh"`
	Category    string          `gorm:"column:category" json:"category"`
	CountryCode string          `gorm:"column:country_code" json:"country_code"`
	TenorMonths *int16          `gorm:"column:tenor_months" json:"tenor_months,omitempty"`
	Unit        string          `gorm:"column:unit" json:"unit"`
	SourceField string          `gorm:"column:source_field" json:"source_field"`
	Enabled     bool            `gorm:"column:enabled" json:"enabled"`
	ExtraJSON   json.RawMessage `gorm:"column:extra_json;type:jsonb" json:"extra_json,omitempty"`
}

func (MacroSeriesRegistry) TableName() string {
	return "govern.macro_series_registry"
}

type MacroIndicatorDaily struct {
	SeriesID        int16                `gorm:"primaryKey;column:series_id" json:"series_id"`
	ObservationDate string               `gorm:"primaryKey;column:observation_date;type:date" json:"observation_date"`
	Source          bizConsts.SourceCode `gorm:"primaryKey;column:source;type:smallint" json:"source,omitempty"`
	Value           float64              `gorm:"column:value;type:numeric(30,10)" json:"value"`
	ExtraJSON       json.RawMessage      `gorm:"column:extra_json;type:jsonb" json:"extra_json,omitempty"`
}

func (MacroIndicatorDaily) TableName() string {
	return "ods.macro_indicator_daily"
}

type IndustrySeriesRegistry struct {
	SeriesID     int16           `gorm:"column:series_id;primaryKey" json:"series_id"`
	SeriesCode   string          `gorm:"column:series_code" json:"series_code"`
	IndustryCode string          `gorm:"column:industry_code" json:"industry_code"`
	NameZH       string          `gorm:"column:name_zh" json:"name_zh"`
	CountryCode  string          `gorm:"column:country_code" json:"country_code"`
	MetricType   string          `gorm:"column:metric_type" json:"metric_type"`
	Unit         string          `gorm:"column:unit" json:"unit"`
	Enabled      bool            `gorm:"column:enabled" json:"enabled"`
	ExtraJSON    json.RawMessage `gorm:"column:extra_json;type:jsonb" json:"extra_json,omitempty"`
}

func (IndustrySeriesRegistry) TableName() string {
	return "govern.industry_series_registry"
}

type IndustryIndicatorObservation struct {
	SeriesID        int16                `gorm:"primaryKey;column:series_id" json:"series_id"`
	ObservationDate string               `gorm:"primaryKey;column:observation_date;type:date" json:"observation_date"`
	Source          bizConsts.SourceCode `gorm:"primaryKey;column:source;type:smallint" json:"source,omitempty"`
	Value           float64              `gorm:"column:value;type:numeric(30,10)" json:"value"`
	ExtraJSON       json.RawMessage      `gorm:"column:extra_json;type:jsonb" json:"extra_json,omitempty"`
}

func (IndustryIndicatorObservation) TableName() string {
	return "ods.industry_indicator_observation"
}

type CommoditySpotRegistry struct {
	SpotID        int16           `gorm:"column:spot_id;primaryKey" json:"spot_id"`
	SpotCode      string          `gorm:"column:spot_code" json:"spot_code"`
	CommodityCode string          `gorm:"column:commodity_code" json:"commodity_code"`
	NameZH        string          `gorm:"column:name_zh" json:"name_zh"`
	MarketCode    string          `gorm:"column:market_code" json:"market_code"`
	Currency      string          `gorm:"column:currency" json:"currency"`
	Unit          string          `gorm:"column:unit" json:"unit"`
	Enabled       bool            `gorm:"column:enabled" json:"enabled"`
	ExtraJSON     json.RawMessage `gorm:"column:extra_json;type:jsonb" json:"extra_json,omitempty"`
}

func (CommoditySpotRegistry) TableName() string {
	return "govern.commodity_spot_registry"
}

type CommoditySpotDaily struct {
	SpotID    int16                `gorm:"primaryKey;column:spot_id" json:"spot_id"`
	QuoteDate string               `gorm:"primaryKey;column:quote_date;type:date" json:"quote_date"`
	Source    bizConsts.SourceCode `gorm:"primaryKey;column:source;type:smallint" json:"source,omitempty"`
	Price     float64              `gorm:"column:price;type:numeric(30,10)" json:"price"`
	ExtraJSON json.RawMessage      `gorm:"column:extra_json;type:jsonb" json:"extra_json,omitempty"`
}

func (CommoditySpotDaily) TableName() string {
	return "ods.commodity_spot_daily"
}

type SecurityValuationDaily struct {
	SecurityID     uint64               `gorm:"primaryKey;column:security_id" json:"security_id"`
	TradeDate      string               `gorm:"primaryKey;column:trade_date;type:date" json:"trade_date"`
	Source         bizConsts.SourceCode `gorm:"primaryKey;column:source;type:smallint" json:"source,omitempty"`
	Close          *float64             `gorm:"column:close" json:"close,omitempty"`
	PctChange      *float64             `gorm:"column:pct_change" json:"pct_change,omitempty"`
	MarketCap      *float64             `gorm:"column:market_cap" json:"market_cap,omitempty"`
	FloatMarketCap *float64             `gorm:"column:float_market_cap" json:"float_market_cap,omitempty"`
	TotalShares    *float64             `gorm:"column:total_shares" json:"total_shares,omitempty"`
	FloatShares    *float64             `gorm:"column:float_shares" json:"float_shares,omitempty"`
	PETTM          *float64             `gorm:"column:pe_ttm" json:"pe_ttm,omitempty"`
	PEStatic       *float64             `gorm:"column:pe_static" json:"pe_static,omitempty"`
	PB             *float64             `gorm:"column:pb" json:"pb,omitempty"`
	PEG            *float64             `gorm:"column:peg" json:"peg,omitempty"`
	PCF            *float64             `gorm:"column:pcf" json:"pcf,omitempty"`
	PS             *float64             `gorm:"column:ps" json:"ps,omitempty"`
	ExtraJSON      json.RawMessage      `gorm:"column:extra_json;type:jsonb" json:"extra_json,omitempty"`
}

func (SecurityValuationDaily) TableName() string {
	return "ods.security_valuation_daily"
}

type EarningsConsensusSnapshot struct {
	SecurityID       uint64               `gorm:"primaryKey;column:security_id" json:"security_id"`
	AsOfDate         string               `gorm:"primaryKey;column:as_of_date;type:date" json:"as_of_date"`
	FiscalYear       int16                `gorm:"primaryKey;column:fiscal_year" json:"fiscal_year"`
	Source           bizConsts.SourceCode `gorm:"primaryKey;column:source;type:smallint" json:"source,omitempty"`
	EPSMean          *float64             `gorm:"column:eps_mean" json:"eps_mean,omitempty"`
	EPSLow           *float64             `gorm:"column:eps_low" json:"eps_low,omitempty"`
	EPSHigh          *float64             `gorm:"column:eps_high" json:"eps_high,omitempty"`
	EPSQ25           *float64             `gorm:"column:eps_q25" json:"eps_q25,omitempty"`
	EPSMedian        *float64             `gorm:"column:eps_median" json:"eps_median,omitempty"`
	EPSQ75           *float64             `gorm:"column:eps_q75" json:"eps_q75,omitempty"`
	InstitutionCount *int                 `gorm:"column:institution_count" json:"institution_count,omitempty"`
	IndustryMean     *float64             `gorm:"column:industry_mean" json:"industry_mean,omitempty"`
	BVPSMean         *float64             `gorm:"column:bvps_mean" json:"bvps_mean,omitempty"`
	ROEMean          *float64             `gorm:"column:roe_mean" json:"roe_mean,omitempty"`
	CFPSMean         *float64             `gorm:"column:cfps_mean" json:"cfps_mean,omitempty"`
	NetProfitMean    *float64             `gorm:"column:net_profit_mean" json:"net_profit_mean,omitempty"`
	RevenueMean      *float64             `gorm:"column:revenue_mean" json:"revenue_mean,omitempty"`
	ReportCount      *int                 `gorm:"column:report_count" json:"report_count,omitempty"`
	RatingCountsJSON json.RawMessage      `gorm:"column:rating_counts_json;type:jsonb" json:"rating_counts_json,omitempty"`
	LatestReportDate *string              `gorm:"column:latest_report_date;type:date" json:"latest_report_date,omitempty"`
	ExtraJSON        json.RawMessage      `gorm:"column:extra_json;type:jsonb" json:"extra_json,omitempty"`
}

func (EarningsConsensusSnapshot) TableName() string {
	return "ods.earnings_consensus_snapshot"
}

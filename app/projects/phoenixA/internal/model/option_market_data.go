package model

type OptionMarketDataFilters struct {
	StartDate string
	EndDate   string
	Symbols   []string
	Exchanges []string
	Products  []string
}

type OptionQVIXDaily struct {
	Symbol      string   `gorm:"primaryKey;column:symbol;type:varchar(16)" json:"symbol"`
	TradeDate   string   `gorm:"primaryKey;column:trade_date;type:date" json:"trade_date"`
	Open        *float64 `gorm:"column:open;type:numeric(20,6)" json:"open"`
	High        *float64 `gorm:"column:high;type:numeric(20,6)" json:"high"`
	Low         *float64 `gorm:"column:low;type:numeric(20,6)" json:"low"`
	Close       *float64 `gorm:"column:close;type:numeric(20,6)" json:"close"`
	Source      string   `gorm:"column:source;type:varchar(16);not null" json:"source"`
	Methodology string   `gorm:"column:methodology;type:varchar(64);not null" json:"methodology"`
}

func (OptionQVIXDaily) TableName() string { return "ods.option_qvix_daily" }

type CFFEXIndexOptionDaily struct {
	ContractCode            string   `gorm:"primaryKey;column:contract_code;type:varchar(32)" json:"contract_code"`
	TradeDate               string   `gorm:"primaryKey;column:trade_date;type:date" json:"trade_date"`
	ProductCode             string   `gorm:"column:product_code;type:varchar(4);not null" json:"product_code"`
	ContractMonth           string   `gorm:"column:contract_month;type:char(6);not null" json:"contract_month"`
	OptionType              string   `gorm:"column:option_type;type:char(1);not null" json:"option_type"`
	StrikePrice             float64  `gorm:"column:strike_price;type:numeric(20,6);not null" json:"strike_price"`
	Open                    *float64 `gorm:"column:open;type:numeric(20,6)" json:"open"`
	High                    *float64 `gorm:"column:high;type:numeric(20,6)" json:"high"`
	Low                     *float64 `gorm:"column:low;type:numeric(20,6)" json:"low"`
	Volume                  int64    `gorm:"column:volume;not null" json:"volume"`
	Turnover                *float64 `gorm:"column:turnover;type:numeric(30,6)" json:"turnover"`
	OpenInterest            int64    `gorm:"column:open_interest;not null" json:"open_interest"`
	OpenInterestChange      *int64   `gorm:"column:open_interest_change" json:"open_interest_change"`
	Close                   *float64 `gorm:"column:close;type:numeric(20,6)" json:"close"`
	SettlementPrice         *float64 `gorm:"column:settlement_price;type:numeric(20,6)" json:"settlement_price"`
	PreviousSettlementPrice *float64 `gorm:"column:previous_settlement_price;type:numeric(20,6)" json:"previous_settlement_price"`
	Change1                 *float64 `gorm:"column:change1;type:numeric(20,6)" json:"change1"`
	Change2                 *float64 `gorm:"column:change2;type:numeric(20,6)" json:"change2"`
	Delta                   *float64 `gorm:"column:delta;type:numeric(20,8)" json:"delta"`
	SourceFile              string   `gorm:"column:source_file;type:varchar(64);not null" json:"source_file"`
}

func (CFFEXIndexOptionDaily) TableName() string { return "ods.cffex_index_option_daily" }

type OptionDailyStats struct {
	Exchange                 string   `gorm:"primaryKey;column:exchange;type:varchar(8)" json:"exchange"`
	UnderlyingSecurityID     uint64   `gorm:"primaryKey;column:underlying_security_id" json:"underlying_security_id"`
	TradeDate                string   `gorm:"primaryKey;column:trade_date;type:date" json:"trade_date"`
	UnderlyingName           string   `gorm:"column:underlying_name;type:varchar(64)" json:"underlying_name"`
	ContractCount            *int64   `gorm:"column:contract_count" json:"contract_count,omitempty"`
	Turnover                 *int64   `gorm:"column:turnover" json:"turnover,omitempty"`
	Volume                   *int64   `gorm:"column:volume" json:"volume,omitempty"`
	CallVolume               *int64   `gorm:"column:call_volume" json:"call_volume,omitempty"`
	PutVolume                *int64   `gorm:"column:put_volume" json:"put_volume,omitempty"`
	PutCallVolumeRatio       *float64 `gorm:"column:put_call_volume_ratio;type:numeric(20,6)" json:"put_call_volume_ratio,omitempty"`
	OpenInterest             *int64   `gorm:"column:open_interest" json:"open_interest,omitempty"`
	CallOpenInterest         *int64   `gorm:"column:call_open_interest" json:"call_open_interest,omitempty"`
	PutOpenInterest          *int64   `gorm:"column:put_open_interest" json:"put_open_interest,omitempty"`
	PutCallOpenInterestRatio *float64 `gorm:"column:put_call_open_interest_ratio;type:numeric(20,6)" json:"put_call_open_interest_ratio,omitempty"`
}

func (OptionDailyStats) TableName() string { return "ods.option_daily_stats" }

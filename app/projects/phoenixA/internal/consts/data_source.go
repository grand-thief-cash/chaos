package consts

import (
	"database/sql/driver"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
)

// Data source identifiers.
// Use "source" as the canonical field name (not data_source).
const (
	SOURCE_TIINGO         = "tiingo"
	SOURCE_FEDERALRESERVE = "federalreserve"
	SOURCE_CFI            = "cfi"
	SOURCE_FT             = "ft"
	SOURCE_CBOE           = "cboe"
	SOURCE_TENCENT        = "tencent"
	SOURCE_TUSHARE        = "tushare"
	SOURCE_JQDATA         = "jqdata"
	SOURCE_AMAZING_DATA   = "amazing_data"
	SOURCE_MAIRUI         = "mairui"
	SOURCE_AKSHARE        = "akshare"
	SOURCE_BAOSTOCK       = "baostock"
	SOURCE_CSV_IMPORT     = "csv_import"
	SOURCE_EASTMONEY      = "eastmoney"
	SOURCE_THS            = "ths"
	SOURCE_PHOENIXA       = "phoenixa"
	SOURCE_FRED           = "fred"
	SOURCE_SEC            = "sec"
	SOURCE_CNINFO         = "cninfo"
	SOURCE_BAIDU          = "baidu"
	SOURCE_FOREXFACTORY   = "forexfactory"
)

type SourceID int16

const (
	SOURCE_ID_TIINGO         SourceID = 23
	SOURCE_ID_FEDERALRESERVE SourceID = 22
	SOURCE_ID_CFI            SourceID = 21
	SOURCE_ID_FT             SourceID = 20
	SOURCE_ID_TENCENT        SourceID = 18
	SOURCE_ID_CBOE           SourceID = 19
	SOURCE_ID_EASTMONEY      SourceID = 1
	SOURCE_ID_THS            SourceID = 2
	SOURCE_ID_AKSHARE        SourceID = 3
	SOURCE_ID_AMAZING_DATA   SourceID = 4
	SOURCE_ID_BAOSTOCK       SourceID = 5
	SOURCE_ID_TUSHARE        SourceID = 6
	SOURCE_ID_JQDATA         SourceID = 7
	SOURCE_ID_MAIRUI         SourceID = 8
	SOURCE_ID_CSV_IMPORT     SourceID = 9
	SOURCE_ID_PHOENIXA       SourceID = 10
	SOURCE_ID_FRED           SourceID = 11
	SOURCE_ID_SEC            SourceID = 12
	SOURCE_ID_CNINFO         SourceID = 15
	SOURCE_ID_BAIDU          SourceID = 16
	SOURCE_ID_FOREXFACTORY   SourceID = 17
)

// SourceCode keeps public JSON readable while database/sql persists the stable
// SMALLINT identity returned by Value and restores the code through Scan.
type SourceCode string

var sourceCodeByID = map[SourceID]SourceCode{
	SOURCE_ID_TIINGO:         SOURCE_TIINGO,
	SOURCE_ID_FEDERALRESERVE: SOURCE_FEDERALRESERVE,
	SOURCE_ID_CFI:            SOURCE_CFI,
	SOURCE_ID_FT:             SOURCE_FT,
	SOURCE_ID_CBOE:           SOURCE_CBOE,
	SOURCE_ID_TENCENT:        SOURCE_TENCENT,
	SOURCE_ID_EASTMONEY:      SOURCE_EASTMONEY,
	SOURCE_ID_THS:            SOURCE_THS,
	SOURCE_ID_AKSHARE:        SOURCE_AKSHARE,
	SOURCE_ID_AMAZING_DATA:   SOURCE_AMAZING_DATA,
	SOURCE_ID_BAOSTOCK:       SOURCE_BAOSTOCK,
	SOURCE_ID_TUSHARE:        SOURCE_TUSHARE,
	SOURCE_ID_JQDATA:         SOURCE_JQDATA,
	SOURCE_ID_MAIRUI:         SOURCE_MAIRUI,
	SOURCE_ID_CSV_IMPORT:     SOURCE_CSV_IMPORT,
	SOURCE_ID_PHOENIXA:       SOURCE_PHOENIXA,
	SOURCE_ID_FRED:           SOURCE_FRED,
	SOURCE_ID_SEC:            SOURCE_SEC,
	SOURCE_ID_CNINFO:         SOURCE_CNINFO,
	SOURCE_ID_BAIDU:          SOURCE_BAIDU,
	SOURCE_ID_FOREXFACTORY:   SOURCE_FOREXFACTORY,
}

var sourceIDByCode = map[string]SourceID{
	SOURCE_TIINGO:         SOURCE_ID_TIINGO,
	SOURCE_FEDERALRESERVE: SOURCE_ID_FEDERALRESERVE,
	SOURCE_CFI:            SOURCE_ID_CFI,
	SOURCE_FT:             SOURCE_ID_FT,
	SOURCE_CBOE:           SOURCE_ID_CBOE,
	SOURCE_TENCENT:        SOURCE_ID_TENCENT,
	SOURCE_EASTMONEY:      SOURCE_ID_EASTMONEY,
	"eastmoney_valuation": SOURCE_ID_EASTMONEY,
	"eastmoney_consensus": SOURCE_ID_EASTMONEY,
	SOURCE_THS:            SOURCE_ID_THS,
	"ths_consensus":       SOURCE_ID_THS,
	SOURCE_AKSHARE:        SOURCE_ID_AKSHARE,
	SOURCE_AMAZING_DATA:   SOURCE_ID_AMAZING_DATA,
	SOURCE_BAOSTOCK:       SOURCE_ID_BAOSTOCK,
	SOURCE_TUSHARE:        SOURCE_ID_TUSHARE,
	SOURCE_JQDATA:         SOURCE_ID_JQDATA,
	SOURCE_MAIRUI:         SOURCE_ID_MAIRUI,
	SOURCE_CSV_IMPORT:     SOURCE_ID_CSV_IMPORT,
	SOURCE_PHOENIXA:       SOURCE_ID_PHOENIXA,
	SOURCE_FRED:           SOURCE_ID_FRED,
	SOURCE_SEC:            SOURCE_ID_SEC,
	SOURCE_CNINFO:         SOURCE_ID_CNINFO,
	SOURCE_BAIDU:          SOURCE_ID_BAIDU,
	SOURCE_FOREXFACTORY:   SOURCE_ID_FOREXFACTORY,
}

func ParseSourceCode(value string) (SourceCode, error) {
	normalized := strings.ToLower(strings.TrimSpace(value))
	id, ok := sourceIDByCode[normalized]
	if !ok || normalized == "" {
		return "", fmt.Errorf("unsupported source %q", value)
	}
	return sourceCodeByID[id], nil
}

func (s SourceCode) ID() (SourceID, error) {
	id, ok := sourceIDByCode[strings.ToLower(strings.TrimSpace(string(s)))]
	if !ok {
		return 0, fmt.Errorf("unsupported source %q", s)
	}
	return id, nil
}

func (s SourceCode) Value() (driver.Value, error) {
	id, err := s.ID()
	if err != nil {
		return nil, err
	}
	return int64(id), nil
}

func (s *SourceCode) Scan(value any) error {
	if s == nil {
		return fmt.Errorf("scan source into nil receiver")
	}
	var id SourceID
	switch typed := value.(type) {
	case int64:
		id = SourceID(typed)
	case int32:
		id = SourceID(typed)
	case int16:
		id = SourceID(typed)
	case []byte:
		parsed, err := strconv.ParseInt(string(typed), 10, 16)
		if err != nil {
			code, parseErr := ParseSourceCode(string(typed))
			if parseErr != nil {
				return err
			}
			*s = code
			return nil
		}
		id = SourceID(parsed)
	case string:
		parsed, err := strconv.ParseInt(typed, 10, 16)
		if err != nil {
			code, parseErr := ParseSourceCode(typed)
			if parseErr != nil {
				return parseErr
			}
			*s = code
			return nil
		}
		id = SourceID(parsed)
	default:
		return fmt.Errorf("unsupported source scan type %T", value)
	}
	code, ok := sourceCodeByID[id]
	if !ok {
		return fmt.Errorf("unknown source id %d", id)
	}
	*s = code
	return nil
}

func (s *SourceCode) UnmarshalJSON(data []byte) error {
	var value string
	if err := json.Unmarshal(data, &value); err != nil {
		return fmt.Errorf("source must be a registered code: %w", err)
	}
	code, err := ParseSourceCode(value)
	if err != nil {
		return err
	}
	*s = code
	return nil
}

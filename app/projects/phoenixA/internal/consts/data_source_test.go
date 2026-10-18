package consts

import (
	"encoding/json"
	"testing"
)

func TestSourceCodeStorageRoundTrip(t *testing.T) {
	code, err := ParseSourceCode("eastmoney_valuation")
	if err != nil {
		t.Fatalf("parse alias: %v", err)
	}
	if code != SOURCE_EASTMONEY {
		t.Fatalf("code = %q, want %q", code, SOURCE_EASTMONEY)
	}
	value, err := code.Value()
	if err != nil {
		t.Fatalf("value: %v", err)
	}
	if value != int64(SOURCE_ID_EASTMONEY) {
		t.Fatalf("value = %v, want %d", value, SOURCE_ID_EASTMONEY)
	}

	var scanned SourceCode
	if err := scanned.Scan(int64(SOURCE_ID_EASTMONEY)); err != nil {
		t.Fatalf("scan: %v", err)
	}
	if scanned != SOURCE_EASTMONEY {
		t.Fatalf("scanned = %q", scanned)
	}
	payload, err := json.Marshal(scanned)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	if string(payload) != `"eastmoney"` {
		t.Fatalf("payload = %s", payload)
	}
}

func TestSourceCodeJSONNormalizesLegacyAlias(t *testing.T) {
	var code SourceCode
	if err := json.Unmarshal([]byte(`"ths_consensus"`), &code); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if code != SOURCE_THS {
		t.Fatalf("code = %q, want %q", code, SOURCE_THS)
	}
}

func TestSourceCodeRejectsUnknownStorageValue(t *testing.T) {
	if _, err := SourceCode("unknown_vendor").Value(); err == nil {
		t.Fatal("expected unsupported source error")
	}
	var code SourceCode
	if err := code.Scan(int64(999)); err == nil {
		t.Fatal("expected unknown source id error")
	}
}

func TestCFISourceKeepsStableStorageAndJSONIdentity(t *testing.T) {
	value, err := SourceCode("cfi").Value()
	if err != nil || value != int64(21) {
		t.Fatalf("CFI registry identity %v %v", value, err)
	}
	var code SourceCode
	if err = code.Scan(int64(21)); err != nil || code != "cfi" {
		t.Fatal(code, err)
	}
	data, err := json.Marshal(code)
	if err != nil || string(data) != `"cfi"` {
		t.Fatal(string(data), err)
	}
}

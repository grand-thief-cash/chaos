package consts

import (
	"encoding/json"
	"testing"
)

func TestFTSourceRoundTrip(t *testing.T) {
	code, err := ParseSourceCode("ft")
	if err != nil {
		t.Fatal(err)
	}
	value, err := code.Value()
	if err != nil || value != int64(20) {
		t.Fatalf("source id: %v %v", value, err)
	}
	var scanned SourceCode
	if err = scanned.Scan(int64(20)); err != nil || scanned != SOURCE_FT {
		t.Fatalf("source scan: %v %v", scanned, err)
	}
	payload, err := json.Marshal(scanned)
	if err != nil || string(payload) != `"ft"` {
		t.Fatalf("source JSON: %s %v", payload, err)
	}
}

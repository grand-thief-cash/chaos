package controller

import (
	"reflect"
	"testing"
)

func TestCSVQueryValues(t *testing.T) {
	got := csvQueryValues(" 801010.SI,850121.SI,801010.SI,, ")
	want := []string{"801010.SI", "850121.SI"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("csvQueryValues() = %#v, want %#v", got, want)
	}
}

func TestCSVQueryValuesEmpty(t *testing.T) {
	if got := csvQueryValues(""); len(got) != 0 {
		t.Fatalf("csvQueryValues(empty) = %#v, want empty", got)
	}
}

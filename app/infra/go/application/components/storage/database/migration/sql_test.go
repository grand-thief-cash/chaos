package migration

import "testing"

func TestSQLTokens(t *testing.T) {
	tests := []struct {
		d Dialect
		q string
		n int
	}{
		{DialectPostgres, "-- ;\nSELECT 'a;''b', \"c;d\"; /* /* nested */ ; */ SELECT $$;$$;", 2},
		{DialectPostgres, "DO $fn$ BEGIN PERFORM '$x$'; END; $fn$; -- tail", 1},
		{DialectMySQL, "# ;\nSELECT 'a;b'; /* ; */ SELECT " + string(rune(96)) + "x;y" + string(rune(96)), 2},
		{DialectPostgres, "SELECT 'unterminated;", -1},
		{DialectPostgres, "DO $fn$ BEGIN;", -1},
		{DialectPostgres, "/* block", -1},
		{DialectPostgres, "-- ignored\nCOMMIT;", -1},
		{DialectMySQL, "DELIMITER $$", -1},
	}
	for _, tt := range tests {
		got, err := SplitStatements(tt.q, tt.d)
		if (err != nil) != (tt.n < 0) || err == nil && len(got) != tt.n {
			t.Errorf("%s: %q %v", tt.q, got, err)
		}
	}
}

func TestSchemaNames(t *testing.T) {
	got, err := SchemaNames("ods, public")
	if err != nil || len(got) != 2 || got[1] != "public" {
		t.Fatalf("%v %v", got, err)
	}
	for _, bad := range []string{"ods,", "foo bar", "a.b", "1st"} {
		if _, err := SchemaNames(bad); err == nil {
			t.Error(bad)
		}
	}
}

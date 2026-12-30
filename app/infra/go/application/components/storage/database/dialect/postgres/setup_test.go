package postgres

import (
	"context"
	"database/sql"
	"reflect"
	"testing"
)

type statements []string

func (s *statements) ExecContext(_ context.Context, q string, _ ...any) (sql.Result, error) {
	*s = append(*s, q)
	return nil, nil
}

func TestPrepareObjects(t *testing.T) {
	var got statements
	cfg := Options{Extensions: Extensions{TimescaleDB: true, Vector: true, TimescaleSchema: "extensions"}}
	if err := prepareObjects(t.Context(), &got, cfg, []string{"ods", "dwd"}); err != nil {
		t.Fatal(err)
	}
	want := statements{"CREATE SCHEMA IF NOT EXISTS ods", "CREATE SCHEMA IF NOT EXISTS dwd", "CREATE SCHEMA IF NOT EXISTS extensions", "CREATE EXTENSION IF NOT EXISTS timescaledb SCHEMA extensions", "CREATE EXTENSION IF NOT EXISTS vector"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("%v", got)
	}
	cfg.Extensions.TimescaleSchema = "bad,name"
	if err := prepareObjects(t.Context(), &got, cfg, nil); err == nil {
		t.Fatal("invalid extension schema")
	}
}

package dao

import (
	"strings"
	"testing"

	"gorm.io/gorm/clause"
)

func TestFinancialStatementUpsertSkipsIdenticalConflicts(t *testing.T) {
	conflict := financialStatementUpsertConflictClause()
	if len(conflict.Columns) != 6 {
		t.Fatalf("expected six conflict-key columns, got %d", len(conflict.Columns))
	}
	if len(conflict.Where.Exprs) != 1 {
		t.Fatalf("expected one business-change predicate, got %d", len(conflict.Where.Exprs))
	}
	expr, ok := conflict.Where.Exprs[0].(clause.Expr)
	if !ok {
		t.Fatalf("change predicate has unexpected type %T", conflict.Where.Exprs[0])
	}
	for _, column := range []string{
		"security_name",
		"ann_date",
		"actual_ann_date",
		"comp_type_code",
		"data_json",
	} {
		if !strings.Contains(expr.SQL, `"financial_statement"."`+column+`" IS DISTINCT FROM EXCLUDED."`+column+`"`) {
			t.Errorf("change predicate does not compare %s: %s", column, expr.SQL)
		}
	}
	if strings.Contains(expr.SQL, "updated_at") {
		t.Fatalf("updated_at must not force an otherwise identical row update: %s", expr.SQL)
	}
}

func TestFinancialStatementUpsertReturnsOnlyID(t *testing.T) {
	returning := financialStatementReturningClause()
	if len(returning.Columns) != 1 {
		t.Fatalf("expected one RETURNING column, got %d", len(returning.Columns))
	}
	if returning.Columns[0].Name != "id" {
		t.Fatalf("expected RETURNING id, got %q", returning.Columns[0].Name)
	}
}

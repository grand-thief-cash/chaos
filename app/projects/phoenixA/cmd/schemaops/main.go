package main

import (
	"context"
	"database/sql"
	"errors"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	migration "github.com/grand-thief-cash/chaos/app/infra/go/application/components/migration"
	_ "github.com/jackc/pgx/v5/stdlib"
)

const confirmationSuffix = "REBASELINE_SOURCE_OBSERVATIONS"
const optionIdentityConfirmationSuffix = "UPGRADE_OPTION_IDENTITY"
const fieldDictionaryActiveViewSQL = `
CREATE VIEW govern.v_data_field_dictionary_active AS
SELECT *
FROM govern.data_field_dictionary
WHERE deprecated = FALSE
`
const optionDailyStatsDDL = `
CREATE TABLE IF NOT EXISTS ods.option_daily_stats (
    exchange VARCHAR(8) NOT NULL,
    underlying_security_id BIGINT NOT NULL REFERENCES ods.security_registry(id),
    trade_date DATE NOT NULL,
    underlying_name VARCHAR(64) NOT NULL DEFAULT '',
    contract_count BIGINT,
    turnover BIGINT,
    volume BIGINT,
    call_volume BIGINT,
    put_volume BIGINT,
    put_call_volume_ratio NUMERIC(20,6),
    open_interest BIGINT,
    call_open_interest BIGINT,
    put_open_interest BIGINT,
    put_call_open_interest_ratio NUMERIC(20,6),
    CONSTRAINT uk_option_daily_stats PRIMARY KEY (exchange, underlying_security_id, trade_date)
) TABLESPACE warm_storage;

CREATE INDEX IF NOT EXISTS idx_option_daily_stats_date
    ON ods.option_daily_stats (trade_date DESC) TABLESPACE warm_storage;

SELECT create_hypertable(
    'ods.option_daily_stats',
    'trade_date',
    if_not_exists => TRUE,
    chunk_time_interval => INTERVAL '1 year'
);

COMMENT ON TABLE ods.option_daily_stats IS
    'Option market daily statistics keyed by canonical underlying security identity.';
`

type sourceTable struct {
	relation        string
	constraintName  string
	emptyIsPhoenixA bool
}

var sourceTables = []sourceTable{
	{relation: "ods.taxonomy_category", constraintName: "fk_taxonomy_category_source"},
	{relation: "ods.financial_statement", constraintName: "fk_financial_statement_source"},
	{relation: "ods.corporate_action", constraintName: "fk_corporate_action_source"},
	{relation: "ods.adjust_factor", constraintName: "fk_adjust_factor_source"},
	{relation: "ods.long_hu_bang", constraintName: "fk_long_hu_bang_source"},
	{relation: "ods.equity_structure", constraintName: "fk_equity_structure_source"},
	{relation: "dwd.taxonomy_category_derived_flags", constraintName: "fk_taxonomy_flags_source"},
	{relation: "govern.data_dataset_dictionary", constraintName: "fk_dataset_dictionary_source"},
	{relation: "govern.data_field_dictionary", constraintName: "fk_field_dictionary_source"},
	{relation: "govern.data_enum_dictionary", constraintName: "fk_enum_dictionary_source"},
	{relation: "govern.data_field_coverage_observation", constraintName: "fk_field_coverage_source"},
	{relation: "ods.research_report_download_record", constraintName: "fk_research_report_source"},
	{relation: "atlas_kg.entity_alias", constraintName: "fk_entity_alias_source", emptyIsPhoenixA: true},
	{relation: "ods.security_event", constraintName: "fk_security_event_source"},
}

type executor interface {
	ExecContext(context.Context, string, ...any) (sql.Result, error)
	QueryContext(context.Context, string, ...any) (*sql.Rows, error)
	QueryRowContext(context.Context, string, ...any) *sql.Row
}

func main() {
	if len(os.Args) < 2 {
		die("usage: schemaops <audit|rebaseline|upgrade-option-identity> [flags]")
	}
	dsn := strings.TrimSpace(os.Getenv("PHOENIXA_DB_DSN"))
	if dsn == "" {
		die("PHOENIXA_DB_DSN is required")
	}
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		die("open database: %v", err)
	}
	defer db.Close()

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	if err := db.PingContext(ctx); err != nil {
		die("connect database: %v", err)
	}

	switch os.Args[1] {
	case "audit":
		if err := audit(ctx, db); err != nil {
			die("audit: %v", err)
		}
	case "rebaseline":
		flags := flag.NewFlagSet("rebaseline", flag.ExitOnError)
		confirm := flags.String("confirm", "", "<database>:"+confirmationSuffix)
		dropMarketData := flags.Bool("drop-market-data", false, "allow deletion of legacy market observations")
		migrationDir := flags.String("migration-dir", "./migrations/postgresql/security", "migration directory")
		_ = flags.Parse(os.Args[2:])
		if err := rebaseline(ctx, db, *migrationDir, *confirm, *dropMarketData); err != nil {
			die("rebaseline: %v", err)
		}
	case "upgrade-option-identity":
		flags := flag.NewFlagSet("upgrade-option-identity", flag.ExitOnError)
		confirm := flags.String("confirm", "", "<database>:"+optionIdentityConfirmationSuffix)
		_ = flags.Parse(os.Args[2:])
		if err := upgradeOptionIdentity(ctx, db, *confirm); err != nil {
			die("upgrade option identity: %v", err)
		}
	default:
		die("unknown command %q", os.Args[1])
	}
}

func expectedConfirmation(database string) string {
	return database + ":" + confirmationSuffix
}

func expectedOptionIdentityConfirmation(database string) string {
	return database + ":" + optionIdentityConfirmationSuffix
}

func currentDatabase(ctx context.Context, q executor) (string, error) {
	var database string
	err := q.QueryRowContext(ctx, "SELECT current_database()").Scan(&database)
	return database, err
}

func relationExists(ctx context.Context, q executor, relation string) (bool, error) {
	var exists bool
	err := q.QueryRowContext(ctx, "SELECT to_regclass($1) IS NOT NULL", relation).Scan(&exists)
	return exists, err
}

func columnExists(ctx context.Context, q executor, schema, table, column string) (bool, error) {
	var exists bool
	err := q.QueryRowContext(ctx, `
SELECT EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = $1 AND table_name = $2 AND column_name = $3
)
`, schema, table, column).Scan(&exists)
	return exists, err
}

func exactCount(ctx context.Context, q executor, relation string) (int64, error) {
	var count int64
	err := q.QueryRowContext(ctx, "SELECT count(*) FROM "+relation).Scan(&count)
	return count, err
}

func sourceColumnType(ctx context.Context, q executor, relation string) (string, error) {
	parts := strings.Split(relation, ".")
	if len(parts) != 2 {
		return "", fmt.Errorf("invalid relation %q", relation)
	}
	var dataType sql.NullString
	err := q.QueryRowContext(ctx, `
SELECT data_type
FROM information_schema.columns
WHERE table_schema = $1 AND table_name = $2 AND column_name = 'source'
`, parts[0], parts[1]).Scan(&dataType)
	if errors.Is(err, sql.ErrNoRows) {
		return "", nil
	}
	if err != nil {
		return "", err
	}
	return dataType.String, nil
}

func audit(ctx context.Context, db *sql.DB) error {
	database, err := currentDatabase(ctx, db)
	if err != nil {
		return err
	}
	fmt.Printf("database=%s\n", database)

	for _, relation := range []string{
		"ods.security_registry",
		"ods.research_report_download_record",
		"ods.market_observation_daily",
		"ods.macro_indicator_daily",
		"ods.security_valuation_daily",
		"ods.earnings_consensus_snapshot",
	} {
		exists, err := relationExists(ctx, db, relation)
		if err != nil {
			return err
		}
		if !exists {
			fmt.Printf("%-48s missing\n", relation)
			continue
		}
		count, err := exactCount(ctx, db, relation)
		if err != nil {
			return err
		}
		fmt.Printf("%-48s rows=%d\n", relation, count)
	}

	optionExists, err := relationExists(ctx, db, "ods.option_daily_stats")
	if err != nil {
		return err
	}
	if optionExists {
		canonicalIdentity, err := columnExists(ctx, db, "ods", "option_daily_stats", "underlying_security_id")
		if err != nil {
			return err
		}
		legacyIdentity, err := columnExists(ctx, db, "ods", "option_daily_stats", "underlying_symbol")
		if err != nil {
			return err
		}
		count, err := exactCount(ctx, db, "ods.option_daily_stats")
		if err != nil {
			return err
		}
		fmt.Printf("%-48s canonical_identity=%t legacy_identity=%t rows=%d\n", "ods.option_daily_stats identity", canonicalIdentity, legacyIdentity, count)
	}

	fmt.Println("source columns:")
	for _, spec := range sourceTables {
		exists, err := relationExists(ctx, db, spec.relation)
		if err != nil {
			return err
		}
		if !exists {
			continue
		}
		columnType, err := sourceColumnType(ctx, db, spec.relation)
		if err != nil {
			return err
		}
		count, err := exactCount(ctx, db, spec.relation)
		if err != nil {
			return err
		}
		fmt.Printf("  %-46s type=%-20s rows=%d\n", spec.relation, columnType, count)
	}

	rows, err := db.QueryContext(ctx, "SELECT filename FROM ods._migrations ORDER BY filename")
	if err != nil {
		return err
	}
	defer rows.Close()
	var migrations []string
	for rows.Next() {
		var filename string
		if err := rows.Scan(&filename); err != nil {
			return err
		}
		migrations = append(migrations, filename)
	}
	fmt.Printf("migrations=%s\n", strings.Join(migrations, ","))
	return rows.Err()
}

func upgradeOptionIdentity(ctx context.Context, db *sql.DB, confirmation string) error {
	database, err := currentDatabase(ctx, db)
	if err != nil {
		return err
	}
	if confirmation != expectedOptionIdentityConfirmation(database) {
		return fmt.Errorf("confirmation must equal %q", expectedOptionIdentityConfirmation(database))
	}

	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if _, err := tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(hashtext('phoenixa-option-identity-upgrade'))"); err != nil {
		return err
	}

	exists, err := relationExists(ctx, tx, "ods.option_daily_stats")
	if err != nil {
		return err
	}
	if exists {
		canonicalIdentity, err := columnExists(ctx, tx, "ods", "option_daily_stats", "underlying_security_id")
		if err != nil {
			return err
		}
		legacyIdentity, err := columnExists(ctx, tx, "ods", "option_daily_stats", "underlying_symbol")
		if err != nil {
			return err
		}
		if canonicalIdentity && !legacyIdentity {
			fmt.Printf("option identity already canonical for %s\n", database)
			return tx.Commit()
		}
		if !legacyIdentity || canonicalIdentity {
			return fmt.Errorf("unexpected option_daily_stats identity schema: canonical=%t legacy=%t", canonicalIdentity, legacyIdentity)
		}

		count, err := exactCount(ctx, tx, "ods.option_daily_stats")
		if err != nil {
			return err
		}
		if count != 0 {
			return fmt.Errorf("legacy option_daily_stats has %d rows; refusing destructive identity upgrade", count)
		}
		if _, err := tx.ExecContext(ctx, "DROP TABLE ods.option_daily_stats"); err != nil {
			return fmt.Errorf("drop empty legacy option_daily_stats: %w", err)
		}
		fmt.Println("dropped empty legacy option_daily_stats")
	}

	if err := executePostgresStatements(ctx, tx, optionDailyStatsDDL, "option_daily_stats canonical definition"); err != nil {
		return err
	}
	canonicalIdentity, err := columnExists(ctx, tx, "ods", "option_daily_stats", "underlying_security_id")
	if err != nil {
		return err
	}
	legacyIdentity, err := columnExists(ctx, tx, "ods", "option_daily_stats", "underlying_symbol")
	if err != nil {
		return err
	}
	if !canonicalIdentity || legacyIdentity {
		return fmt.Errorf("option identity verification failed: canonical=%t legacy=%t", canonicalIdentity, legacyIdentity)
	}
	if err := tx.Commit(); err != nil {
		return err
	}
	fmt.Printf("option identity upgrade committed for %s\n", database)
	return nil
}

func rebaseline(
	ctx context.Context,
	db *sql.DB,
	migrationDir string,
	confirmation string,
	dropMarketData bool,
) error {
	database, err := currentDatabase(ctx, db)
	if err != nil {
		return err
	}
	if confirmation != expectedConfirmation(database) {
		return fmt.Errorf("confirmation must equal %q", expectedConfirmation(database))
	}

	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if _, err := tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(hashtext('phoenixa-source-observation-rebaseline'))"); err != nil {
		return err
	}

	securityCount, err := exactCount(ctx, tx, "ods.security_registry")
	if err != nil {
		return fmt.Errorf("count security_registry: %w", err)
	}
	reportCount, err := exactCount(ctx, tx, "ods.research_report_download_record")
	if err != nil {
		return fmt.Errorf("count research reports: %w", err)
	}

	if err := executeMigrationFile(ctx, tx, filepath.Join(migrationDir, "0000_data_source_registry.sql")); err != nil {
		return err
	}
	// PostgreSQL blocks ALTER COLUMN TYPE while a view depends on that column.
	// This project owns the single dependent view, so rebuild it in the same
	// transaction around the source compaction.
	if _, err := tx.ExecContext(ctx, "DROP VIEW IF EXISTS govern.v_data_field_dictionary_active"); err != nil {
		return fmt.Errorf("drop field dictionary view: %w", err)
	}
	for _, spec := range sourceTables {
		if err := compactSourceColumn(ctx, tx, spec); err != nil {
			return err
		}
	}
	if _, err := tx.ExecContext(ctx, fieldDictionaryActiveViewSQL); err != nil {
		return fmt.Errorf("recreate field dictionary view: %w", err)
	}

	marketExists, err := relationExists(ctx, tx, "ods.market_observation_daily")
	if err != nil {
		return err
	}
	if marketExists {
		marketCount, err := exactCount(ctx, tx, "ods.market_observation_daily")
		if err != nil {
			return err
		}
		if marketCount > 0 && !dropMarketData {
			return fmt.Errorf("legacy market table has %d rows; rerun with --drop-market-data after review", marketCount)
		}
		if _, err := tx.ExecContext(ctx, "DROP TABLE ods.market_observation_daily"); err != nil {
			return err
		}
		fmt.Printf("dropped legacy market observations: %d rows\n", marketCount)
	}

	for _, filename := range []string{
		"0012_ods_market_data_foundation.sql",
		"0004_govern_seed.sql",
		"0005_govern_phoenixa_meta_enums.sql",
	} {
		if err := executeMigrationFile(ctx, tx, filepath.Join(migrationDir, filename)); err != nil {
			return err
		}
	}
	if _, err := tx.ExecContext(ctx, `
INSERT INTO ods._migrations (filename)
VALUES ('0000_data_source_registry.sql')
ON CONFLICT (filename) DO NOTHING
`); err != nil {
		return err
	}

	if err := verifyRebaseline(ctx, tx, securityCount, reportCount); err != nil {
		return err
	}
	if err := tx.Commit(); err != nil {
		return err
	}
	fmt.Printf("rebaseline committed for %s\n", database)
	return nil
}

func compactSourceColumn(ctx context.Context, tx *sql.Tx, spec sourceTable) error {
	exists, err := relationExists(ctx, tx, spec.relation)
	if err != nil || !exists {
		return err
	}
	columnType, err := sourceColumnType(ctx, tx, spec.relation)
	if err != nil {
		return err
	}
	if columnType != "smallint" {
		condition := "govern.resolve_data_source_id(source::text) IS NULL"
		if spec.emptyIsPhoenixA {
			condition += " AND btrim(source::text) <> ''"
		}
		var unknown sql.NullString
		query := fmt.Sprintf(`
SELECT string_agg(quote_literal(value), ', ' ORDER BY value)
FROM (
    SELECT DISTINCT source::text AS value
    FROM %s
    WHERE %s
) unknown_sources
`, spec.relation, condition)
		if err := tx.QueryRowContext(ctx, query).Scan(&unknown); err != nil {
			return err
		}
		if unknown.Valid {
			return fmt.Errorf("%s.source has unregistered values: %s", spec.relation, unknown.String)
		}

		using := "govern.resolve_data_source_id(source::text)"
		if spec.emptyIsPhoenixA {
			using = "COALESCE(govern.resolve_data_source_id(source::text), 10)"
		}
		statements := []string{
			fmt.Sprintf("ALTER TABLE %s ALTER COLUMN source DROP DEFAULT", spec.relation),
			fmt.Sprintf("ALTER TABLE %s ALTER COLUMN source TYPE SMALLINT USING %s", spec.relation, using),
		}
		if spec.emptyIsPhoenixA {
			statements = append(statements, fmt.Sprintf("ALTER TABLE %s ALTER COLUMN source SET DEFAULT 10", spec.relation))
		}
		for _, statement := range statements {
			if _, err := tx.ExecContext(ctx, statement); err != nil {
				return fmt.Errorf("compact %s.source: %w", spec.relation, err)
			}
		}
	} else if spec.emptyIsPhoenixA {
		if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s ALTER COLUMN source SET DEFAULT 10", spec.relation)); err != nil {
			return err
		}
	}

	if _, err := tx.ExecContext(ctx, fmt.Sprintf("ALTER TABLE %s DROP CONSTRAINT IF EXISTS %s", spec.relation, spec.constraintName)); err != nil {
		return err
	}
	if _, err := tx.ExecContext(ctx, fmt.Sprintf(
		"ALTER TABLE %s ADD CONSTRAINT %s FOREIGN KEY (source) REFERENCES govern.data_source_registry(source_id)",
		spec.relation,
		spec.constraintName,
	)); err != nil {
		return err
	}
	fmt.Printf("compacted source: %s\n", spec.relation)
	return nil
}

func executeMigrationFile(ctx context.Context, tx *sql.Tx, path string) error {
	content, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	if err := executePostgresStatements(ctx, tx, string(content), filepath.Base(path)); err != nil {
		return err
	}
	fmt.Printf("applied clean definition: %s\n", filepath.Base(path))
	return nil
}

func executePostgresStatements(ctx context.Context, tx *sql.Tx, content, label string) error {
	for _, statement := range migration.SplitPostgresStatements(content) {
		if strings.TrimSpace(statement) == "" {
			continue
		}
		if _, err := tx.ExecContext(ctx, statement); err != nil {
			return fmt.Errorf("execute %s: %w; SQL: %.200s", label, err, statement)
		}
	}
	return nil
}

func verifyRebaseline(ctx context.Context, tx *sql.Tx, securityCount, reportCount int64) error {
	checks := map[string]int64{
		"ods.security_registry":               securityCount,
		"ods.research_report_download_record": reportCount,
	}
	for relation, expected := range checks {
		actual, err := exactCount(ctx, tx, relation)
		if err != nil {
			return err
		}
		if actual != expected {
			return fmt.Errorf("%s row count changed: %d -> %d", relation, expected, actual)
		}
	}
	for _, relation := range []string{
		"govern.data_source_registry",
		"govern.macro_series_registry",
		"ods.macro_indicator_daily",
		"ods.security_valuation_daily",
		"ods.earnings_consensus_snapshot",
	} {
		exists, err := relationExists(ctx, tx, relation)
		if err != nil {
			return err
		}
		if !exists {
			return fmt.Errorf("required relation missing: %s", relation)
		}
	}
	oldExists, err := relationExists(ctx, tx, "ods.market_observation_daily")
	if err != nil {
		return err
	}
	if oldExists {
		return errors.New("legacy market observation table still exists")
	}
	for _, spec := range sourceTables {
		exists, err := relationExists(ctx, tx, spec.relation)
		if err != nil || !exists {
			if err != nil {
				return err
			}
			continue
		}
		columnType, err := sourceColumnType(ctx, tx, spec.relation)
		if err != nil {
			return err
		}
		if columnType != "smallint" {
			return fmt.Errorf("%s.source type is %s, want smallint", spec.relation, columnType)
		}
	}
	return nil
}

func die(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "schemaops: "+format+"\n", args...)
	os.Exit(1)
}

func init() {
	sort.Slice(sourceTables, func(i, j int) bool {
		return sourceTables[i].relation < sourceTables[j].relation
	})
}

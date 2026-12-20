package dao_test

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/controller"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/service"
	"github.com/jackc/pgx/v5"
	"gorm.io/driver/postgres"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestUSRiskJournalPostgres(t *testing.T) {
	dsn := os.Getenv("PHOENIXA_USRISK_TEST_DSN")
	if dsn == "" {
		t.Skip("isolated US risk test DSN required")
	}
	cfg, e := pgx.ParseConfig(dsn)
	if e != nil {
		t.Fatal(e)
	}
	if !strings.HasPrefix(cfg.Database, "macro_release_test_us_") || !strings.HasPrefix(cfg.Host, "/") || !strings.Contains(cfg.Host, "/logs/") {
		t.Fatal("requires private workspace Unix-socket test database")
	}
	db, e := gorm.Open(postgres.New(postgres.Config{DSN: dsn, PreferSimpleProtocol: true}), &gorm.Config{Logger: logger.Default.LogMode(logger.Silent)})
	if e != nil {
		t.Fatal(e)
	}
	sqlDB, _ := db.DB()
	defer sqlDB.Close()
	sqlDB.SetMaxOpenConns(12)
	if e = db.Exec(`CREATE SCHEMA govern;CREATE SCHEMA ods;CREATE TABLE govern.data_source_registry(source_id smallint PRIMARY KEY,source_code varchar(32) UNIQUE NOT NULL,display_name varchar(64) NOT NULL,enabled boolean NOT NULL DEFAULT true);INSERT INTO govern.data_source_registry VALUES(1,'eastmoney','Eastmoney',true),(11,'fred','FRED',true);`).Error; e != nil {
		t.Fatal(e)
	}
	for _, name := range []string{"0020_macro_risk_release_journal.sql", "0021_us_risk_observation_journal.sql", "0022_us_risk_daily_state.sql", "0023_us_risk_event_notice.sql", "0024_ft_yield_published_change.sql", "0025_macro_change_and_employment.sql", "0026_cfi_dollar_source.sql", "0027_fed_policy_facts.sql", "0028_us_high_yield_spread.sql"} {
		b, x := os.ReadFile("../../migrations/postgresql/security/" + name)
		if x != nil {
			t.Fatal(x)
		}
		if x = db.Exec(string(b)).Error; x != nil {
			t.Fatal(x)
		}
	}
	content, e := os.ReadFile(os.Getenv("PHOENIXA_USRISK_TEST_FIXTURE"))
	t.Run("CFI registry migration is idempotent and rejects occupied identity", func(t *testing.T) {
		b, err := os.ReadFile("../../migrations/postgresql/security/0026_cfi_dollar_source.sql")
		if err != nil {
			t.Fatal(err)
		}
		if err = db.Exec(string(b)).Error; err != nil {
			t.Fatal("retry changed registry", err)
		}
		err = db.Transaction(func(tx *gorm.DB) error {
			if err := tx.Exec("UPDATE govern.data_source_registry SET source_code='occupied' WHERE source_id=21").Error; err != nil {
				return err
			}
			return tx.Exec(string(b)).Error
		})
		if err == nil || !strings.Contains(err.Error(), "CFI source identity conflicts") {
			t.Fatal("registry collision overwritten", err)
		}
	})
	if e != nil {
		t.Fatal(e)
	}
	var fixture struct {
		Observations []model.USRiskObservation `json:"observations"`
		Releases     []model.MacroRiskRelease  `json:"releases"`
	}
	if e = json.Unmarshal(content, &fixture); e != nil {
		t.Fatal(e)
	}
	if len(fixture.Observations) < 9 || len(fixture.Releases) != 12 {
		t.Fatal("incomplete observed source fixture")
	}
	d := dao.NewDomainObservationDaoWithDB("us_risk_test", db)
	ctx := context.Background()
	clear := func() {
		if x := db.Exec("TRUNCATE dwd.macro_change_cursor,dwd.us_risk_event_notice,dwd.us_risk_notice,dwd.us_risk_daily_state,ods.us_risk_observation,ods.macro_risk_release").Error; x != nil {
			t.Fatal(x)
		}
	}
	prepare := func(row model.USRiskObservation, at time.Time) model.USRiskObservation {
		row.FirstSeenAt = at
		if x := service.PrepareUSRiskObservation(&row, time.Now()); x != nil {
			t.Fatal(x)
		}
		return row
	}

	if path := os.Getenv("PHOENIXA_USRISK_FT_FIXTURE"); path != "" {
		t.Run("actual_ft_published_change_storage_and_reversions", func(t *testing.T) {
			clear()
			defer clear()
			content, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			var input []model.USRiskObservation
			if err = json.Unmarshal(content, &input); err != nil || len(input) != 2 {
				t.Fatalf("FT fixture %v", err)
			}
			clock := time.Now().Add(-4 * time.Second)
			rows := make([]model.USRiskObservation, len(input))
			for i, row := range input {
				rows[i] = prepare(row, clock)
			}
			if n, err := d.SaveUSRiskObservations(ctx, rows); n != 2 || err != nil {
				t.Fatalf("FT insert: %d %v", n, err)
			}
			got, err := d.USRiskObservations(ctx, "US10Y", "quote", "2010-01-01", time.Now(), 50, 0, true)
			if err != nil || len(got) != 1 || got[0].Source != "ft" || got[0].PublishedDayChangePP == nil || *got[0].PublishedDayChangePP != -.017 || got[0].BaselineValue != nil {
				t.Fatalf("FT SQL roundtrip: %+v %v", got, err)
			}
			first := got[0]
			revision := first
			pp := -.018
			revision.PublishedDayChangePP = &pp
			revision = prepare(revision, clock.Add(time.Second))
			reversion := prepare(first, clock.Add(2*time.Second))
			if n, err := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{revision, reversion}); n != 2 || err != nil {
				t.Fatalf("FT revision/reversion: %d %v", n, err)
			}
			unchanged := prepare(reversion, clock.Add(3*time.Second))
			if n, err := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{unchanged}); n != 0 || err != nil {
				t.Fatalf("FT unchanged duplicate: %d %v", n, err)
			}
			got, err = d.USRiskObservations(ctx, "US10Y", "quote", "2010-01-01", time.Now(), 50, 0, false)
			if err != nil || len(got) != 3 || *got[1].PublishedDayChangePP != -.018 || *got[2].PublishedDayChangePP != -.017 {
				t.Fatalf("FT history %+v %v", got, err)
			}
			for _, invalid := range []string{"'NaN'::numeric", "'Infinity'::numeric", "'-Infinity'::numeric"} {
				if err = db.Exec("UPDATE ods.us_risk_observation SET published_day_change_pp="+invalid+" WHERE observation_id=?", first.ObservationID).Error; err == nil {
					t.Fatal("database accepted nonfinite day change")
				}
			}
			if err = db.Exec("UPDATE ods.us_risk_observation SET frequency='daily',source_at=NULL WHERE observation_id=?", first.ObservationID).Error; err == nil {
				t.Fatal("database accepted quote day change on daily row")
			}
			if err = db.Exec("UPDATE ods.us_risk_observation SET published_day_change_pp=NULL WHERE observation_id=?", first.ObservationID).Error; err != nil {
				t.Fatal(err)
			}
		})
	}

	sample := fixture.Observations[0]
	history := func(at time.Time) []model.USRiskObservation {
		x, err := d.USRiskObservations(ctx, sample.Metric, "", "2010-01-01", at, 5000, 0, false)
		if err != nil {
			t.Fatal(err)
		}
		return x
	}
	t.Run("revisions_reversions_retries_and_late_ingestion", func(t *testing.T) {
		clear()
		clock := time.Now()
		a := sample
		a.Value = 100
		a = prepare(a, clock.Add(-3*time.Second))
		b := a
		b.Value = 99
		b = prepare(b, clock.Add(-2*time.Second))
		c := a
		c = prepare(c, clock.Add(-time.Second))
		if n, x := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{a, b, c}); x != nil || n != 3 {
			t.Fatalf("versions %d %v", n, x)
		}
		if n, x := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{b}); x != nil || n != 0 {
			t.Fatalf("retry %d %v", n, x)
		}
		unchanged := prepare(c, clock)
		if n, x := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{unchanged}); x != nil || n != 0 {
			t.Fatalf("unchanged %d %v", n, x)
		}
		if len(history(clock.Add(-time.Second))) != 0 {
			t.Fatal("backdated captured data leaked before server ingestion")
		}
		rows := history(time.Now())
		if len(rows) != 3 || rows[2].Value != 100 {
			t.Fatal("reversion lost")
		}
	})
	t.Run("concurrent_duplicate_commit_once", func(t *testing.T) {
		clear()
		row := prepare(sample, time.Now().Add(-time.Second))
		var wg sync.WaitGroup
		counts := make(chan int, 8)
		errs := make(chan error, 8)
		for i := 0; i < 8; i++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				n, x := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{row})
				counts <- n
				errs <- x
			}()
		}
		wg.Wait()
		close(counts)
		close(errs)
		n := 0
		for count := range counts {
			n += count
		}
		for x := range errs {
			if x != nil {
				t.Fatal(x)
			}
		}
		if n != 1 || len(history(time.Now())) != 1 {
			t.Fatal("duplicate writes")
		}
	})
	t.Run("atomic_conflict_rollback", func(t *testing.T) {
		clear()
		clock := time.Now().Add(-time.Second)
		var options []model.USRiskObservation
		for _, row := range fixture.Observations[:5] {
			options = append(options, prepare(row, clock))
		}
		sort.Slice(options, func(i, j int) bool { return options[i].StreamKey < options[j].StreamKey })
		first, last := options[0], options[len(options)-1]
		if _, x := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{last}); x != nil {
			t.Fatal(x)
		}
		conflict := last
		conflict.Value++
		conflict = prepare(conflict, clock)
		if n, x := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{first, conflict}); n != 0 || !errors.Is(x, model.ErrUSRiskCaptureConflict) {
			t.Fatalf("rollback %d %v", n, x)
		}
		var count int64
		db.Model(&model.USRiskObservation{}).Count(&count)
		if count != 1 {
			t.Fatal("partially committed batch")
		}
	})
	t.Run("latest_uses_source_time_not_delayed_arrival_and_frozen_pages", func(t *testing.T) {
		clear()
		clock := time.Now()
		old := prepare(sample, clock.Add(-time.Second))
		newer := sample
		stamp := newer.SourceAt.Add(time.Minute)
		newer.SourceAt = &stamp
		newer = prepare(newer, clock.Add(-2*time.Second))
		if _, x := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{newer, old}); x != nil {
			t.Fatal(x)
		}
		frozen := time.Now()
		rows, x := d.USRiskObservations(ctx, sample.Metric, "", "2010-01-01", frozen, 5000, 0, true)
		if x != nil || len(rows) != 1 || !rows[0].SourceAt.Equal(stamp) {
			t.Fatalf("latest ordering %v", x)
		}
		late := sample
		late.Value++
		late = prepare(late, clock)
		if _, x := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{late}); x != nil {
			t.Fatal(x)
		}
		if len(history(frozen)) != 2 {
			t.Fatal("late prepared write shifted frozen pages")
		}
	})
	t.Run("zero_negative_yields_and_database_constraints", func(t *testing.T) {
		clear()
		clock := time.Now()
		var rates []model.USRiskObservation
		for i, value := range []float64{0, -.1} {
			r := model.USRiskObservation{Metric: "US2Y", Source: "fred", ProviderIdentity: "DGS2", Frequency: "daily", ObservationDate: "2026-10-16", Unit: "percent", Value: value}
			rates = append(rates, prepare(r, clock.Add(time.Duration(i-2)*time.Second)))
		}
		if n, x := d.SaveUSRiskObservations(ctx, rates); n != 2 || x != nil {
			t.Fatalf("signed yields %d %v", n, x)
		}
		for _, value := range []string{"NaN", "Infinity", "-Infinity"} {
			if db.Exec("UPDATE ods.us_risk_observation SET value=?::numeric", value).Error == nil {
				t.Fatal("accepted nonfinite")
			}
		}
		if db.Exec("UPDATE ods.us_risk_observation SET observation_date='2026-02-30'").Error == nil {
			t.Fatal("accepted impossible date")
		}
		if db.Exec("UPDATE ods.us_risk_observation SET unit='usd_per_share'").Error == nil {
			t.Fatal("accepted wrong database unit")
		}
	})
	t.Run("source_registry_collision_does_not_overwrite_existing_identity", func(t *testing.T) {
		migration, x := os.ReadFile("../../migrations/postgresql/security/0021_us_risk_observation_journal.sql")
		if x != nil {
			t.Fatal(x)
		}
		x = db.Transaction(func(tx *gorm.DB) error {
			if e := tx.Exec("UPDATE govern.data_source_registry SET source_code='occupied' WHERE source_id=18").Error; e != nil {
				return e
			}
			return tx.Exec(string(migration)).Error
		})
		if x == nil || !strings.Contains(x.Error(), "US risk source identity conflicts") {
			t.Fatalf("source identity guard missing: %v", x)
		}
	})
	testUSRiskDailyStorage(t, d, db)
	testUSRiskEventStorage(t, d, db)
	testFedPolicyEventStorage(t, d, db)
	testUSMacroChangeStorage(t, d, db)
	t.Run("actual_source_http_post_sql_get_and_aegis_route", func(t *testing.T) {
		clear()
		ctrl := &controller.DomainObservationController{Svc: &service.DomainObservationService{Dao: d}}
		mux := http.NewServeMux()
		mux.HandleFunc("POST /api/v2/us-risk/observations/upsert", ctrl.UpsertUSRiskObservations)
		mux.HandleFunc("GET /api/v2/us-risk/observations/latest", ctrl.LatestUSRiskObservations)
		mux.HandleFunc("GET /api/v2/us-risk/observations", ctrl.QueryUSRiskObservations)
		mux.HandleFunc("POST /api/v2/us-risk/daily-states", ctrl.SaveUSRiskDaily)
		mux.HandleFunc("GET /api/v2/us-risk/daily-states/latest", ctrl.QueryUSRiskDaily)
		mux.HandleFunc("GET /api/v2/us-risk/notices", ctrl.QueryUSRiskNotices)
		mux.HandleFunc("POST /api/v2/us-risk/events", ctrl.SaveUSRiskEvents)
		mux.HandleFunc("GET /api/v2/us-risk/events", ctrl.QueryUSRiskEvents)
		mux.HandleFunc("POST /api/v2/macro-risk/releases/upsert", ctrl.UpsertMacroRiskReleases)
		mux.HandleFunc("GET /api/v2/macro-risk/releases", ctrl.QueryMacroRiskReleases)
		server := httptest.NewServer(mux)
		defer server.Close()
		post := func(path string, body any) {
			b, _ := json.Marshal(body)
			response, x := http.Post(server.URL+path, "application/json", bytes.NewReader(b))
			if x != nil {
				t.Fatal(x)
			}
			defer response.Body.Close()
			payload, _ := io.ReadAll(response.Body)
			if response.StatusCode != 200 {
				t.Fatalf("HTTP %s %d %s", path, response.StatusCode, payload)
			}
		}
		post("/api/v2/us-risk/observations/upsert", fixture.Observations)
		post("/api/v2/macro-risk/releases/upsert", fixture.Releases)
		command := exec.Command(os.Getenv("PHOENIXA_USRISK_PYTHON"), os.Getenv("PHOENIXA_USRISK_VERIFY_SCRIPT"), "--root", os.Getenv("PHOENIXA_USRISK_REPO_ROOT"), "--phoenixa-url", server.URL, "--output", os.Getenv("PHOENIXA_USRISK_VERIFY_OUTPUT"))
		output, x := command.CombinedOutput()
		if x != nil {
			t.Fatalf("actual Aegis route failed: %v\n%s", x, output)
		}
		t.Log(string(output))
		if script := os.Getenv("PHOENIXA_US_DAILY_VERIFY_SCRIPT"); script != "" {
			cmd := exec.Command(os.Getenv("PHOENIXA_USRISK_PYTHON"), script, "--root", os.Getenv("PHOENIXA_USRISK_REPO_ROOT"), "--phoenixa-url", server.URL, "--output", os.Getenv("PHOENIXA_US_DAILY_VERIFY_OUTPUT"))
			got, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("daily runtime HTTP failed: %v\n%s", err, got)
			}
			t.Log(string(got))
		}
		if output := os.Getenv("PHOENIXA_US_EVENT_VERIFY_OUTPUT"); output != "" {
			script := os.Getenv("PHOENIXA_USRISK_REPO_ROOT") + "/app/projects/aegis/tools/verify_us_event_runtime.py"
			cmd := exec.Command(os.Getenv("PHOENIXA_USRISK_PYTHON"), script, "--root", os.Getenv("PHOENIXA_USRISK_REPO_ROOT"), "--phoenixa-url", server.URL, "--output", output)
			got, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("event runtime HTTP failed: %v\n%s", err, got)
			}
			t.Log(string(got))
		}
		if output := os.Getenv("PHOENIXA_US_DAILY_HISTORY_OUTPUT"); output != "" {
			clear()
			post("/api/v2/us-risk/observations/upsert", fixture.Observations)
			post("/api/v2/macro-risk/releases/upsert", fixture.Releases)
			script := os.Getenv("PHOENIXA_USRISK_REPO_ROOT") + "/app/projects/aegis/tools/verify_us_daily_history.py"
			cmd := exec.Command(os.Getenv("PHOENIXA_USRISK_PYTHON"), script, "--root", os.Getenv("PHOENIXA_USRISK_REPO_ROOT"), "--phoenixa-url", server.URL, "--output", output)
			got, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("retained actual daily history HTTP failed: %v\n%s", err, got)
			}
			t.Log(string(got))
		}
		if path := os.Getenv("PHOENIXA_USRISK_FT_FIXTURE"); path != "" {
			clear()
			post("/api/v2/us-risk/observations/upsert", fixture.Observations)
			post("/api/v2/macro-risk/releases/upsert", fixture.Releases)
			content, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			var rows []model.USRiskObservation
			if err = json.Unmarshal(content, &rows); err != nil {
				t.Fatal(err)
			}
			post("/api/v2/us-risk/observations/upsert", rows)
			script := os.Getenv("PHOENIXA_USRISK_REPO_ROOT") + "/app/projects/aegis/tools/verify_us_ft_runtime.py"
			cmd := exec.Command(os.Getenv("PHOENIXA_USRISK_PYTHON"), script, "--root", os.Getenv("PHOENIXA_USRISK_REPO_ROOT"), "--phoenixa-url", server.URL, "--output", os.Getenv("PHOENIXA_USRISK_FT_OUTPUT"))
			got, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("actual FT HTTP verification: %v\n%s", err, got)
			}
			t.Log(string(got))
		}
		if path := os.Getenv("PHOENIXA_EMPLOYMENT_FIXTURE"); path != "" {
			script := os.Getenv("PHOENIXA_USRISK_REPO_ROOT") + "/app/projects/aegis/tools/verify_employment_runtime.py"
			cmd := exec.Command(os.Getenv("PHOENIXA_USRISK_PYTHON"), script, "--root", os.Getenv("PHOENIXA_USRISK_REPO_ROOT"), "--phoenixa-url", server.URL, "--fixture", path, "--output", os.Getenv("PHOENIXA_EMPLOYMENT_OUTPUT"))
			got, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("actual employment sink/SQL/API verification: %v\n%s", err, got)
			}
			t.Log(string(got))
		}
		if path := os.Getenv("PHOENIXA_DXY_FIXTURE"); path != "" {
			script := os.Getenv("PHOENIXA_USRISK_REPO_ROOT") + "/app/projects/aegis/tools/verify_us_dxy_runtime.py"
			cmd := exec.Command(os.Getenv("PHOENIXA_USRISK_PYTHON"), script, "--root", os.Getenv("PHOENIXA_USRISK_REPO_ROOT"), "--phoenixa-url", server.URL, "--fixture", path, "--output", os.Getenv("PHOENIXA_DXY_OUTPUT"))
			got, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("actual DXY sink/SQL/API verification: %v\n%s", err, got)
			}
			t.Log(string(got))
		}
		if path := os.Getenv("PHOENIXA_MACRO_CONTEXT_FIXTURE"); path != "" {
			script := os.Getenv("PHOENIXA_USRISK_REPO_ROOT") + "/app/projects/aegis/tools/verify_macro_context_runtime.py"
			cmd := exec.Command(os.Getenv("PHOENIXA_USRISK_PYTHON"), script, "--root", os.Getenv("PHOENIXA_USRISK_REPO_ROOT"), "--phoenixa-url", server.URL, "--fixture", path, "--output", os.Getenv("PHOENIXA_MACRO_CONTEXT_OUTPUT"))
			got, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("actual macro context sink/SQL/API verification: %v\n%s", err, got)
			}
			t.Log(string(got))
		}
		if path := os.Getenv("PHOENIXA_POLICY_FIXTURE"); path != "" {
			script := os.Getenv("PHOENIXA_USRISK_REPO_ROOT") + "/app/projects/aegis/tools/verify_fed_policy_runtime.py"
			cmd := exec.Command(os.Getenv("PHOENIXA_USRISK_PYTHON"), script, "--root", os.Getenv("PHOENIXA_USRISK_REPO_ROOT"), "--phoenixa-url", server.URL, "--fixture", path, "--output", os.Getenv("PHOENIXA_POLICY_OUTPUT"))
			got, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("actual FOMC sink/SQL/API verification: %v\n%s", err, got)
			}
			t.Log(string(got))
		}
	})
}

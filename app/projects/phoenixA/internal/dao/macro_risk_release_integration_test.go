package dao_test

import (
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
	"net/http/httptest"
	"os"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestMacroReleaseJournalPostgres(t *testing.T) {
	dsn := os.Getenv("PHOENIXA_RELEASE_TEST_DSN")
	if dsn == "" {
		t.Skip("set PHOENIXA_RELEASE_TEST_DSN for isolated journal integration")
	}
	cfg, err := pgx.ParseConfig(dsn)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(cfg.Database, "macro_release_test") || !strings.HasPrefix(cfg.Host, "/") || !strings.Contains(cfg.Host, "/logs/") {
		t.Fatal("release integration requires a dedicated workspace Unix-socket test database")
	}
	db, err := gorm.Open(postgres.New(postgres.Config{DSN: dsn, PreferSimpleProtocol: true}), &gorm.Config{Logger: logger.Default.LogMode(logger.Silent)})
	if err != nil {
		t.Fatal(err)
	}
	sqlDB, _ := db.DB()
	defer sqlDB.Close()
	sqlDB.SetMaxOpenConns(12)
	if err = db.Exec(`CREATE SCHEMA govern;CREATE SCHEMA ods;
 CREATE TABLE govern.data_source_registry(source_id smallint PRIMARY KEY,source_code varchar(32) UNIQUE NOT NULL,display_name varchar(64) NOT NULL,enabled boolean NOT NULL DEFAULT true);`).Error; err != nil {
		t.Fatal(err)
	}
	migration, err := os.ReadFile("../../migrations/postgresql/security/0020_macro_risk_release_journal.sql")
	if err != nil {
		t.Fatal(err)
	}
	if err = db.Exec(string(migration)).Error; err != nil {
		t.Fatal(err)
	}
	d := dao.NewDomainObservationDaoWithDB("macro_release_test", db)
	if err := db.Exec(`INSERT INTO govern.data_source_registry(source_id,source_code,display_name) VALUES (1,'eastmoney','Eastmoney'),(11,'fred','FRED')`).Error; err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	planned := time.Date(2026, 10, 14, 12, 30, 0, 0, time.UTC)
	now := time.Now().UTC()
	number := func(v float64) *float64 { return &v }
	capture := func(metric string, at time.Time, value *float64) model.MacroRiskRelease {
		period := "2026-09"
		r := model.MacroRiskRelease{Metric: metric, Source: "baidu", ScheduledAt: planned,
			FirstSeenAt: at, Actual: value, Consensus: number(.2), Previous: number(-.4), ReferencePeriod: &period}
		if err := service.PrepareMacroRiskRelease(&r, now); err != nil {
			t.Fatal(err)
		}
		return r
	}
	clear := func() {
		if e := db.Exec("TRUNCATE ods.macro_risk_release").Error; e != nil {
			t.Fatal(e)
		}
	}
	query := func(at time.Time) []model.MacroRiskRelease {
		x, e := d.MacroRiskReleases(ctx, planned.Add(-time.Hour), at, 5000, 0)
		if e != nil {
			t.Fatal(e)
		}
		return x
	}
	t.Run("combined release retains separate reference months", func(t *testing.T) {
		clear()
		a := capture("CPI_HEADLINE_MOM_SA", planned.Add(time.Second), number(.1))
		b := a
		older, newer := "2026-08", "2026-09"
		a.ReferencePeriod, b.ReferencePeriod = &older, &newer
		b.Actual = number(.4)
		for _, r := range []*model.MacroRiskRelease{&a, &b} {
			if err := service.PrepareMacroRiskRelease(r, now); err != nil {
				t.Fatal(err)
			}
		}
		if n, err := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{a, b}); err != nil || n != 2 {
			t.Fatalf("two reference months sharing a publication/capture time: inserted=%d error=%v", n, err)
		}
		if n, err := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{b, a}); err != nil || n != 0 {
			t.Fatalf("combined release retry: inserted=%d error=%v", n, err)
		}
		if len(query(time.Now().UTC())) != 2 {
			t.Fatal("one reference month overwritten")
		}
	})
	t.Run("independent publishers coexist without replacing historical source", func(t *testing.T) {
		clear()
		a := capture("CPI_HEADLINE_YOY_NSA", planned.Add(time.Second), number(3.7))
		b := a
		b.Source = "eastmoney"
		if err := service.PrepareMacroRiskRelease(&b, now); err != nil {
			t.Fatal(err)
		}
		c := capture("CPI_CORE_YOY_NSA", planned.Add(time.Second), number(2.6))
		c.Source = "fred"
		if err := service.PrepareMacroRiskRelease(&c, now); err != nil {
			t.Fatal(err)
		}
		if n, err := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{a, b, c}); err != nil || n != 3 {
			t.Fatalf("save %d %v", n, err)
		}
		rows := query(time.Now().UTC())
		if len(rows) != 3 || a.EventKey != b.EventKey || a.ObservationID == b.ObservationID {
			t.Fatal("publisher facts merged", rows)
		}
	})
	t.Run("zero negative revisions reversions retries and asof", func(t *testing.T) {
		clear()
		pre := capture("CPI_CORE_MOM_SA", planned.Add(-time.Minute), nil)
		first := capture("CPI_CORE_MOM_SA", planned.Add(time.Second), number(0))
		if n, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{pre, first}); e != nil || n != 2 {
			t.Fatalf("save %d %v", n, e)
		}
		unchanged := capture(first.Metric, planned.Add(2*time.Second), number(0))
		if n, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{unchanged}); e != nil || n != 0 {
			t.Fatalf("unchanged %d %v", n, e)
		}
		revision := capture(first.Metric, planned.Add(3*time.Second), number(.3))
		revert := capture(first.Metric, planned.Add(4*time.Second), number(0))
		if n, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{revision, revert}); e != nil || n != 2 {
			t.Fatalf("revision %d %v", n, e)
		}
		if n, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{revision}); e != nil || n != 0 {
			t.Fatalf("old exact retry %d %v", n, e)
		}
		if len(query(planned.Add(10*time.Second))) != 0 {
			t.Fatal("late-ingested record leaked into earlier asof")
		}
		rows := query(time.Now().UTC().Add(time.Second))
		if len(rows) != 4 || rows[1].Actual == nil || *rows[1].Actual != 0 || *rows[1].Previous != -.4 {
			t.Fatal("lost zero/negative/version")
		}
		if rows[1].ObservationID != first.ObservationID || !rows[1].FirstSeenAt.Equal(first.FirstSeenAt) {
			t.Fatal("unchanged poll rewrote first capture")
		}
		b, _ := json.Marshal(rows[1])
		if !strings.Contains(string(b), `"source":"baidu"`) {
			t.Fatal("database sourceID failed JSON roundtrip")
		}
	})
	t.Run("identical prefilled zero confirmed after schedule", func(t *testing.T) {
		clear()
		a := capture("CPI_CORE_MOM_SA", planned.Add(-time.Second), number(0))
		b := capture(a.Metric, planned.Add(time.Second), number(0))
		if n, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{a, b}); e != nil || n != 2 {
			t.Fatalf("phase confirmation %d %v", n, e)
		}
	})
	t.Run("negative actual and nullable calendar roundtrip", func(t *testing.T) {
		clear()
		negative := capture("CPI_HEADLINE_MOM_SA", planned.Add(time.Second), number(-.4))
		calendar := capture("CPI_CORE_MOM_SA", planned.Add(-time.Minute), nil)
		calendar.Source = "forexfactory"
		calendar.ReferencePeriod = nil
		if e := service.PrepareMacroRiskRelease(&calendar, now); e != nil {
			t.Fatal(e)
		}
		if n, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{negative, calendar}); e != nil || n != 2 {
			t.Fatalf("save %d %v", n, e)
		}
		rows := query(time.Now().UTC().Add(time.Second))
		if len(rows) != 2 || rows[0].Actual != nil || rows[0].Source != "forexfactory" || *rows[1].Actual != -.4 {
			t.Fatal("negative/calendar fact did not roundtrip")
		}
	})
	t.Run("concurrent duplicate commits exactly once", func(t *testing.T) {
		clear()
		row := capture("CPI_CORE_MOM_SA", planned.Add(time.Second), number(.3))
		var wg sync.WaitGroup
		counts := make(chan int, 8)
		errs := make(chan error, 8)
		for i := 0; i < 8; i++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				n, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{row})
				counts <- n
				errs <- e
			}()
		}
		wg.Wait()
		close(counts)
		close(errs)
		n := 0
		for value := range counts {
			n += value
		}
		for e := range errs {
			if e != nil {
				t.Fatal(e)
			}
		}
		if n != 1 || len(query(time.Now().UTC().Add(time.Second))) != 1 {
			t.Fatal("concurrent duplicate/retry lost atomicity")
		}
	})
	t.Run("conflict rolls back earlier rows in same batch", func(t *testing.T) {
		clear()
		var options []model.MacroRiskRelease
		for _, m := range []string{"CPI_CORE_MOM_SA", "CPI_HEADLINE_MOM_SA", "CPI_CORE_YOY_NSA", "CPI_HEADLINE_YOY_NSA"} {
			options = append(options, capture(m, planned.Add(time.Second), number(0)))
		}
		sort.Slice(options, func(i, j int) bool { return options[i].EventKey < options[j].EventKey })
		first, last := options[0], options[len(options)-1]
		if _, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{last}); e != nil {
			t.Fatal(e)
		}
		conflict := capture(last.Metric, last.FirstSeenAt, number(.5))
		if n, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{first, conflict}); n != 0 || !errors.Is(e, model.ErrMacroReleaseCaptureConflict) {
			t.Fatalf("conflict not atomic: %d %v", n, e)
		}
		if len(query(time.Now().UTC().Add(time.Second))) != 1 {
			t.Fatal("partial batch persisted after conflict")
		}
	})
	t.Run("asof waits for an already stamped uncommitted writer", func(t *testing.T) {
		clear()
		tx := db.Begin()
		defer tx.Rollback()
		if e := tx.Exec("SELECT pg_advisory_xact_lock(70861018)").Error; e != nil {
			t.Fatal(e)
		}
		row := capture("CPI_CORE_MOM_SA", planned.Add(time.Second), number(.3))
		row.ReceivedAt = time.Now().UTC().Truncate(time.Microsecond)
		if e := tx.Create(&row).Error; e != nil {
			t.Fatal(e)
		}
		asof := time.Now().UTC()
		bounded, cancel := context.WithTimeout(ctx, 3*time.Second)
		defer cancel()
		type result struct {
			rows []model.MacroRiskRelease
			err  error
		}
		done := make(chan result, 1)
		go func() {
			rows, e := d.MacroRiskReleases(bounded, planned.Add(-time.Hour), asof, 5000, 0)
			done <- result{rows, e}
		}()
		select {
		case <-done:
			t.Fatal("query skipped the uncommitted writer")
		case <-time.After(30 * time.Millisecond):
		}
		if e := tx.Commit().Error; e != nil {
			t.Fatal(e)
		}
		r := <-done
		if r.err != nil || len(r.rows) != 1 {
			t.Fatalf("asof lost pre-existing writer: %v, rows=%d", r.err, len(r.rows))
		}
	})
	t.Run("database rejects nonfinite values", func(t *testing.T) {
		for _, value := range []string{"NaN", "Infinity", "-Infinity"} {
			if db.Exec("UPDATE ods.macro_risk_release SET actual = ?::numeric", value).Error == nil {
				t.Fatalf("database accepted %s", value)
			}
		}
	})
	t.Run("registry migration cannot replace an occupied identity", func(t *testing.T) {
		e := db.Transaction(func(tx *gorm.DB) error {
			if x := tx.Exec("UPDATE govern.data_source_registry SET source_code='occupied' WHERE source_id=16").Error; x != nil {
				return x
			}
			return tx.Exec(string(migration)).Error
		})
		if e == nil || !strings.Contains(e.Error(), "CPI source identity conflicts") {
			t.Fatalf("source identity collision not rejected: %v", e)
		}
	})
	t.Run("real handlers commit and query then export to Aegis", func(t *testing.T) {
		clear()
		clock := time.Now().UTC()
		planned := clock.Truncate(time.Second).Add(-time.Minute)
		body, _ := json.Marshal([]map[string]any{
			{"metric": "CPI_CORE_MOM_SA", "source": "baidu", "unit": "percent", "scheduled_at": planned,
				"first_seen_at": planned.Add(-time.Minute), "consensus": .2, "previous": -.4},
			{"metric": "CPI_CORE_MOM_SA", "source": "baidu", "unit": "percent", "scheduled_at": planned,
				"first_seen_at": clock.Add(-time.Second), "actual": 0, "consensus": .2, "previous": -.4},
		})
		ctrl := &controller.DomainObservationController{Svc: &service.DomainObservationService{Dao: d}}
		w := httptest.NewRecorder()
		req := httptest.NewRequest("POST", "/api/v2/macro-risk/releases/upsert", strings.NewReader(string(body)))
		ctrl.UpsertMacroRiskReleases(w, req)
		if w.Code != 200 || !strings.Contains(w.Body.String(), `"inserted":2`) {
			t.Fatalf("HTTP save %d %s", w.Code, w.Body.String())
		}
		w = httptest.NewRecorder()
		req = httptest.NewRequest("GET", "/api/v2/macro-risk/releases", nil)
		ctrl.QueryMacroRiskReleases(w, req)
		if w.Code != 200 {
			t.Fatalf("HTTP read %d %s", w.Code, w.Body.String())
		}
		var response struct {
			Data []model.MacroRiskRelease `json:"data"`
		}
		if e := json.Unmarshal(w.Body.Bytes(), &response); e != nil {
			t.Fatal(e)
		}
		if len(response.Data) != 2 || response.Data[1].Actual == nil || *response.Data[1].Actual != 0 {
			t.Fatal("HTTP lost zero/version")
		}
		exportBytes := append([]byte(nil), w.Body.Bytes()...)
		// Prepare before page one, persist after it: the ingestion stamp must
		// follow the write lock, rather than request preparation.
		late := model.MacroRiskRelease{Metric: "CPI_HEADLINE_MOM_SA", Source: "baidu", ScheduledAt: planned, FirstSeenAt: planned.Add(-time.Minute), Consensus: number(.1)}
		if e := service.PrepareMacroRiskRelease(&late, time.Now()); e != nil {
			t.Fatal(e)
		}
		w = httptest.NewRecorder()
		req = httptest.NewRequest("GET", "/api/v2/macro-risk/releases?limit=1", nil)
		ctrl.QueryMacroRiskReleases(w, req)
		var page struct {
			Data       []model.MacroRiskRelease `json:"data"`
			AsOf       time.Time                `json:"as_of"`
			HasMore    bool                     `json:"has_more"`
			NextOffset *int                     `json:"next_offset"`
		}
		if e := json.Unmarshal(w.Body.Bytes(), &page); e != nil || len(page.Data) != 1 || !page.HasMore || page.NextOffset == nil || *page.NextOffset != 1 {
			t.Fatal("missing pagination metadata")
		}
		if _, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{late}); e != nil {
			t.Fatal(e)
		}
		w = httptest.NewRecorder()
		req = httptest.NewRequest("GET", "/api/v2/macro-risk/releases?limit=1&offset=1&as_of="+page.AsOf.UTC().Format(time.RFC3339Nano), nil)
		ctrl.QueryMacroRiskReleases(w, req)
		var second struct {
			Data    []model.MacroRiskRelease `json:"data"`
			HasMore bool                     `json:"has_more"`
		}
		if e := json.Unmarshal(w.Body.Bytes(), &second); e != nil || len(second.Data) != 1 || second.HasMore || second.Data[0].ObservationID != response.Data[1].ObservationID {
			t.Fatal("late backfill shifted frozen pagination")
		}
		if export := os.Getenv("PHOENIXA_RELEASE_TEST_EXPORT_PATH"); export != "" {
			if e := os.WriteFile(export, exportBytes, 0600); e != nil {
				t.Fatal(e)
			}
		}
	})
	if fixturePath := os.Getenv("PHOENIXA_RELEASE_CAPTURE_FIXTURE"); fixturePath != "" {
		t.Run("observed_collector_payload_real_handlers_and_database", func(t *testing.T) {
			clear()
			content, e := os.ReadFile(fixturePath)
			if e != nil {
				t.Fatal(e)
			}
			var fixture struct {
				Captures      []model.MacroRiskRelease `json:"captures"`
				Specification struct {
					OfficialActuals     map[string]float64 `json:"official_actuals"`
					ReferencePeriod     string             `json:"reference_period"`
					NextReferencePeriod string             `json:"next_reference_period"`
				} `json:"specification"`
			}
			if e = json.Unmarshal(content, &fixture); e != nil {
				t.Fatal(e)
			}
			if len(fixture.Captures) == 0 || len(fixture.Specification.OfficialActuals) != 4 {
				t.Fatal("incomplete observed fixture/reference")
			}
			body, _ := json.Marshal(fixture.Captures)
			ctrl := &controller.DomainObservationController{Svc: &service.DomainObservationService{Dao: d}}
			w := httptest.NewRecorder()
			ctrl.UpsertMacroRiskReleases(w, httptest.NewRequest("POST", "/api/v2/macro-risk/releases/upsert", strings.NewReader(string(body))))
			if w.Code != 200 {
				t.Fatalf("collector payload rejected: %d %s", w.Code, w.Body.String())
			}
			w = httptest.NewRecorder()
			ctrl.QueryMacroRiskReleases(w, httptest.NewRequest("GET", "/api/v2/macro-risk/releases", nil))
			if w.Code != 200 {
				t.Fatalf("collector read rejected: %d %s", w.Code, w.Body.String())
			}
			var response struct {
				Data []model.MacroRiskRelease `json:"data"`
			}
			if e = json.Unmarshal(w.Body.Bytes(), &response); e != nil {
				t.Fatal(e)
			}
			actuals, future := map[string]float64{}, 0
			for _, r := range response.Data {
				if r.Source != "baidu" || r.ReferencePeriod == nil {
					continue
				}
				if *r.ReferencePeriod == fixture.Specification.ReferencePeriod && r.Actual != nil {
					actuals[r.Metric] = *r.Actual
				}
				if *r.ReferencePeriod == fixture.Specification.NextReferencePeriod {
					future++
					if r.Actual != nil {
						t.Fatal("future actual fabricated")
					}
				}
			}
			if len(actuals) != 4 || future != 4 {
				t.Fatalf("lost current/future metrics: %v/%d", actuals, future)
			}
			for metric, want := range fixture.Specification.OfficialActuals {
				if actuals[metric] != want {
					t.Fatalf("official %s mismatch", metric)
				}
			}
			if export := os.Getenv("PHOENIXA_RELEASE_CAPTURE_EXPORT_PATH"); export != "" {
				if e = os.WriteFile(export, w.Body.Bytes(), 0600); e != nil {
					t.Fatal(e)
				}
			}
		})
	}
}

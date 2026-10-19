package dao_test

import (
	"context"
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/service"
	"gorm.io/gorm"
	"math"
	"sync"
	"testing"
	"time"
)

// Synthetic clocks remain explicitly isolated from business persistence.
func testUSMacroChangeStorage(t *testing.T, d *dao.DomainObservationDao, db *gorm.DB) {
	ctx := context.Background()
	clock := time.Date(2026, 10, 16, 15, 0, 0, 0, time.UTC)
	clear := func() {
		if e := db.Exec("TRUNCATE dwd.macro_change_cursor,dwd.us_risk_event_notice,dwd.us_risk_notice,dwd.us_risk_daily_state,ods.us_risk_observation,ods.macro_risk_release").Error; e != nil {
			t.Fatal(e)
		}
	}
	quote := func(pp float64, minute int) model.USRiskObservation {
		stamp := clock.Add(time.Duration(minute) * time.Minute)
		r := model.USRiskObservation{Metric: "US10Y", Source: "ft", ProviderIdentity: "US10YT", Frequency: "quote", ObservationDate: stamp.Format("2006-01-02"), SourceAt: &stamp, FirstSeenAt: stamp.Add(time.Millisecond), Value: 4.8, Unit: "percent", PublishedDayChangePP: &pp}
		if e := service.PrepareUSRiskObservation(&r, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{r}); e != nil {
			t.Fatal(e)
		}
		if e := db.Model(&model.USRiskObservation{}).Where("observation_id=?", r.ObservationID).Update("received_at", stamp.Add(2*time.Millisecond)).Error; e != nil {
			t.Fatal(e)
		}
		return r
	}
	input := func(r model.USRiskObservation) model.USRiskEventInput {
		return model.USRiskEventInput{Kind: "MACRO_CHANGE", RulesetVersion: "MACRO_CHANGES_V1", ObservationID: r.ObservationID, EvaluatedAt: r.FirstSeenAt.Add(time.Second)}
	}
	save := func(r model.USRiskObservation) []model.USRiskEventNotice {
		got, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(r)})
		if e != nil {
			t.Fatal(e)
		}
		return got
	}
	t.Run("dollar_index_percent_crossing_upgrade_and_restart", func(t *testing.T) {
		clear()
		// Synthetic observations exercise notification transitions separately
		// from the real retained DXY source capture used by the API replay.
		persist := func(value float64, minute int) model.USRiskObservation {
			stamp := clock.Add(time.Duration(minute) * time.Minute)
			baseline := 100.
			r := model.USRiskObservation{Metric: "DXY", Source: "eastmoney", ProviderIdentity: "100.UDI", Frequency: "quote", Unit: "index_points",
				ObservationDate: stamp.Format("2006-01-02"), SourceAt: &stamp, FirstSeenAt: stamp.Add(time.Millisecond), Value: value, BaselineValue: &baseline, BaselineKind: "previous_close"}
			if e := service.PrepareUSRiskObservation(&r, time.Now()); e != nil {
				t.Fatal(e)
			}
			if _, e := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{r}); e != nil {
				t.Fatal(e)
			}
			if e := db.Model(&model.USRiskObservation{}).Where("observation_id=?", r.ObservationID).Update("received_at", stamp.Add(2*time.Millisecond)).Error; e != nil {
				t.Fatal(e)
			}
			return r
		}
		if len(save(persist(100., 0))) != 0 {
			t.Fatal("initial dollar baseline broadcast")
		}
		for _, step := range []struct {
			value                 float64
			minute, level         int
			transition, direction string
		}{
			{101., 1, 1, "OPEN", "UP"}, {101.5, 2, 2, "UPGRADE", "UP"}, {98.5, 3, 2, "OPEN", "DOWN"},
		} {
			r := persist(step.value, step.minute)
			rows := save(r)
			if len(rows) != 1 || rows[0].Metric != "DXY" || rows[0].Level != step.level || rows[0].Transition != step.transition {
				t.Fatal(rows)
			}
			var fact map[string]any
			json.Unmarshal(rows[0].Evidence, &fact)
			if fact["unit"] != "index_points" || fact["change_unit"] != "percent" || fact["direction"] != step.direction ||
				math.Abs(fact["change_value"].(float64)-(step.value-100)) > 1e-9 || fact["watch_band"] != float64(1) || fact["large_band"] != 1.5 {
				t.Fatal(fact)
			}
			restarted := dao.NewDomainObservationDaoWithDB("dollar-restart", db)
			if got, e := restarted.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(r)}); e != nil || len(got) != 0 {
				t.Fatal("dollar retry repeated", got, e)
			}
		}
	})
	t.Run("macro_initial_baseline_open_upgrade_direction_and_restart", func(t *testing.T) {
		clear()
		if len(save(quote(.05, 0))) != 0 {
			t.Fatal("historical baseline broadcast")
		}
		rows := save(quote(.1, 1))
		if len(rows) != 1 || rows[0].Level != 1 || rows[0].Transition != "OPEN" {
			t.Fatal(rows)
		}
		if len(save(quote(.11, 2))) != 0 {
			t.Fatal("same magnitude repeated")
		}
		rows = save(quote(.2, 3))
		if len(rows) != 1 || rows[0].Level != 2 || rows[0].Transition != "UPGRADE" {
			t.Fatal(rows)
		}
		if err := db.Exec("UPDATE dwd.us_risk_event_notice SET received_at=evaluated_at-interval '1 second' WHERE notice_id=?", rows[0].NoticeID).Error; err == nil {
			t.Fatal("migration removed receipt clock ordering constraint")
		}
		rows = save(quote(-.1, 4))
		if len(rows) != 1 || rows[0].Transition != "OPEN" {
			t.Fatal("downward change missing", rows)
		}
		var evidence map[string]any
		json.Unmarshal(rows[0].Evidence, &evidence)
		if evidence["change_value"] != float64(-10) || evidence["change_unit"] != "bp" || evidence["direction"] != "DOWN" {
			t.Fatal(evidence)
		}
		r := quote(-.2, 5)
		rows = save(r)
		if len(rows) != 1 || rows[0].Transition != "UPGRADE" {
			t.Fatal(rows)
		}
		restarted := dao.NewDomainObservationDaoWithDB("restart", db)
		if rows, e := restarted.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(r)}); e != nil || len(rows) != 0 {
			t.Fatal("restart repeated", rows, e)
		}
	})
	t.Run("macro_concurrent_crossing_commits_once", func(t *testing.T) {
		clear()
		save(quote(.01, 0))
		r := quote(.1, 1)
		var wg sync.WaitGroup
		counts := make(chan int, 6)
		errs := make(chan error, 6)
		for n := 0; n < 6; n++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				rows, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(r)})
				counts <- len(rows)
				errs <- e
			}()
		}
		wg.Wait()
		close(counts)
		close(errs)
		total := 0
		for n := range counts {
			total += n
		}
		for e := range errs {
			if e != nil {
				t.Fatal(e)
			}
		}
		if total != 1 {
			t.Fatal(total)
		}
	})
	t.Run("macro_delayed_same_session_fact_keeps_clocks_and_deduplicates", func(t *testing.T) {
		clear()
		seed := quote(.01, 0)
		save(seed)
		r := quote(.2, 1)
		delayed := input(r)
		delayed.EvaluatedAt = clock.Add(2 * time.Hour)
		rows, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{delayed})
		if e != nil || len(rows) != 1 || rows[0].Level != 2 || rows[0].Transition != "OPEN" {
			t.Fatal("same-session delayed fact missing", rows, e)
		}
		var fact map[string]any
		json.Unmarshal(rows[0].Evidence, &fact)
		sourceAt, clockError := time.Parse(time.RFC3339Nano, fact["source_at"].(string))
		if clockError != nil || !sourceAt.Equal(*r.SourceAt) || fact["source_age_seconds"] != float64(119*60) || fact["change_value"] != float64(20) || fact["source_date"] != r.ObservationDate {
			t.Fatal("delayed fact clocks or units changed", fact)
		}
		restarted := dao.NewDomainObservationDaoWithDB("delayed-restart", db)
		if retry, err := restarted.SaveUSRiskEvents(ctx, []model.USRiskEventInput{delayed}); err != nil || len(retry) != 0 {
			t.Fatal("delayed retry broadcast", retry, err)
		}
		if len(save(quote(.2, 121))) != 0 {
			t.Fatal("same-direction fresh quote repeated the delayed fact")
		}
		if got := save(quote(-.1, 122)); len(got) != 1 || got[0].Level != 1 {
			t.Fatal("opposite-direction crossing missing", got)
		}
	})
	t.Run("macro_prior_session_quote_cannot_consume_current_day_crossing", func(t *testing.T) {
		clear()
		old := quote(.01, 0)
		save(old)
		archive := quote(.2, 1)
		oldInput := input(archive)
		oldInput.EvaluatedAt = clock.Add(72 * time.Hour)
		if rows, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{oldInput}); e != nil || len(rows) != 0 {
			t.Fatal("prior-session archive broadcast", rows, e)
		}
		current := quote(.2, 72*60)
		if rows := save(current); len(rows) != 1 || rows[0].Transition != "OPEN" {
			t.Fatal("archive consumed current source session", rows)
		}
		if rows, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(archive)}); e != nil || len(rows) != 0 {
			t.Fatal("older source observation replayed", rows, e)
		}
	})
	t.Run("macro_initial_delayed_high_is_a_quiet_baseline", func(t *testing.T) {
		clear()
		initial := quote(.2, 0)
		first := input(initial)
		first.EvaluatedAt = clock.Add(3 * time.Hour)
		if rows, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{first}); e != nil || len(rows) != 0 {
			t.Fatal("initial delayed import broadcast", rows, e)
		}
		if len(save(quote(.2, 181))) != 0 {
			t.Fatal("initial high baseline was not retained")
		}
		if rows := save(quote(-.1, 182)); len(rows) != 1 || rows[0].Level != 1 {
			t.Fatal("new opposite-direction fact missing", rows)
		}
	})
	t.Run("macro_cursor_rolls_back_with_rejected_event_batch", func(t *testing.T) {
		clear()
		seed := quote(.01, 0)
		save(seed)
		r := quote(.1, 1)
		invalid := input(r)
		invalid.ObservationID = "not-present"
		if _, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(r), invalid}); e == nil {
			t.Fatal("partial batch accepted")
		}
		if rows := save(r); len(rows) != 1 {
			t.Fatal("cursor committed without notice", rows)
		}
	})
	t.Run("employment_actual_preserves_count_units_and_true_prior", func(t *testing.T) {
		clear()
		planned := clock.Add(-time.Hour)
		forecast := 90.
		actual := 29.
		previous := 133.
		persist := func(a, c *float64, captured time.Time) model.MacroRiskRelease {
			r := model.MacroRiskRelease{Metric: "NFP_PAYROLL_CHANGE_SA", Unit: "thousand_persons", Source: "baidu", ScheduledAt: planned, FirstSeenAt: captured, Actual: a, Consensus: c, Previous: &previous}
			if e := service.PrepareMacroRiskRelease(&r, time.Now()); e != nil {
				t.Fatal(e)
			}
			if _, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{r}); e != nil {
				t.Fatal(e)
			}
			if e := db.Model(&model.MacroRiskRelease{}).Where("observation_id=?", r.ObservationID).Update("received_at", captured.Add(time.Millisecond)).Error; e != nil {
				t.Fatal(e)
			}
			return r
		}
		prior := persist(nil, &forecast, planned.Add(-time.Minute))
		row := persist(&actual, nil, planned.Add(time.Second))
		in := model.USRiskEventInput{Kind: "ECON_ACTUAL", RulesetVersion: "MACRO_RELEASES_V1", ObservationID: row.ObservationID, ConsensusObservationID: &prior.ObservationID, EvaluatedAt: clock}
		rows, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{in})
		if e != nil || len(rows) != 1 {
			t.Fatal(rows, e)
		}
		var fact map[string]any
		json.Unmarshal(rows[0].Evidence, &fact)
		if fact["surprise_value"] != float64(-61) || fact["surprise_pp"] != nil || fact["unit"] != "thousand_persons" || fact["previous"] != float64(133) {
			t.Fatal(fact)
		}
		if rows[0].Asset != "JOBS" || rows[0].Kind != "ECON_RELEASE" {
			t.Fatal(rows[0])
		}
		if rows, e = d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{in}); e != nil || len(rows) != 0 {
			t.Fatal("employment repeated", rows, e)
		}
		previous = 134.
		revision := persist(&actual, nil, planned.Add(3*time.Second))
		in.ObservationID = revision.ObservationID
		rows, e = d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{in})
		if e != nil || len(rows) != 1 || rows[0].Kind != "ECON_UPDATE" {
			t.Fatal("previous-only revision lost", rows, e)
		}
		json.Unmarshal(rows[0].Evidence, &fact)
		if fact["actual"] != float64(29) || fact["previous"] != float64(134) || fact["previous_source_previous"] != float64(133) {
			t.Fatal(fact)
		}
	})
}

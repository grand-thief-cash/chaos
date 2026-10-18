package dao_test

import (
	"context"
	"encoding/json"
	"fmt"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/service"
	"gorm.io/gorm"
	"sync"
	"testing"
	"time"
)

// Availability clocks below are explicitly synthetic private-DB fixtures.
// Actual server receipt on event rows remains real; this is not a live-market replay.
func testUSRiskEventStorage(t *testing.T, d *dao.DomainObservationDao, db *gorm.DB) {
	ctx := context.Background()
	clock := time.Date(2026, 10, 16, 15, 0, 0, 0, time.UTC)
	clear := func() {
		if e := db.Exec("TRUNCATE dwd.macro_change_cursor,dwd.us_risk_event_notice,dwd.us_risk_notice,dwd.us_risk_daily_state,ods.us_risk_observation,ods.macro_risk_release").Error; e != nil {
			t.Fatal(e)
		}
	}
	quote := func(metric string, value float64, at time.Time) model.USRiskObservation {
		baseline := 100.
		o := model.USRiskObservation{Metric: metric, Source: "tencent", ProviderIdentity: map[string]string{"SPX": ".INX", "NDX": ".NDX", "SOXX": "SOXX.OQ"}[metric], Frequency: "quote", ObservationDate: at.Format("2006-01-02"), SourceAt: &at, FirstSeenAt: at.Add(time.Millisecond), Value: value, Unit: "index_points", BaselineValue: &baseline, BaselineKind: "previous_close"}
		if metric == "SOXX" {
			o.Unit = "usd_per_share"
		}
		if e := service.PrepareUSRiskObservation(&o, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{o}); e != nil {
			t.Fatal(e)
		}
		if e := db.Model(&model.USRiskObservation{}).Where("observation_id=?", o.ObservationID).Update("received_at", at.Add(2*time.Millisecond)).Error; e != nil {
			t.Fatal(e)
		}
		return o
	}
	input := func(kind, id string, at time.Time) model.USRiskEventInput {
		i := model.USRiskEventInput{Kind: kind, ObservationID: id, EvaluatedAt: at, RulesetVersion: "R35_EVENT_FACTS_V1"}
		if e := service.PrepareUSRiskEventInput(&i, at); e != nil {
			t.Fatal(e)
		}
		return i
	}
	release := func(actual, consensus *float64, at, planned time.Time) model.MacroRiskRelease {
		row := model.MacroRiskRelease{Metric: "CPI_HEADLINE_MOM_SA", Source: "baidu", ScheduledAt: planned, FirstSeenAt: at, Actual: actual, Consensus: consensus}
		if e := service.PrepareMacroRiskRelease(&row, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{row}); e != nil {
			t.Fatal(e)
		}
		if e := db.Model(&model.MacroRiskRelease{}).Where("observation_id=?", row.ObservationID).Update("received_at", at.Add(time.Millisecond)).Error; e != nil {
			t.Fatal(e)
		}
		return row
	}
	save := func(i model.USRiskEventInput) []model.USRiskEventNotice {
		rows, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{i})
		if e != nil {
			t.Fatal(e)
		}
		return rows
	}
	t.Run("combined_jobs_months_have_separate_release_and_update_history", func(t *testing.T) {
		clear()
		older, newer := "2026-08", "2026-09"
		value := 64.
		rows := []model.MacroRiskRelease{
			{Metric: "NFP_PAYROLL_CHANGE_SA", Source: "eastmoney", ScheduledAt: clock, FirstSeenAt: clock.Add(time.Second), Actual: &value, ReferencePeriod: &older},
			{Metric: "NFP_PAYROLL_CHANGE_SA", Source: "eastmoney", ScheduledAt: clock, FirstSeenAt: clock.Add(time.Second), Actual: &value, ReferencePeriod: &newer},
		}
		for i := range rows {
			if e := service.PrepareMacroRiskRelease(&rows[i], time.Now()); e != nil {
				t.Fatal(e)
			}
		}
		if n, e := d.SaveMacroRiskReleases(ctx, rows); e != nil || n != 2 {
			t.Fatalf("combined jobs save %d %v", n, e)
		}
		if e := db.Model(&model.MacroRiskRelease{}).Where("event_key=?", rows[0].EventKey).Update("received_at", clock.Add(2*time.Second)).Error; e != nil {
			t.Fatal(e)
		}
		in := func(row model.MacroRiskRelease) model.USRiskEventInput {
			return model.USRiskEventInput{Kind: "ECON_ACTUAL", ObservationID: row.ObservationID, EvaluatedAt: clock.Add(time.Minute), RulesetVersion: "MACRO_RELEASES_V1"}
		}
		for _, row := range rows {
			notices := save(in(row))
			if len(notices) != 1 || notices[0].Kind != "ECON_RELEASE" {
				t.Fatal("month mistaken for same-value duplicate or revision", notices)
			}
			if len(save(in(row))) != 0 {
				t.Fatal("retry duplicated release")
			}
		}
		changed := rows[0]
		revised := 65.
		changed.Actual = &revised
		changed.FirstSeenAt = clock.Add(10 * time.Second)
		if e := service.PrepareMacroRiskRelease(&changed, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{changed}); e != nil {
			t.Fatal(e)
		}
		if e := db.Model(&model.MacroRiskRelease{}).Where("observation_id=?", changed.ObservationID).Update("received_at", clock.Add(11*time.Second)).Error; e != nil {
			t.Fatal(e)
		}
		notices := save(in(changed))
		if len(notices) != 1 || notices[0].Kind != "ECON_UPDATE" {
			t.Fatal("within-month revision lost", notices)
		}
		forecast := rows[0]
		forecast.ReferencePeriod = nil
		forecast.Actual = nil
		forecast.Consensus = &value
		forecast.Source = "forexfactory"
		forecast.FirstSeenAt = clock.Add(-time.Minute)
		if e := service.PrepareMacroRiskRelease(&forecast, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{forecast}); e != nil {
			t.Fatal(e)
		}
		if e := db.Model(&model.MacroRiskRelease{}).Where("observation_id=?", forecast.ObservationID).Update("received_at", clock.Add(-time.Minute+time.Millisecond)).Error; e != nil {
			t.Fatal(e)
		}
		changed.FirstSeenAt = clock.Add(12 * time.Second)
		changedValue := 66.
		changed.Actual = &changedValue
		if e := service.PrepareMacroRiskRelease(&changed, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveMacroRiskReleases(ctx, []model.MacroRiskRelease{changed}); e != nil {
			t.Fatal(e)
		}
		if e := db.Model(&model.MacroRiskRelease{}).Where("observation_id=?", changed.ObservationID).Update("received_at", clock.Add(13*time.Second)).Error; e != nil {
			t.Fatal(e)
		}
		ambiguous := in(changed)
		ambiguous.ConsensusObservationID = &forecast.ObservationID
		if _, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{ambiguous}); e == nil {
			t.Fatal("monthless forecast accepted for combined jobs release")
		}
	})
	t.Run("event_live_input_rejects_backdated_evaluation", func(t *testing.T) {
		i := input("INTRADAY", fmt.Sprintf("%064d", 1), clock)
		if e := service.PrepareUSRiskEventInput(&i, time.Now()); e == nil {
			t.Fatal("old clock accepted by live HTTP preparation")
		}
	})
	t.Run("event_intraday_watch_high_and_no_repeated_severity", func(t *testing.T) {
		clear()
		a := quote("SPX", 99, clock)
		rows := save(input("INTRADAY", a.ObservationID, clock.Add(time.Second)))
		if len(rows) != 1 || rows[0].Level != 1 || rows[0].Transition != "OPEN" {
			t.Fatal(rows)
		}
		b := quote("SPX", 98, clock.Add(time.Minute))
		rows = save(input("INTRADAY", b.ObservationID, clock.Add(time.Minute+time.Second)))
		if len(rows) != 1 || rows[0].Level != 2 || rows[0].Transition != "UPGRADE" {
			t.Fatal(rows)
		}
		c := quote("SPX", 97, clock.Add(2*time.Minute))
		if len(save(input("INTRADAY", c.ObservationID, clock.Add(2*time.Minute+time.Second)))) != 0 {
			t.Fatal("repeated high")
		}
	})
	t.Run("event_concurrent_retry_and_real_receipt_asof", func(t *testing.T) {
		clear()
		q := quote("NDX", 98.4, clock)
		i := input("INTRADAY", q.ObservationID, clock.Add(time.Second))
		var wg sync.WaitGroup
		results := make(chan int, 8)
		errs := make(chan error, 8)
		for j := 0; j < 8; j++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				r, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{i})
				results <- len(r)
				errs <- e
			}()
		}
		wg.Wait()
		close(results)
		close(errs)
		total := 0
		for n := range results {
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
		old, e := d.USRiskEvents(ctx, clock.Add(time.Hour), 100)
		if e != nil || len(old) != 0 {
			t.Fatal("event backdated to quote clock", e)
		}
	})
	t.Run("event_daily_episode_suppresses_watch_and_one_acute_upgrade", func(t *testing.T) {
		clear()
		day := clock.Add(-48 * time.Hour).Format("2006-01-02")
		o := model.USRiskObservation{Metric: "SPX", Source: "fred", ProviderIdentity: "SP500", Frequency: "daily", ObservationDate: day, FirstSeenAt: clock.Add(-25 * time.Hour), Value: 100, Unit: "index_points"}
		if e := service.PrepareUSRiskObservation(&o, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{o}); e != nil {
			t.Fatal(e)
		}
		if e := db.Model(&model.USRiskObservation{}).Where("observation_id=?", o.ObservationID).Update("received_at", clock.Add(-25*time.Hour)).Error; e != nil {
			t.Fatal(e)
		}
		payload, _ := json.Marshal(map[string]any{"asset": "SPX", "session": day, "rule_version": "R33_DAILY_R26_V1", "lifecycle": map[string]any{"active": true, "level": 1, "episode_id": "SPX:" + day + ":R26_HYBRID_HALF"}})
		state := model.USRiskDailyState{StateID: fmt.Sprintf("%064d", 11), Asset: "SPX", RuleVersion: "R33_DAILY_R26_V1", SourceSession: day, ObservationID: o.ObservationID, EvaluatedAt: clock.Add(-25 * time.Hour), ReceivedAt: clock.Add(-25 * time.Hour), Bootstrap: true, Payload: payload}
		if e := db.Create(&state).Error; e != nil {
			t.Fatal(e)
		}
		q := quote("SPX", 99, clock.Add(-24*time.Hour))
		if len(save(input("INTRADAY", q.ObservationID, clock.Add(-24*time.Hour+time.Second)))) != 0 {
			t.Fatal("daily watch repeated")
		}
		q = quote("SPX", 98, clock.Add(-24*time.Hour+time.Minute))
		r := save(input("INTRADAY", q.ObservationID, clock.Add(-24*time.Hour+time.Minute+time.Second)))
		if len(r) != 1 || r[0].Transition != "UPGRADE" || r[0].ReferenceStateID == nil {
			t.Fatal(r)
		}
		q = quote("SPX", 97, clock)
		if len(save(input("INTRADAY", q.ObservationID, clock.Add(time.Second)))) != 0 {
			t.Fatal("same episode high repeated next day")
		}
	})
	t.Run("event_invalid_etf_input_rolls_back_whole_batch", func(t *testing.T) {
		clear()
		q := quote("SPX", 99, clock)
		etf := quote("SOXX", 94, clock)
		if _, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input("INTRADAY", q.ObservationID, clock.Add(time.Second)), input("INTRADAY", etf.ObservationID, clock.Add(time.Second))}); e == nil {
			t.Fatal("ETF treated as SOX")
		}
		rows, e := d.USRiskEvents(ctx, time.Now(), 100)
		if e != nil || len(rows) != 0 {
			t.Fatal("partial event batch committed", e)
		}
	})
	t.Run("event_cpi_preparation_zero_actual_and_true_prior", func(t *testing.T) {
		clear()
		planned := clock.Add(10 * time.Minute)
		con := .2
		prior := release(nil, &con, clock, planned)
		if len(save(input("CPI_PREPARE", prior.ObservationID, clock.Add(time.Second)))) != 1 {
			t.Fatal("prepare missing")
		}
		if len(save(input("CPI_PREPARE", prior.ObservationID, clock.Add(2*time.Second)))) != 0 {
			t.Fatal("prepare repeated")
		}
		zero := 0.
		actual := release(&zero, nil, planned.Add(time.Second), planned)
		i := input("CPI_ACTUAL", actual.ObservationID, planned.Add(2*time.Second))
		i.ConsensusObservationID = &prior.ObservationID
		rows := save(i)
		var evidence map[string]any
		if len(rows) != 1 {
			t.Fatal(rows)
		}
		json.Unmarshal(rows[0].Evidence, &evidence)
		if evidence["actual"] != float64(0) || evidence["pre_release_consensus"] != .2 || evidence["surprise_pp"] != -.2 {
			t.Fatal(evidence)
		}
	})
	t.Run("event_late_consensus_rejected_and_only_actual_updates_notice", func(t *testing.T) {
		clear()
		planned := clock.Add(-time.Hour)
		a := .3
		c := .2
		prior := release(nil, &c, planned.Add(-time.Minute), planned)
		if e := db.Model(&model.MacroRiskRelease{}).Where("observation_id=?", prior.ObservationID).Update("received_at", planned.Add(time.Second)).Error; e != nil {
			t.Fatal(e)
		}
		actual := release(&a, nil, planned.Add(2*time.Second), planned)
		i := input("CPI_ACTUAL", actual.ObservationID, clock)
		i.ConsensusObservationID = &prior.ObservationID
		if _, e := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{i}); e == nil {
			t.Fatal("late consensus counted prior")
		}
		i.ConsensusObservationID = nil
		if len(save(i)) != 1 {
			t.Fatal("first actual missing")
		}
		changed := .4
		same := release(&a, &changed, planned.Add(3*time.Second), planned)
		if len(save(input("CPI_ACTUAL", same.ObservationID, clock))) != 0 {
			t.Fatal("consensus edit repeated actual notice")
		}
		update := release(&changed, nil, planned.Add(4*time.Second), planned)
		rows := save(input("CPI_ACTUAL", update.ObservationID, clock))
		if len(rows) != 1 || rows[0].Kind != "CPI_UPDATE" {
			t.Fatal(rows)
		}
	})
	t.Run("event_old_actual_and_old_source_revision_archives_not_broadcast", func(t *testing.T) {
		clear()
		planned := clock.Add(-30 * 24 * time.Hour)
		a := .2
		b := .3
		release(&a, nil, planned.Add(time.Second), planned)
		last := release(&b, nil, planned.Add(2*time.Second), planned)
		if len(save(input("CPI_ACTUAL", last.ObservationID, time.Now().Add(-time.Second)))) != 0 {
			t.Fatal("old revision broadcast")
		}
	})
	clear()
}

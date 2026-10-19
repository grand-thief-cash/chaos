package dao_test

import (
	"context"
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/service"
	"gorm.io/gorm"
	"sync"
	"testing"
	"time"
)

// Lifecycle clocks below are synthetic and only run in the guarded private DB.
// They do not claim an actual live FOMC release was observed in this session.
func testFedPolicyEventStorage(t *testing.T, d *dao.DomainObservationDao, db *gorm.DB) {
	ctx := context.Background()
	clock := time.Date(2026, 9, 16, 18, 0, 0, 0, time.UTC)
	clear := func() {
		if err := db.Exec("TRUNCATE dwd.macro_change_cursor,dwd.us_risk_event_notice,dwd.us_risk_notice,dwd.us_risk_daily_state,ods.us_risk_observation,ods.macro_risk_release").Error; err != nil {
			t.Fatal(err)
		}
	}
	makePair := func(offset time.Duration, lo, hi, change float64) []model.MacroRiskRelease {
		action := "HOLD"
		if change > 0 {
			action = "HIKE"
		} else if change < 0 {
			action = "CUT"
		}
		raw, _ := json.Marshal(map[string]any{"source_row": map[string]any{
			"target_lower_percent": lo, "target_upper_percent": hi, "announced_change_bp": change, "action": action,
			"announced_at": clock.Format(time.RFC3339), "provider_url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm"}})
		rows := []model.MacroRiskRelease{}
		for i, metric := range []string{model.PolicyLowerMetric, model.PolicyUpperMetric} {
			value := []float64{lo, hi}[i]
			previous := value - change/100
			row := model.MacroRiskRelease{Metric: metric, Source: "federalreserve", Unit: "percent", Actual: &value, Previous: &previous,
				ScheduledAt: clock, SourceActualUpdatedAt: &clock, FirstSeenAt: clock.Add(offset), RawPayload: raw}
			if err := service.PrepareMacroRiskRelease(&row, time.Now()); err != nil {
				t.Fatal(err)
			}
			rows = append(rows, row)
		}
		return rows
	}
	store := func(rows []model.MacroRiskRelease) int {
		n, err := d.SaveMacroRiskReleases(ctx, rows)
		if err != nil {
			t.Fatal(err)
		}
		for _, row := range rows {
			if err := db.Model(&model.MacroRiskRelease{}).Where("observation_id=?", row.ObservationID).Update("received_at", row.FirstSeenAt.Add(100*time.Millisecond)).Error; err != nil {
				t.Fatal(err)
			}
		}
		return n
	}
	input := func(row model.MacroRiskRelease, at time.Time) model.USRiskEventInput {
		return model.USRiskEventInput{Kind: "POLICY_ACTUAL", RulesetVersion: "FED_POLICY_FACTS_V1", ObservationID: row.ObservationID, EvaluatedAt: at}
	}
	for _, change := range []float64{25, -25, 0} {
		t.Run(map[float64]string{25: "hike", -25: "cut", 0: "hold"}[change]+"_one_notice_per_pair_and_restart", func(t *testing.T) {
			clear()
			rows := makePair(time.Second, 3.75, 4, change)
			if store(rows) != 2 || store(rows) != 0 {
				t.Fatal("pair persistence is not idempotent")
			}
			in := input(rows[1], clock.Add(time.Minute))
			var wg sync.WaitGroup
			counts := make(chan int, 4)
			errors := make(chan error, 4)
			for i := 0; i < 4; i++ {
				wg.Add(1)
				go func() {
					defer wg.Done()
					notices, err := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{in})
					counts <- len(notices)
					errors <- err
				}()
			}
			wg.Wait()
			close(counts)
			close(errors)
			total := 0
			for n := range counts {
				total += n
			}
			for err := range errors {
				if err != nil {
					t.Fatal(err)
				}
			}
			if total != 1 {
				t.Fatal("pair was split or duplicated", total)
			}
			notices, err := d.USRiskEvents(ctx, time.Now(), 20)
			if err != nil || len(notices) != 1 || notices[0].Kind != "POLICY_RELEASE" || notices[0].Level != 0 {
				t.Fatal(notices, err)
			}
			var evidence map[string]any
			json.Unmarshal(notices[0].Evidence, &evidence)
			if evidence["target_lower_percent"] != 3.75 || evidence["target_upper_percent"] != float64(4) || evidence["announced_change_bp"] != change {
				t.Fatal(evidence)
			}
		})
	}
	t.Run("a_partial_receipt_is_not_a_completed_range_notice", func(t *testing.T) {
		clear()
		rows := makePair(time.Second, 3.75, 4, 25)
		store(rows)
		if err := db.Model(&model.MacroRiskRelease{}).Where("observation_id=?", rows[0].ObservationID).Update("received_at", clock.Add(3*time.Second)).Error; err != nil {
			t.Fatal(err)
		}
		first, err := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(rows[1], clock.Add(2*time.Second))})
		if err != nil || len(first) != 0 {
			t.Fatal(first, err)
		}
		second, err := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(rows[1], clock.Add(4*time.Second))})
		if err != nil || len(second) != 1 {
			t.Fatal(second, err)
		}
	})
	t.Run("range_revision_and_reversion_are_each_retained_once", func(t *testing.T) {
		clear()
		for i, lo := range []float64{3.75, 3.5, 3.75} {
			rows := makePair(time.Duration(i+1)*time.Second, lo, 4, 25)
			store(rows)
			notices, err := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(rows[1], clock.Add(time.Duration(i+1)*time.Second+500*time.Millisecond))})
			if err != nil || len(notices) != 1 {
				t.Fatal(i, notices, err)
			}
			if i > 0 && notices[0].Kind != "POLICY_UPDATE" {
				t.Fatal("range correction lost", notices)
			}
		}
	})
	t.Run("late_archive_capture_does_not_broadcast_old_policy", func(t *testing.T) {
		clear()
		rows := makePair(30*24*time.Hour, 3.75, 4, 25)
		store(rows)
		notices, err := d.SaveUSRiskEvents(ctx, []model.USRiskEventInput{input(rows[1], clock.Add(31*24*time.Hour))})
		if err != nil || len(notices) != 0 {
			t.Fatal(notices, err)
		}
	})
}

package dao_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/service"
	"gorm.io/gorm"
	"sync"
	"testing"
	"time"
)

func testUSRiskDailyStorage(t *testing.T, d *dao.DomainObservationDao, db *gorm.DB) {
	ctx := context.Background()
	clear := func() {
		if e := db.Exec("TRUNCATE dwd.macro_change_cursor,dwd.us_risk_event_notice,dwd.us_risk_notice,dwd.us_risk_daily_state,ods.us_risk_observation,ods.macro_risk_release").Error; e != nil {
			t.Fatal(e)
		}
	}
	clear()
	add := func(day string, value float64) model.USRiskObservation {
		o := model.USRiskObservation{Metric: "SPX", Source: "fred", ProviderIdentity: "SP500", Frequency: "daily", ObservationDate: day, Value: value, Unit: "index_points", FirstSeenAt: time.Now().Add(-time.Minute)}
		if e := service.PrepareUSRiskObservation(&o, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveUSRiskObservations(ctx, []model.USRiskObservation{o}); e != nil {
			t.Fatal(e)
		}
		var saved model.USRiskObservation
		if e := db.Where("stream_key=? AND content_hash=?", o.StreamKey, o.ContentHash).Order("first_seen_at DESC").Take(&saved).Error; e != nil {
			t.Fatal(e)
		}
		return saved
	}
	prepare := func(parent *model.USRiskDailyState, day string, level int, transition string) model.USRiskDailyWrite {
		o := add(day, 100)
		episode := ""
		if level > 0 {
			episode = "SPX:2026-10-09:R26_HYBRID_HALF"
		}
		life := map[string]any{"asset": "SPX", "last_session": day, "active": level > 0, "level": level, "phase": map[bool]string{true: "PRESSURE", false: "INACTIVE"}[level > 0], "episode_id": episode}
		p := map[string]any{"asset": "SPX", "session": day, "rule_version": "R33_DAILY_R26_V1", "lifecycle": life}
		payload, _ := json.Marshal(p)
		s := model.USRiskDailyState{Asset: "SPX", RuleVersion: "R33_DAILY_R26_V1", SourceSession: day, ObservationID: o.ObservationID, EvaluatedAt: time.Now(), Bootstrap: parent == nil, Payload: payload}
		if parent != nil {
			s.ParentStateID = &parent.StateID
		}
		input := model.USRiskDailyWrite{State: s}
		if transition != "" {
			evidence, _ := json.Marshal(life)
			input.Events = []model.USRiskNotice{{EventKey: episode + ":" + transition, Transition: transition, Evidence: evidence}}
		}
		if e := service.PrepareUSRiskDailyWrite(&input, time.Now()); e != nil {
			t.Fatal(e)
		}
		return input
	}
	bootstrap := prepare(nil, "2026-10-08", 0, "")
	t.Run("daily_bootstrap_retry_and_receipt_asof", func(t *testing.T) {
		before := time.Now()
		if inserted, e := d.SaveUSRiskDaily(ctx, bootstrap); !inserted || e != nil {
			t.Fatal(inserted, e)
		}
		if inserted, e := d.SaveUSRiskDaily(ctx, bootstrap); inserted || e != nil {
			t.Fatal(inserted, e)
		}
		old, e := d.USRiskDailyStates(ctx, before)
		if e != nil || len(old) != 0 {
			t.Fatal("backdated state", e)
		}
		notices, e := d.USRiskNotices(ctx, time.Now(), 100)
		if e != nil || len(notices) != 0 {
			t.Fatal("retrospective bootstrap notice", e)
		}
	})
	opened := prepare(&bootstrap.State, "2026-10-09", 1, "OPEN")
	t.Run("daily_concurrent_exact_retries_one_state_one_notice", func(t *testing.T) {
		var wg sync.WaitGroup
		results := make(chan error, 8)
		inserted := make(chan bool, 8)
		for i := 0; i < 8; i++ {
			wg.Add(1)
			go func() { defer wg.Done(); n, e := d.SaveUSRiskDaily(ctx, opened); results <- e; inserted <- n }()
		}
		wg.Wait()
		close(results)
		close(inserted)
		for e := range results {
			if e != nil {
				t.Fatal(e)
			}
		}
		count := 0
		for n := range inserted {
			if n {
				count++
			}
		}
		events, e := d.USRiskNotices(ctx, time.Now(), 100)
		if count != 1 || e != nil || len(events) != 1 {
			t.Fatal(count, len(events), e)
		}
		if !opened.Events[0].ReceivedAt.IsZero() {
			t.Fatal("DAO mutated caller's shared events")
		}
	})
	t.Run("daily_stale_parent_and_same_session_revision_conflict", func(t *testing.T) {
		stale := prepare(&bootstrap.State, "2026-10-12", 2, "UPGRADE")
		if _, e := d.SaveUSRiskDaily(ctx, stale); !errors.Is(e, model.ErrUSRiskStateConflict) {
			t.Fatal(e)
		}
		revised := opened
		var body map[string]any
		json.Unmarshal(revised.State.Payload, &body)
		body["revised"] = true
		revised.State.Payload, _ = json.Marshal(body)
		if e := service.PrepareUSRiskDailyWrite(&revised, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveUSRiskDaily(ctx, revised); !errors.Is(e, model.ErrUSRiskStateConflict) {
			t.Fatal(e)
		}
	})
	t.Run("daily_notice_failure_rolls_back_state", func(t *testing.T) {
		upgrade := prepare(&opened.State, "2026-10-12", 2, "UPGRADE")
		upgrade.Events[0].NoticeID = opened.Events[0].NoticeID
		if _, e := d.SaveUSRiskDaily(ctx, upgrade); e == nil {
			t.Fatal("expected duplicate notice PK failure")
		}
		rows, e := d.USRiskDailyStates(ctx, time.Now())
		if e != nil || len(rows) != 1 || rows[0].StateID != opened.State.StateID {
			t.Fatal("partial state commit", e)
		}
	})
	t.Run("daily_missing_notice_is_rejected_and_signed_source_identity_checked", func(t *testing.T) {
		upgrade := prepare(&opened.State, "2026-10-12", 2, "UPGRADE")
		upgrade.Events = nil
		if _, e := d.SaveUSRiskDaily(ctx, upgrade); !errors.Is(e, model.ErrUSRiskDailyInput) {
			t.Fatal("missing transition", e)
		}
		upgrade = prepare(&opened.State, "2026-10-12", 2, "UPGRADE")
		fake := add("2026-10-13", 123)
		upgrade.State.ObservationID = fake.ObservationID
		if e := service.PrepareUSRiskDailyWrite(&upgrade, time.Now()); e != nil {
			t.Fatal(e)
		}
		if _, e := d.SaveUSRiskDaily(ctx, upgrade); !errors.Is(e, model.ErrUSRiskDailyInput) {
			t.Fatal("wrong source session", e)
		}
	})
	t.Run("daily_successful_upgrade_is_immutable_and_once_only", func(t *testing.T) {
		upgrade := prepare(&opened.State, "2026-10-12", 2, "UPGRADE")
		if n, e := d.SaveUSRiskDaily(ctx, upgrade); !n || e != nil {
			t.Fatal(n, e)
		}
		if n, e := d.SaveUSRiskDaily(ctx, upgrade); n || e != nil {
			t.Fatal(n, e)
		}
		notices, e := d.USRiskNotices(ctx, time.Now(), 100)
		if e != nil || len(notices) != 2 || notices[0].Transition != "UPGRADE" {
			t.Fatal(fmt.Sprint(notices), e)
		}
	})
	clear()
}

package service

import (
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"strings"
	"time"
)

func PrepareUSRiskDailyWrite(input *model.USRiskDailyWrite, now time.Time) error {
	s := &input.State
	if s.Asset != "SPX" && s.Asset != "NDX" && s.Asset != "SOX" {
		return NewValidationError("unknown daily cash index")
	}
	if s.RuleVersion != "R33_DAILY_R26_V1" {
		return NewValidationError("unsupported daily rule version")
	}
	day, e := time.Parse("2006-01-02", s.SourceSession)
	if e != nil || day.Format("2006-01-02") != s.SourceSession {
		return NewValidationError("invalid daily source session")
	}
	if s.EvaluatedAt.IsZero() || s.EvaluatedAt.After(now) {
		return NewValidationError("invalid evaluation time")
	}
	s.EvaluatedAt = s.EvaluatedAt.UTC().Truncate(time.Microsecond)
	if s.SourceSession > s.EvaluatedAt.UTC().Format("2006-01-02") {
		return NewValidationError("future source session")
	}
	var p map[string]any
	if json.Unmarshal(s.Payload, &p) != nil || p == nil || p["asset"] != s.Asset || p["session"] != s.SourceSession || p["rule_version"] != s.RuleVersion {
		return NewValidationError("daily checkpoint identity mismatch")
	}
	life, ok := p["lifecycle"].(map[string]any)
	if !ok || life["asset"] != s.Asset || life["last_session"] != s.SourceSession {
		return NewValidationError("missing lifecycle checkpoint")
	}
	active, aok := life["active"].(bool)
	level, lok := life["level"].(float64)
	phase, _ := life["phase"].(string)
	if !aok || !lok || (active && level != 1 && level != 2) || (!active && level != 0) || (active && phase != "PRESSURE" && phase != "RECOVERING") || (!active && phase != "INACTIVE") {
		return NewValidationError("invalid lifecycle level/phase")
	}
	if len(s.ObservationID) != 64 {
		return NewValidationError("daily source observation required")
	}
	if s.Bootstrap != (s.ParentStateID == nil) || (s.ParentStateID != nil && len(*s.ParentStateID) != 64) {
		return NewValidationError("bootstrap/parent mismatch")
	}
	if len(input.Events) > 1 || (s.Bootstrap && len(input.Events) > 0) {
		return NewValidationError("bootstrap suppresses retrospective notices; one transition per day")
	}
	s.Payload, _ = json.Marshal(p)
	identity, _ := json.Marshal([]any{s.ParentStateID, s.Asset, s.RuleVersion, s.SourceSession, s.ObservationID, s.Bootstrap, p})
	s.StateID = usRiskDigest(identity)
	seen := map[string]bool{}
	for i := range input.Events {
		n := &input.Events[i]
		if n.Transition != "OPEN" && n.Transition != "UPGRADE" && n.Transition != "RESOLVE" {
			return NewValidationError("unknown daily transition")
		}
		episode, ok := life["episode_id"].(string)
		expected := episode + ":" + n.Transition
		if !ok || !strings.HasPrefix(episode, s.Asset+":") || !strings.HasSuffix(episode, ":R26_HYBRID_HALF") || n.EventKey != expected || len(n.EventKey) > 200 || seen[n.EventKey] {
			return NewValidationError("daily event identity mismatch")
		}
		seen[n.EventKey] = true
		var evidence map[string]any
		if json.Unmarshal(n.Evidence, &evidence) != nil || evidence == nil {
			return NewValidationError("invalid notice evidence")
		}
		a, _ := json.Marshal(evidence)
		b, _ := json.Marshal(life)
		if string(a) != string(b) {
			return NewValidationError("notice must preserve exact lifecycle evidence")
		}
		n.NoticeID = usRiskDigest([]byte(n.EventKey))
		n.StateID = s.StateID
		n.Asset = s.Asset
		n.RuleVersion = s.RuleVersion
		n.SourceSession = s.SourceSession
		n.Evidence = b
	}
	return nil
}

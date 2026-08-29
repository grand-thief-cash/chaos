package main

import (
	"strings"
	"testing"
)

func TestExpectedConfirmation(t *testing.T) {
	got := expectedConfirmation("security_dev")
	want := "security_dev:REBASELINE_SOURCE_OBSERVATIONS"
	if got != want {
		t.Fatalf("confirmation = %q, want %q", got, want)
	}
}

func TestExpectedOptionIdentityConfirmation(t *testing.T) {
	got := expectedOptionIdentityConfirmation("security_dev")
	want := "security_dev:UPGRADE_OPTION_IDENTITY"
	if got != want {
		t.Fatalf("confirmation = %q, want %q", got, want)
	}
}

func TestOptionDailyStatsDDLUsesCanonicalIdentity(t *testing.T) {
	if !strings.Contains(optionDailyStatsDDL, "underlying_security_id") {
		t.Fatal("option daily stats DDL is missing canonical identity")
	}
	if strings.Contains(optionDailyStatsDDL, "underlying_symbol") {
		t.Fatal("option daily stats DDL still contains legacy symbol identity")
	}
}

func TestSourceTableRegistry(t *testing.T) {
	seenRelations := map[string]bool{}
	seenConstraints := map[string]bool{}
	for _, spec := range sourceTables {
		if spec.relation == "" || spec.constraintName == "" {
			t.Fatalf("incomplete source table spec: %#v", spec)
		}
		if seenRelations[spec.relation] {
			t.Fatalf("duplicate relation: %s", spec.relation)
		}
		if seenConstraints[spec.constraintName] {
			t.Fatalf("duplicate constraint: %s", spec.constraintName)
		}
		seenRelations[spec.relation] = true
		seenConstraints[spec.constraintName] = true
	}
	if len(sourceTables) != 14 {
		t.Fatalf("source table count = %d, want 14", len(sourceTables))
	}
	atlasFound := false
	for _, spec := range sourceTables {
		if spec.relation == "atlas_kg.entity_alias" {
			atlasFound = true
			if !spec.emptyIsPhoenixA {
				t.Fatal("atlas entity aliases must normalize legacy empty source to PhoenixA")
			}
		}
	}
	if !atlasFound {
		t.Fatal("atlas entity alias source table spec is missing")
	}
}

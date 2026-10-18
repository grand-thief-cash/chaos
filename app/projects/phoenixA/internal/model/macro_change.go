package model

import "time"

type MacroChangeCursor struct {
	CursorKey         string `gorm:"primaryKey"`
	RulesetVersion    string
	LastObservationID string
	SourceSession     string
	MaxUpLevel        int
	MaxDownLevel      int
	UpdatedAt         time.Time
}

func (MacroChangeCursor) TableName() string { return "dwd.macro_change_cursor" }

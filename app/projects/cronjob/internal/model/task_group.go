package model

import "time"

// TaskGroup is a named, reusable deployment plan over an exact set of tasks.
type TaskGroup struct {
	ID        int64     `json:"id"`
	Name      string    `json:"name"`
	CreatedAt time.Time `json:"created_at"`
	UpdatedAt time.Time `json:"updated_at"`
	Tasks     []*Task   `gorm:"-" json:"tasks"`
}

func (TaskGroup) TableName() string { return "task_groups" }

// TaskGroupItem preserves review order and prevents duplicate memberships.
type TaskGroupItem struct {
	GroupID   int64     `json:"group_id"`
	TaskID    int64     `json:"task_id"`
	Position  int       `json:"position"`
	CreatedAt time.Time `json:"created_at"`
}

func (TaskGroupItem) TableName() string { return "task_group_items" }

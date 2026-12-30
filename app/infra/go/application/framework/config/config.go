// Package config decodes documents into settings supplied by the composition root.
package config

type AppInfo struct {
	APPName string `yaml:"app_name" json:"app_name"`
	ENV     string `yaml:"env" json:"env"`
}

// AppConfig belongs to one app. Sections contains typed configuration pointers by provider name.
type AppConfig struct {
	Info      AppInfo
	BizConfig any
	Sections  map[string]any
}

package logging

import "github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/logging/rotation"

// Config 日志配置
type Config struct {
	Enabled      bool             `yaml:"enabled" json:"enabled"`
	Level        string           `yaml:"level" json:"level"`
	Format       string           `yaml:"format" json:"format"`
	Output       string           `yaml:"output" json:"output"`
	FileConfig   *FileConfig      `yaml:"file_config,omitempty" json:"file_config,omitempty"`
	RotateConfig *rotation.Config `yaml:"rotate_config,omitempty" json:"rotate_config,omitempty"`
}

// FileConfig 文件输出配置
type FileConfig struct {
	Dir      string `yaml:"dir" json:"dir"`           // 日志文件目录
	Filename string `yaml:"filename" json:"filename"` // 日志文件名前缀，如 "app_name"
}

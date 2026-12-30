package grpcclient

import (
	"fmt"
	"time"
)

// ClientConfig 单个GRPC客户端配置
type ClientConfig struct {
	Name                    string            `yaml:"name" json:"name"`
	Host                    string            `yaml:"host" json:"host"`
	Port                    int               `yaml:"port" json:"port"`
	Secure                  bool              `yaml:"secure" json:"secure"`
	CredentialsPath         string            `yaml:"credentials_path,omitempty" json:"credentials_path,omitempty"`
	MaxReceiveMessageLength int               `yaml:"max_receive_message_length" json:"max_receive_message_length"`
	MaxSendMessageLength    int               `yaml:"max_send_message_length" json:"max_send_message_length"`
	Timeout                 time.Duration     `yaml:"timeout" json:"timeout"`
	KeepaliveOptions        *KeepaliveOptions `yaml:"keepalive_options,omitempty" json:"keepalive_options,omitempty"`
	ConnectOnStart          bool              `yaml:"connect_on_start" json:"connect_on_start"`
}

// Config 多GRPC客户端配置
type Config struct {
	Enabled             bool                     `yaml:"enabled" json:"enabled"`
	Clients             map[string]*ClientConfig `yaml:"clients" json:"clients"`
	DefaultTimeout      time.Duration            `yaml:"default_timeout" json:"default_timeout"`
	EnableHealthCheck   bool                     `yaml:"enable_health_check" json:"enable_health_check"`
	HealthCheckInterval time.Duration            `yaml:"health_check_interval" json:"health_check_interval"`
}

// KeepaliveOptions 保活选项配置
type KeepaliveOptions struct {
	Time                time.Duration `yaml:"time" json:"time"`
	Timeout             time.Duration `yaml:"timeout" json:"timeout"`
	PermitWithoutStream bool          `yaml:"permit_without_stream" json:"permit_without_stream"`
}

func (cfg *Config) normalize() error {
	if cfg.HealthCheckInterval < 0 || cfg.DefaultTimeout < 0 {
		return fmt.Errorf("invalid grpc duration")
	}
	if cfg.DefaultTimeout == 0 {
		cfg.DefaultTimeout = 30 * time.Second
	}
	if cfg.HealthCheckInterval == 0 {
		cfg.HealthCheckInterval = 60 * time.Second
	}
	for name, clientConfig := range cfg.Clients {
		if name == "" || clientConfig == nil || clientConfig.Host == "" || clientConfig.Port < 1 || clientConfig.Port > 65535 || clientConfig.Timeout < 0 {
			return fmt.Errorf("invalid grpc client %q", name)
		}
		if clientConfig.Name == "" {
			clientConfig.Name = name
		}
		if clientConfig.MaxReceiveMessageLength == 0 {
			clientConfig.MaxReceiveMessageLength = 4 * 1024 * 1024
		}
		if clientConfig.MaxSendMessageLength == 0 {
			clientConfig.MaxSendMessageLength = 4 * 1024 * 1024
		}
		if clientConfig.Timeout == 0 {
			clientConfig.Timeout = cfg.DefaultTimeout
		}
	}
	return nil
}

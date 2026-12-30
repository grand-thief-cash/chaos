package telemetry

import (
	"fmt"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/config"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

const Name = "telemetry"

func Provider() registry.Provider {
	return registry.Define(Name, func() *Config { return &Config{} }, prepare, func(v *Config, c *core.Container) (core.Component, error) {
		return New(v), nil
	})
}

func prepare(v *Config, info config.AppInfo) (bool, error) {
	if !v.Enabled {
		return true, nil
	}
	if v.ServiceName == "" {
		v.ServiceName = info.APPName
	}
	if v.ServiceName == "" {
		return false, fmt.Errorf("service_name or app_info.app_name is required")
	}
	if v.SampleRatio < 0 || v.SampleRatio > 1 {
		return false, fmt.Errorf("invalid sample_ratio")
	}
	v.applyDefaults()
	switch v.Exporter {
	case ExporterOTLP:
		if v.OTLP == nil || v.OTLP.Endpoint == "" {
			return false, fmt.Errorf("otlp endpoint is required")
		}
		if d, err := time.ParseDuration(v.OTLP.Timeout); err != nil || d <= 0 {
			return false, fmt.Errorf("invalid otlp timeout")
		}
	case ExporterFile:
		if v.StdoutFile == "" {
			return false, fmt.Errorf("file exporter requires stdout_file")
		}
	case ExporterNone, ExporterStdout:
	default:
		return false, fmt.Errorf("invalid exporter %q", v.Exporter)
	}
	return true, nil
}

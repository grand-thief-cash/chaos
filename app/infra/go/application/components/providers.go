// Package components lists the providers included in the default application.
package components

import (
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/prometheus"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/telemetry"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/database"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/neo4j"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/storage/redis"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/transport/grpcclient"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/transport/grpcserver"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/transport/httpclient"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/transport/httpserver"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/registry"
)

// Builtins returns fresh provider definitions for this application.
func Builtins() []registry.Provider {
	return []registry.Provider{
		logging.Provider(),
		prometheus.Provider(),
		telemetry.Provider(),
		database.Provider(),
		neo4j.Provider(),
		redis.Provider(),
		grpcclient.Provider(),
		grpcserver.Provider(),
		httpclient.Provider(),
		httpserver.Provider(),
	}
}

package grpcserver

import (
	"google.golang.org/grpc"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

type ServiceRegistrar func(s *grpc.Server, c *core.Container) error

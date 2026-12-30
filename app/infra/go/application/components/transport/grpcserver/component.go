package grpcserver

import (
	"context"
	"errors"
	"fmt"
	"time"

	"go.opentelemetry.io/contrib/instrumentation/google.golang.org/grpc/otelgrpc"
	"go.opentelemetry.io/otel/trace"
	"go.uber.org/zap"
	"google.golang.org/grpc"
	grpcCodes "google.golang.org/grpc/codes"
	"google.golang.org/grpc/health"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/reflection"
	"google.golang.org/grpc/status"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/telemetry"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

type Component struct {
	core.Server
	cfg        *Config
	container  *core.Container
	server     *grpc.Server
	healthSrv  *health.Server
	registrars []ServiceRegistrar
}

func New(cfg *Config, c *core.Container) *Component {
	return &Component{
		Server: core.Server{BaseComponent: core.NewBaseComponent(
			Name,
			logging.Name,
			telemetry.Name,
		)},
		cfg:       cfg,
		container: c,
	}
}

func (gc *Component) RegisterService(fn ServiceRegistrar) error {
	if fn == nil || gc.IsActive() {
		return errors.New("invalid or late gRPC registrar")
	}
	gc.registrars = append(gc.registrars, fn)
	return nil
}

func (gc *Component) Start(ctx context.Context) error {

	if gc.cfg == nil || !gc.cfg.Enabled {
		return errors.New("grpc_server enabled flag mismatch")
	}

	gc.applyDefaults()

	// Interceptor chain (order): recovery -> trace header injection -> logging
	unaryInts := []grpc.UnaryServerInterceptor{
		gc.recoveryInterceptor(),
		gc.traceHeaderInjectorInterceptor(),
		gc.loggingInterceptor(),
	}
	opts := []grpc.ServerOption{
		grpc.MaxRecvMsgSize(gc.cfg.MaxRecvMsgSize),
		grpc.MaxSendMsgSize(gc.cfg.MaxSendMsgSize),
		grpc.ChainUnaryInterceptor(unaryInts...),
		grpc.StatsHandler(otelgrpc.NewServerHandler()),
	}

	gc.server = grpc.NewServer(opts...)

	if gc.cfg.EnableHealth {
		gc.healthSrv = health.NewServer()
		healthpb.RegisterHealthServer(gc.server, gc.healthSrv)
		gc.healthSrv.SetServingStatus("", healthpb.HealthCheckResponse_SERVING)
	}
	if gc.cfg.EnableReflection {
		reflection.Register(gc.server)
	}

	for _, r := range gc.registrars {
		if err := r(gc.server, gc.container); err != nil {
			gc.server.Stop()
			return fmt.Errorf("grpc service register failed: %w", err)
		}
	}

	if err := gc.Listen(ctx, gc.cfg.Address, gc.server.Serve); err != nil {
		gc.server.Stop()
		return err
	}
	return nil
}

func (gc *Component) Stop(ctx context.Context) error {
	gc.SetActive(false)
	if gc.healthSrv != nil {
		gc.healthSrv.Shutdown()
	}
	if gc.server == nil {
		return gc.BaseComponent.Stop(ctx)
	}
	stop, cancel := context.WithTimeout(ctx, gc.cfg.GracefulTimeout)
	defer cancel()
	done := make(chan struct{})
	go func() {
		gc.server.GracefulStop()
		close(done)
	}()
	select {
	case <-done:
		logging.Info(ctx, "grpc_server stopped gracefully")
	case <-stop.Done():
		gc.server.Stop()
		return fmt.Errorf("force gRPC stop: %w", stop.Err())
	}

	return gc.BaseComponent.Stop(ctx)
}

// loggingInterceptor now also logs grpc status code
func (gc *Component) loggingInterceptor() grpc.UnaryServerInterceptor {
	return func(ctx context.Context, req interface{}, info *grpc.UnaryServerInfo, handler grpc.UnaryHandler) (resp interface{}, err error) {
		start := time.Now()
		resp, err = handler(ctx, req)
		dur := time.Since(start)
		st := status.Code(err)
		if err != nil {
			logging.Error(ctx, "grpc_access",
				zap.String("method", info.FullMethod),
				zap.Duration("dur", dur),
				zap.String("grpc_status", st.String()),
				zap.String("error", err.Error()),
			)
		} else {
			logging.Info(ctx, "grpc_access",
				zap.String("method", info.FullMethod),
				zap.Duration("dur", dur),
				zap.String("grpc_status", st.String()),
			)
		}
		return resp, err
	}
}

func (gc *Component) recoveryInterceptor() grpc.UnaryServerInterceptor {
	return func(ctx context.Context, req interface{}, info *grpc.UnaryServerInfo, handler grpc.UnaryHandler) (resp interface{}, err error) {
		defer func() {
			if r := recover(); r != nil {
				logging.Error(ctx, "panic recovered", zap.Any("panic", r), zap.String("method", info.FullMethod))
				err = status.Errorf(grpcCodes.Internal, "internal error")
			}
		}()
		return handler(ctx, req)
	}
}

// traceHeaderInjectorInterceptor injects a convenience 'trace_id' response header (non-standard) if a valid span is present.
func (gc *Component) traceHeaderInjectorInterceptor() grpc.UnaryServerInterceptor {
	return func(ctx context.Context, req interface{}, info *grpc.UnaryServerInfo, handler grpc.UnaryHandler) (interface{}, error) {
		resp, err := handler(ctx, req)
		if span := trace.SpanFromContext(ctx); span != nil {
			sc := span.SpanContext()
			if sc.IsValid() {
				_ = grpc.SetHeader(ctx, metadata.Pairs("trace_id", sc.TraceID().String()))
			}
		}
		return resp, err
	}
}

func (gc *Component) applyDefaults() {
	if gc.cfg.Address == "" {
		gc.cfg.Address = ":50051"
	}
	if gc.cfg.MaxRecvMsgSize <= 0 {
		gc.cfg.MaxRecvMsgSize = 4 * 1024 * 1024 // 4 MB
	}
	if gc.cfg.MaxSendMsgSize <= 0 {
		gc.cfg.MaxSendMsgSize = 4 * 1024 * 1024 // 4 MB
	}
	if gc.cfg.GracefulTimeout <= 0 {
		gc.cfg.GracefulTimeout = 10 * time.Second
	}
}

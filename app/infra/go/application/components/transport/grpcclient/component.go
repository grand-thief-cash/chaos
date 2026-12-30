package grpcclient

import (
	"context"
	"crypto/tls"
	"errors"
	"fmt"
	"net"
	"strconv"
	"sync"
	"time"

	"go.opentelemetry.io/contrib/instrumentation/google.golang.org/grpc/otelgrpc"
	"go.uber.org/zap"
	"google.golang.org/grpc"
	"google.golang.org/grpc/connectivity"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/keepalive"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/observability/telemetry"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

type Component struct {
	*core.BaseComponent
	config  *Config
	mu      sync.Mutex
	clients map[string]*grpc.ClientConn
	cancel  context.CancelFunc
	workers sync.WaitGroup
}

func New(cfg *Config) *Component {
	return &Component{
		BaseComponent: core.NewBaseComponent(Name, logging.Name, telemetry.Name),
		config:        cfg,
		clients:       make(map[string]*grpc.ClientConn),
	}
}

func (gc *Component) Start(ctx context.Context) error {
	gc.mu.Lock()
	defer gc.mu.Unlock()
	if gc.IsActive() {
		return errors.New("grpc clients already started")
	}
	if gc.config == nil || !gc.config.Enabled {
		return errors.New("grpc clients disabled")
	}
	if err := gc.config.normalize(); err != nil {
		return err
	}
	for name, c := range gc.config.Clients {
		if !c.ConnectOnStart {
			continue
		}
		conn, err := gc.client(name)
		if err != nil {
			return errors.Join(err, gc.closeClients())
		}
		conn.Connect()
	}
	if gc.config.EnableHealthCheck {
		run, cancel := context.WithCancel(context.Background())
		gc.cancel = cancel
		gc.workers.Add(1)
		go gc.monitor(run)
	}
	return gc.BaseComponent.Start(ctx)
}

func (gc *Component) monitor(ctx context.Context) {
	defer gc.workers.Done()
	ticker := time.NewTicker(gc.config.HealthCheckInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			if err := gc.HealthCheck(); err != nil {
				logging.Warn(ctx, err.Error())
			}
		}
	}
}

func (gc *Component) Stop(ctx context.Context) error {
	gc.mu.Lock()
	gc.SetActive(false)
	if gc.cancel != nil {
		gc.cancel()
		gc.cancel = nil
	}
	err := gc.closeClients()
	gc.mu.Unlock()
	gc.workers.Wait()
	return err
}

func (gc *Component) closeClients() error {
	var errs []error
	for name, c := range gc.clients {
		errs = append(errs, c.Close())
		delete(gc.clients, name)
	}
	return errors.Join(errs...)
}

func (gc *Component) HealthCheck() error {
	gc.mu.Lock()
	defer gc.mu.Unlock()
	if err := gc.BaseComponent.HealthCheck(); err != nil {
		return err
	}
	for name, c := range gc.clients {
		if state := c.GetState(); state != connectivity.Ready && state != connectivity.Idle {
			return fmt.Errorf("grpc client %s: %s", name, state)
		}
	}
	return nil
}

func (gc *Component) GetClient(name string) (*grpc.ClientConn, error) {
	gc.mu.Lock()
	defer gc.mu.Unlock()
	if !gc.IsActive() {
		return nil, errors.New("grpc clients inactive")
	}
	return gc.client(name)
}

// client is called under mu. NewClient creates a channel without network I/O.
func (gc *Component) client(name string) (*grpc.ClientConn, error) {
	if conn := gc.clients[name]; conn != nil {
		return conn, nil
	}
	config := gc.config.Clients[name]
	if config == nil {
		return nil, fmt.Errorf("unknown grpc client %q", name)
	}
	target := net.JoinHostPort(config.Host, strconv.Itoa(config.Port))
	unaryInts := []grpc.UnaryClientInterceptor{
		gc.loggingUnaryClientInterceptor(config.Timeout),
	}

	opts := []grpc.DialOption{
		grpc.WithDefaultCallOptions(
			grpc.MaxCallRecvMsgSize(config.MaxReceiveMessageLength),
			grpc.MaxCallSendMsgSize(config.MaxSendMessageLength),
		),
		grpc.WithChainUnaryInterceptor(unaryInts...),
		grpc.WithStatsHandler(otelgrpc.NewClientHandler()), // tracing + metrics + propagation
	}

	if config.KeepaliveOptions != nil {
		opts = append(opts, grpc.WithKeepaliveParams(keepalive.ClientParameters{
			Time:                config.KeepaliveOptions.Time,
			Timeout:             config.KeepaliveOptions.Timeout,
			PermitWithoutStream: config.KeepaliveOptions.PermitWithoutStream,
		}))
	}

	if config.Secure {
		creds, err := gc.buildCredentials(config)
		if err != nil {
			return nil, fmt.Errorf("build credentials: %w", err)
		}
		opts = append(opts, grpc.WithTransportCredentials(creds))
	} else {
		opts = append(opts, grpc.WithTransportCredentials(insecure.NewCredentials()))
	}

	conn, err := grpc.NewClient(target, opts...)
	if err != nil {
		return nil, err
	}
	gc.clients[name] = conn
	return conn, nil
}

// loggingUnaryClientInterceptor logs request lifecycle with trace correlation.
func (gc *Component) loggingUnaryClientInterceptor(timeout time.Duration) grpc.UnaryClientInterceptor {
	return func(ctx context.Context, method string, req, reply interface{}, cc *grpc.ClientConn, invoker grpc.UnaryInvoker, opts ...grpc.CallOption) error {
		ctx, cancel := context.WithTimeout(ctx, timeout)
		defer cancel()
		start := time.Now()
		md, _ := metadata.FromOutgoingContext(ctx)
		err := invoker(ctx, method, req, reply, cc, opts...)
		dur := time.Since(start)
		st := status.Code(err)
		fields := []zap.Field{
			zap.String("method", method),
			zap.Duration("dur", dur),
			zap.String("grpc_status", st.String()),
		}
		if len(md) > 0 {
			fields = append(fields, zap.Int("md_keys", len(md)))
		}
		if err != nil {
			logging.Error(ctx, "grpc_client_call", append(fields, zap.String("error", err.Error()))...)
		} else {
			logging.Info(ctx, "grpc_client_call", fields...)
		}
		return err
	}
}

func (gc *Component) buildCredentials(config *ClientConfig) (credentials.TransportCredentials, error) {
	if config.CredentialsPath != "" {
		return credentials.NewClientTLSFromFile(config.CredentialsPath, "")
	}
	return credentials.NewTLS(&tls.Config{ServerName: config.Host}), nil
}

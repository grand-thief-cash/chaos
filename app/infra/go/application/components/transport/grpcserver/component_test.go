package grpcserver_test

import (
	"context"
	"net"
	"strconv"
	"testing"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/connectivity"
	pb "google.golang.org/grpc/health/grpc_health_v1"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/transport/grpcclient"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/transport/grpcserver"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/framework/core"
)

func TestLoopbackHealth(t *testing.T) {
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	container := core.NewContainer()
	server := grpcserver.New(&grpcserver.Config{Enabled: true, Address: "127.0.0.1:0", EnableHealth: true}, container)
	registered := false
	register := func(_ *grpc.Server, c *core.Container) error { registered = c == container; return nil }
	if err := server.RegisterService(register); err != nil {
		t.Fatal(err)
	}
	if err := server.Start(ctx); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := server.Stop(ctx); err != nil {
			t.Error(err)
		}
	}()
	if !registered || server.RegisterService(register) == nil {
		t.Fatal("unexpected registration lifecycle")
	}
	host, p, err := net.SplitHostPort(server.Address())
	if err != nil {
		t.Fatal(err)
	}
	port, err := strconv.Atoi(p)
	if err != nil {
		t.Fatal(err)
	}
	client := grpcclient.New(&grpcclient.Config{Enabled: true, EnableHealthCheck: true, Clients: map[string]*grpcclient.ClientConfig{"health": {Host: host, Port: port, ConnectOnStart: true}}})
	if err := client.Start(ctx); err != nil {
		t.Fatal(err)
	}
	defer client.Stop(ctx)
	conn, err := client.GetClient("health")
	if err != nil {
		t.Fatal(err)
	}
	reply, err := pb.NewHealthClient(conn).Check(ctx, &pb.HealthCheckRequest{})
	if err != nil || reply.GetStatus() != pb.HealthCheckResponse_SERVING {
		t.Fatalf("health = %v, %v", reply, err)
	}
	if err := client.Stop(ctx); err != nil || conn.GetState() != connectivity.Shutdown {
		t.Fatalf("close = %v, %v", conn.GetState(), err)
	}
}

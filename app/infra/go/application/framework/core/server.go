package core

import (
	"context"
	"errors"
	"fmt"
	"net"
	"strconv"
	"sync/atomic"
)

// Server binds synchronously. Stop must clear the active flag before closing the listener.
type Server struct {
	*BaseComponent
	bound    atomic.Pointer[string]
	failures chan<- error
}

func (s *Server) ReportFailures(ch chan<- error) { s.failures = ch }

func (s *Server) Listen(ctx context.Context, addr string, serve func(net.Listener) error) error {
	var lc net.ListenConfig
	lis, err := lc.Listen(ctx, "tcp", addr)
	if err != nil {
		return fmt.Errorf("%s listen %s: %w", s.Name(), addr, err)
	}
	actual := lis.Addr().String()
	s.bound.Store(&actual)
	s.SetActive(true)
	go func() {
		defer lis.Close()
		err := serve(lis)
		if !s.active.Swap(false) {
			return
		}
		if err == nil {
			err = errors.New("unexpected server exit")
		}
		select {
		case s.failures <- fmt.Errorf("%s serve: %w", s.Name(), err):
		default:
		}
	}()
	return nil
}

// Address returns the last bound address, including the selected port when configured with port zero.
func (s *Server) Address() string {
	if addr := s.bound.Load(); addr != nil {
		return *addr
	}
	return ""
}

func ValidateAddress(address string) error {
	if address == "" {
		return nil
	}
	_, port, err := net.SplitHostPort(address)
	if err != nil {
		return err
	}
	if _, err := strconv.ParseUint(port, 10, 16); err != nil {
		return fmt.Errorf("invalid listen port %q", port)
	}
	return nil
}

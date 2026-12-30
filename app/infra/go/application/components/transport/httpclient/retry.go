package httpclient

import (
	"context"
	"fmt"
	"net"
	"net/http"
	"time"
)

func (ic *InstrumentedClient) doWithRetry(ctx context.Context, req *http.Request) (*http.Response, error) {
	switch req.Method {
	case http.MethodGet, http.MethodHead, http.MethodOptions:
	default:
		return ic.Client.Do(req)
	}
	if ic.Retry == nil || !ic.Retry.Enabled || ic.Retry.MaxAttempts <= 1 {
		return ic.Client.Do(req)
	}

	// After the first Do(), the original body is consumed/closed by Transport.
	if req.Body != nil && req.GetBody == nil {
		return ic.Client.Do(req)
	}
	backoff := ic.Retry.InitialBackoff
	var lastErr error
	for attempt := 1; attempt <= ic.Retry.MaxAttempts; attempt++ {
		// Reset body for each attempt
		current := req.Clone(ctx)
		if attempt > 1 && req.Body != nil {
			b, err := req.GetBody()
			if err != nil {
				return nil, err
			}
			current.Body = b
		}
		resp, err := ic.Client.Do(current)
		if err == nil && (resp.StatusCode < 500 || attempt == ic.Retry.MaxAttempts) {
			return resp, nil
		}
		if err == nil {
			// 5xx
			lastErr = fmt.Errorf("server error %d", resp.StatusCode)
			resp.Body.Close()
		} else {
			lastErr = err
		}

		// Decide whether to retry
		if attempt == ic.Retry.MaxAttempts {
			break
		}
		// Only retry on transient network errors or >=500
		if nErr, ok := lastErr.(net.Error); ok && !nErr.Timeout() {
			if resp == nil || resp.StatusCode < 500 {
				break
			}
		}

		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(backoff):
		}
		backoff = time.Duration(float64(backoff) * ic.Retry.BackoffMultiplier)
		if backoff > ic.Retry.MaxBackoff {
			backoff = ic.Retry.MaxBackoff
		}
	}
	return nil, lastErr
}

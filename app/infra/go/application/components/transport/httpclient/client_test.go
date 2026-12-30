package httpclient

import (
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
)

func TestSafeRetry(t *testing.T) {
	var n atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if n.Add(1) == 1 {
			w.WriteHeader(503)
			return
		}
		w.Write([]byte("ok"))
	}))
	defer s.Close()
	c := InstrumentedClient{Client: s.Client(), BaseURL: s.URL, Retry: &RetryConfig{Enabled: true, MaxAttempts: 2}}
	var out string
	_, err := c.Get(t.Context(), "/", nil, nil, &out)
	if err != nil || out != "ok" || n.Load() != 2 {
		t.Fatalf("%q %v calls=%d", out, err, n.Load())
	}
}

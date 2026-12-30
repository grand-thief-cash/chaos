package prometheus

import (
	"io"
	"net/http"
	"strings"
	"testing"
	"time"
)

func TestScrape(t *testing.T) {
	c := New(&Config{Enabled: true, Address: "127.0.0.1:0", Namespace: "infra", Subsystem: "test"})
	if err := c.Start(t.Context()); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := c.Stop(t.Context()); err != nil {
			t.Error(err)
		}
	}()
	counter, err := c.NewCounter("requests_total", "requests", nil)
	if err != nil {
		t.Fatal(err)
	}
	counter.WithLabelValues().Inc()
	if _, err := c.NewCounter("requests_total", "requests", nil); err == nil {
		t.Fatal("accepted duplicate metric")
	}
	client := http.Client{Timeout: 3 * time.Second}
	resp, err := client.Get("http://" + c.Address() + "/metrics")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	data, err := io.ReadAll(resp.Body)
	if err != nil || resp.StatusCode != 200 || !strings.Contains(string(data), "infra_test_requests_total 1") {
		t.Fatalf("scrape: %s %v", data, err)
	}
}

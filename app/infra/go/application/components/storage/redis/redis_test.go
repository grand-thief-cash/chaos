package redis

import (
	"testing"

	driver "github.com/redis/go-redis/v9"
)

func TestClusterSeed(t *testing.T) {
	c := New(&Config{Mode: "cluster", Addresses: []string{"127.0.0.1:7000"}})
	client := driver.NewUniversalClient(c.options())
	defer client.Close()
	if _, ok := client.(*driver.ClusterClient); !ok {
		t.Fatalf("single cluster seed returned %T", client)
	}
	for _, v := range []Config{{Mode: "cluster", DB: 1}, {Mode: "sentinel"}, {Mode: "single", Addresses: []string{"a", "b"}}} {
		if v.Validate() == nil {
			t.Errorf("accepted %+v", v)
		}
	}
}

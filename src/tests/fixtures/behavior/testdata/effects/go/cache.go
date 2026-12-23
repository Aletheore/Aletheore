package a

import "github.com/redis/go-redis/v9"
func f(rdb *redis.Client, m Settings) {
	rdb.Set(ctx, "user:1", "x", 0)  // effect: write user:1
	m.Set(ctx, "user:2", "x", 0)  // not an effect
}

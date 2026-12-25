log.Printf("secret=%s", secret) // ruleid: sensitive-value-in-logs
log.Printf("request completed") // ok: sensitive-value-in-logs
logger.Info().Msgf("Pre-fetching secrets from authprovider") // ok: sensitive-value-in-logs
fmt.Fprintf(&dsn, "%v:%v", username, password) // ok: sensitive-value-in-logs

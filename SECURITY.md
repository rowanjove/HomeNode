# Security

HomeNode is a local network administration tool. The production server requires Linux. Keep its HTTP listener on loopback or a trusted network; use SSH forwarding for remote access. An optional management key protects writes, not read-only network observations. Same-origin checks do not replace transport encryption or authentication.

Never publish real devices, SSIDs, logs, router credentials, proxy subscriptions, service configuration or management keys. Use examples/homenode.env.example as a template outside the source checkout. Router sessions remain in memory. Public-IP probes and geolocation are disabled by default.

The optional RA74 integration uses trust on first use for its HTTPS certificate, then pins that certificate for the in-memory session. Verify the local gateway before binding. The integration is not a general router API.

For security reports, use the repository Security tab if private vulnerability reporting is enabled. Otherwise, open an issue requesting a private reporting channel without including secrets or exploit data. No dedicated private mailbox is bundled with this project.

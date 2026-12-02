# vps-infra change request: bss

What bss needs from vps-infra's Caddyfile that is not applied yet. vps-infra owns the
config and the human applies it by hand ([infra.md](decisions/infra.md#shared-infrastructure-vps-infra)). Once
an item is applied and verified, record it in infra.md and remove it here.

## Security headers on the UI and its APIs (#587)

**Why:** a check on 2026-12-02 found no browser security headers on
`https://mvno-bss.duckdns.org`: no HSTS, no CSP, no `nosniff`, no `Referrer-Policy`.

**The change:** in the `:8445` site block (`vpn2811…, bss2811…, mvno-bss.duckdns.org:8445`),
make this `header` block the first line inside the final `handle { route { … } }`,
before `@api path /tmf-api/* /internal/*`:

<!-- security-headers:begin (scripts/test_web_smoke.py checks this against frontend/security-headers.json) -->
```caddy
header {
	Strict-Transport-Security "max-age=31536000"
	Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
	X-Content-Type-Options "nosniff"
	Referrer-Policy "no-referrer"
	Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
}
```
<!-- security-headers:end -->

- **Scope:** the static UI and `/tmf-api/*`, `/internal/*`. The routes above that block are
  left alone: `/healthz`, `/billing-status`, `/metrics`, `/mcp-metrics` (monitoring) and
  the `@mcp` routes. `bss-mcp`'s login page sends its own stricter CSP
  (`bss_mcp/login.py`), and a second CSP from Caddy would be enforced as well.
- **HSTS:** one year, without `includeSubDomains` or `preload`. A browser that has seen it
  uses HTTPS for every port of that hostname. Before applying, check that nothing on
  `bss2811.duckdns.org` or `mvno-bss.duckdns.org` serves plain HTTP to browsers on another
  port (the self-care app on `:8447` is HTTPS).
- **CSP:** the built UI loads only its own files. `font-src data:` is needed because Vite
  inlines the smallest font files as `data:` URLs. Since #587 the UI has no inline script
  (the theme script is `/theme-init.js`). `make web-e2e` runs the UI under exactly this
  CSP: the preview sends `frontend/security-headers.json`.

**Order:** apply the Caddy change and reload Caddy **before** the next `make deploy`. From
#587 on, the web smoke checks these headers on `/` and on `/internal/v1/context`. Without
them the smoke fails and the deploy rolls back. Between the reload and the deploy, the build
that is live still has the inline theme script. The CSP blocks it, so the UI shows the
system theme instead of the saved one until the deploy. Nothing else changes.

**Verify:**

- [ ] `curl -sI https://mvno-bss.duckdns.org/` and
      `curl -sI https://mvno-bss.duckdns.org/internal/v1/context` show the five headers
- [ ] `make deploy` passes, including the web smoke's header checks
- [ ] securityheaders.com or Mozilla Observatory shows the headers on `https://mvno-bss.duckdns.org`
- [ ] The UI signs in and the browser console shows no CSP errors. MCP OAuth from a connector
      (ChatGPT or Claude) still signs in.

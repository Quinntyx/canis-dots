# discord-mcp on araveia

One container runs discord-syncd, the Chromium session (on Xvfb, logged in as
you) and the MCP endpoint. The image builds from the checkout at
`~/docs/src/discord-mcp/feat-cache-and-passive-sync`. The cache and the browser
profile live in `data/`, which chezmoi does not track.

## Adding it to a harness

Any machine on the tailnet can use either URL:

- `http://araveia:8790/mcp` (also `http://100.110.255.43:8790/mcp`, or
  `http://127.0.0.1:8790/mcp` on araveia itself)
- `https://araveia.tail985727.ts.net:8791/mcp`, served by `tailscale serve`

Both are Streamable HTTP, for example:

```sh
claude mcp add --transport http discord http://araveia:8790/mcp
```

```json
{ "mcpServers": { "discord": { "type": "http", "url": "http://araveia:8790/mcp" } } }
```

The server only answers requests addressed to `localhost`, `127.0.0.1`,
`araveia`, `100.110.255.43` or `araveia.tail985727.ts.net`; any other Host
header gets a 403. Add a name to `DISCORD_MCP_HTTP_ALLOWED_HOSTS` in
`docker-compose.yml` before using it.

There is no token by default, the same as the other tailnet services here. To
require one, put `DISCORD_MCP_HTTP_TOKEN=<random string>` in `.env` (mode 600),
run `systemctl --user restart discord-mcp`, and send
`Authorization: Bearer <token>` from each client.

A harness on araveia can also run the stdio server inside the container:
`docker exec -i discord-mcp discord-mcp-container stdio`.

## Logging in

Needed once, and again if Discord logs the session out (`cache_status` then
shows the extension disconnected or the account missing).

```sh
systemctl --user stop discord-mcp
cd ~/docs/host/discord-mcp
docker compose run --rm login     # opens a Chromium window on $DISPLAY
# log in, wait for the servers to load, close the window
systemctl --user start discord-mcp
```

## Management

```sh
systemctl --user restart discord-mcp
docker compose logs --tail=50 -f discord-mcp
curl -s http://127.0.0.1:8790/healthz            # {"ok":true,"daemon":"up"}

# after pulling changes into the checkout
docker compose build discord-mcp && systemctl --user restart discord-mcp
```

The container exits if syncd, the browser or the HTTP server exits, and Docker
restarts all three together. Request budgets and background hours are set in
`docker-compose.yml`. Chromium needs `contrib/docker/chromium-seccomp.json` from
the checkout: Docker's default seccomp profile, plus `unshare`, `setns`, `clone`
and `chroot` so Chromium's own sandbox runs with every capability dropped.

The HTTPS listener belongs to tailscaled, not this stack. It was added with
`tailscale serve --bg --https=8791 http://127.0.0.1:8790`, and
`tailscale serve --https=8791 off` removes it.

# Run the server

```bash
ailn-graphrag serve            # http://127.0.0.1:8621; API docs at /api/docs
```

The server is for **your own machine**: it listens on 127.0.0.1 only and has no login. Instead, it
refuses what a web page could try:

- requests whose `Host` isn't `127.0.0.1` or `localhost` (DNS rebinding);
- requests from another site's origin; it never sends CORS headers;
- **writes without proof they come from you**: scripts send the `X-AILN-Client` header, and the
  console sends its CSRF token.

```bash
curl -s http://127.0.0.1:8621/api/v1/stores
curl -s -X POST http://127.0.0.1:8621/api/v1/stores \
  -H 'X-AILN-Client: me' -H 'Content-Type: application/json' -d '{"name": "help"}'
```

## Long work

Ingests, uploads, imports and retries answer `202` straight away with the run's id. Follow the run
with `GET /api/v1/runs/{id}/events` (Server-Sent Events), fetch its report with
`GET /api/v1/runs/{id}`, and stop it with `POST /api/v1/runs/{id}/cancel`. See the
[HTTP API](../reference/http-api.md).

## The CLI and the server

While a server runs, the CLI's store commands go through it, so only one process works on the
stores. They print `(through the server at http://127.0.0.1:8621)`. Anything else answering on the
port (LightRAG's own server, say) is ignored.

The default port, **8621**, is clear of LightRAG's server (9621) and other common local stacks.
Change it with `AILN_PORT` or `serve --port`.

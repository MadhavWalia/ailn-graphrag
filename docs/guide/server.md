# Run the server

```bash
ailn-graphrag serve                # http://127.0.0.1:8621; the API's own docs at /api/docs
ailn-graphrag serve --port 8631
```

The server gives you the [HTTP API](../reference/http-api.md) on **your own
machine**. It listens on `127.0.0.1` only and has no login. Instead, it refuses what a web page in
your browser could try:

- requests whose `Host` isn't `127.0.0.1` or `localhost` (DNS rebinding): `421`;
- requests from another site's origin; it never sends CORS headers: `403`;
- **writes without proof they come from you**: scripts send the `X-AILN-Client` header, with any
  value: `403` without it.

```bash
curl -s http://127.0.0.1:8621/api/v1/health
curl -s http://127.0.0.1:8621/api/v1/stores
curl -s -X POST http://127.0.0.1:8621/api/v1/stores \
  -H 'X-AILN-Client: me' -H 'Content-Type: application/json' -d '{"name": "help"}'
```

```python
import httpx

api = httpx.Client(base_url="http://127.0.0.1:8621/api/v1", headers={"X-AILN-Client": "my-script"})
api.post("/stores/help/query/answer", json={"query": "how do I dispute a charge?"}).json()["text"]
```

```mermaid
flowchart LR
    script["Scripts, curl"] -- "X-AILN-Client" --> server["Server<br/>127.0.0.1:8621"]
    cli["CLI"] -- "store commands" --> server
    server --> stores[("Stores")]
    page["Another site's page"] -. "refused" .-> server
```

## Long work

Ingests, uploads, imports and retries answer `202` straight away with the run's id. Follow the run
with `GET /api/v1/runs/{id}/events` (Server-Sent Events), fetch its report with
`GET /api/v1/runs/{id}`, and stop it with `POST /api/v1/runs/{id}/cancel`.

```bash
curl -sN http://127.0.0.1:8621/api/v1/runs/<run_id>/events
```

Duplicate searches start in the background the same way and are followed through their job
(`GET …/resolution/jobs/{job_id}`). See the [HTTP API](../reference/http-api.md#events).

## The CLI and the server

While a server runs, the CLI's store commands go through it, so only one process works on the
stores (LightRAG keeps a store's pipeline state in the process that runs it). They print
`(through the server at http://127.0.0.1:8621)`; output and exit codes are the same. Anything else
answering on the port (LightRAG's own server, say) is ignored.

## Ports and start-up

The default port, **8621**, is clear of LightRAG's server (9621) and other common local stacks.
Change it with `AILN_PORT` or `serve --port`, and use the same `AILN_PORT` for the CLI so it finds
the server.

At start-up the server marks runs a stopped process left `running` as `failed`. `GET /api/v1/health` reports the status, the versions, the database,
the number of stores and the gateway's models.

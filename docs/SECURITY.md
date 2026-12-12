# Security model

The platform handles **untrusted code**. Its controls are listed below.

## Permission controls
- **No execution without an `ExecutionPermit`.** `BaseSandbox.run` raises `ExecutionNotPermitted`
  without one. Permits are created only from an explicit user action: the `--allow-exec` CLI flag,
  `allow_execution: true`, or `POST /approve-execution`. Each permit records the approver in the
  audit log.
- **Production code is never modified.** The original upload is only read. All work happens in a
  shadow copy, and every test run uses a further temporary copy. Fixes are delivered as a unified diff.
  Only sandbox-verified fixes can be approved, and approved fixes are exported, never applied.
- **API authentication** uses a shared token (`SENTINEL_API_TOKEN`), compared in constant time.
  Responses carry `nosniff`, `DENY` framing and `no-referrer` headers. CORS is closed by default.

## Ingestion
- Zip: path traversal (zip-slip) is rejected, symlinks inside archives are skipped, uncompressed size,
  file count and per-file size are capped, and only source-like extensions are extracted.
- Git: HTTPS only, from an allow-list of hosts and a strict URL pattern. Shallow clone with hooks,
  submodules and non-HTTPS protocols disabled, no terminal prompts, timeout.

## Sandbox
| Control | Docker backend (production) | Local backend (development) |
|---|---|---|
| Network | `--network none` | private net namespace (`unshare -rn`) when the kernel allows it |
| Filesystem | read-only root, tmpfs `/tmp`, project mounted from a throw-away copy | throw-away temp copy |
| Privileges | non-root UID 65534, `--cap-drop ALL`, `no-new-privileges` | same user as the server |
| Resources | memory, CPU and 256-PID limits; hard timeout and `docker kill` | RLIMIT_AS/CPU/FSIZE/NOFILE, own process group, SIGKILL on timeout |
| Secrets | container gets no host env | environment scrubbed (API keys not inherited) |

Recommendations: set `SENTINEL_ALLOW_LOCAL_SANDBOX=false` in production. Run the sandbox host
separately from the API host, or use a gVisor or Kata runtime. Mounting the Docker socket into the API
container (as in `docker-compose.yml`) gives that container control of the Docker daemon. Use rootless
Docker or a remote builder where this matters.

## LLM data handling
- Code goes only to the provider you configure. `offline` sends nothing.
- Only the selected functions are sent (default up to 60 functions), not the whole repository.
- LLM output is treated as untrusted. JSON is validated, generated tests are screened for network,
  process and `eval` APIs, and LLM-proposed fixes go through the same sandbox verification as any
  other candidate.

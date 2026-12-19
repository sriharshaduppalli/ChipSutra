# Security

## Supported versions

Security fixes are applied on the **`main`** branch. Deploy production from tagged releases when possible.

## Reporting a vulnerability

Please **do not** open public GitHub issues for exploitable security bugs.

Email **verification@chipsutra.ai** with:

- Description and impact
- Steps to reproduce
- Affected component (backend, frontend, Docker image, etc.)

We aim to acknowledge within **5 business days**.

## Production hardening (operators)

- Use **`backend/.env.production.example`** — strong `JWT_SECRET`, Atlas credentials, tight `CORS_ORIGINS`
- Terminate TLS at Caddy/nginx (`docker-compose.prod.yml`)
- Set **`FREE_DAILY_QUOTA`** on public multi-tenant hosts
- Never commit `backend/.env`, RTL uploads, or customer data
- Rotate **`ADMIN_PASSWORD`** after bootstrap. There is no built-in default: if unset, a random
  one is generated and logged once (lab) or no admin is seeded (`CHIPSUTRA_PUBLIC_MODE`). Public
  mode refuses to start while the admin still has the password that older versions published.
  If you ever ran an older release with the default, change that password now.
- Scoped API keys (`cs_key_…`) are checked on every request: `read` keys are GET-only, a project-
  pinned key cannot touch other projects, `signoff` routes need the `signoff` scope, and keys can
  never reach `/auth`, `/api-keys`, `/orgs`, `/workspaces` or `/users`.
- Org roles are strictly hierarchical: an admin cannot add owners or peer admins, or remove them.
- Promoted goldens are private to the org/user that promoted them.
- Set **`CHIPSUTRA_REQUIRE_SANDBOX=1`** on any shared host: every EDA route (Verilator, SBY, Yosys,
  EQY, cocotb, STA, CDC) then refuses to run without a working sandbox instead of running bare.

## Sandbox: where isolation actually comes from

Uploaded RTL is compiled and **executed**. Verilator honours `$system`, `$fopen` and
`$readmem`, so a testbench is untrusted code. `backend/dv_sandbox.py` wraps every build and
simulation in bubblewrap: read-only root, private `/tmp`, only the work dir writable, network
and PID namespaces unshared, uid dropped to 65534, plus address-space / CPU / file-size rlimits.

**bwrap is not the right tool in every deployment.** Pick the row that matches yours:

| Deployment | What provides isolation | bwrap |
|---|---|---|
| Bare metal, VM, or systemd host | `dv_sandbox` (bwrap) | **Required** — `apt install bubblewrap` |
| Docker / Kubernetes | The container itself | **Not needed.** Nesting needs `--privileged` or `CAP_SYS_ADMIN` + a permissive seccomp profile |
| GitHub Actions / shared CI | Nothing useful | **Not a security boundary.** Do not treat CI as isolated |

Inside a container, the container *is* the sandbox: a separate mount namespace, its own PID
namespace, non-root `USER chipsutra:chipsutra` (`uid 10001` in `backend/Dockerfile`), and no
network reach to the host beyond what you publish. Running bwrap inside it adds nothing and
usually fails. For multi-tenant production, combine `--cap-drop=ALL`, `--security-opt=no-new-privileges`,
and egress firewall rules on the worker network.

### Why sandboxing often fails in CI and containers

Unprivileged user namespaces are frequently disabled:

- Ubuntu 24.04 sets `kernel.apparmor_restrict_unprivileged_userns=1`, which restricts user
  namespaces to allow-listed binaries. `bwrap` is not on that list.
- Many container runtimes drop `CAP_SYS_ADMIN` and block `clone()` with `CLONE_NEWUSER`.
- `docker run` without `--privileged` will normally fail the same way.

The failure surfaces as an error that **names the tool, not the sandbox**:

```
/usr/bin/sh: 1: exec: /usr/bin/verilator: not found
```

`verilator` exists at that path — it is a Perl script (`#! /usr/bin/perl`), and the interpreter
became unreachable because the namespace never set up. This message has misled debugging more
than once; treat it as "sandbox did not start", not "tool missing".

### How the code handles it

`sandbox_selftest()` runs a trivial command through the real wrapper once, caches the verdict,
and reports the reason. Consequences:

- `verify_sv_sources` degrades to `sandbox: "none"` and records
  `sandbox_degraded: <reason>` on the result, so the evidence is explicit rather than silent.
- Tests skip with that reason instead of failing, because a sandbox that cannot start says
  nothing about the testbench.
- `CHIPSUTRA_REQUIRE_SANDBOX=1` makes a broken sandbox **hard-fail** every generate. Use this
  on bare metal and VMs, where bwrap must work. Do **not** set it in a container — the
  container is the boundary.

See [deploy/README.md](./deploy/README.md) and [docs/CHIPSUTRA_ORG_LAUNCH.md](./docs/CHIPSUTRA_ORG_LAUNCH.md).

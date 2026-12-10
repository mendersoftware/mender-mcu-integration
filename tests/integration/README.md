## Running the integration tests locally

The tests can run against either hosted Mender (`hosted.mender.io`,
`eu.hosted.mender.io`) or a local Mender Server started with docker compose
(`docker.mender.io`).

### Pre-requisites:
 - networking for the native-sim board (see README)
 - mender-artifact

The two following commands assumes you're in `tests/integration`:

Python requirements from mender-server
- `pip install -r mender_server/backend/tests/requirements-integration.txt`

Requirements from zephyr
- `pip install -r ../../../zephyr/scripts/requirements-base.txt`

Run `git submodule update --init --recursive`.

### Running tests against hosted Mender

Export `TEST_AUTH_TOKEN` with a personal access token (or JWT) for your hosted
Mender account, then run the tests in the `tests/integration` directory:

```
pytest -s --host hosted.mender.io
```

### Running tests against a local Mender Server

`run.sh` starts a Mender Server with docker compose from the `mender_server`
submodule, creates a user, and runs the tests against `https://docker.mender.io`.
To use another [mender-server](https://github.com/mendersoftware/mender-server)
checkout instead, pass `--server-dir /path/to/mender-server`.

Additional pre-requisites:
 - docker with the compose plugin, `curl` and `openssl`
 - `127.0.0.1 docker.mender.io` in `/etc/hosts`, so that the tests can reach the server
 - `net-setup.sh` and `dnsmasq` running, so that the device can reach and
   resolve the server. See "Using on-premise demo Mender Server" in the
   top-level README.

Then run:

```
./run.sh
```

Add `--enterprise` to run Mender Server Enterprise instead (this needs access
to registry.mender.io). Arguments after `--` are passed to pytest:

```
./run.sh -- -s -k test_state_machine
```

If the server is already running, `run.sh` reuses it and leaves it running.
Otherwise it stops the server (and removes its data) when the tests finish,
unless `--keep` is given. See `./run.sh --help` for all options.

### pytest options

To run pytest directly against a server you started yourself, use these
options:

| Option | Description |
|---|---|
| `--host` | Server hostname (default: `docker.mender.io`) |
| `--token` | Management API auth token (JWT or personal access token). Defaults to `$TEST_AUTH_TOKEN` |
| `--user`, `--password` | Log in with these credentials if no token is given |
| `--no-tenants` | The server has no tenants (open source Mender) |
| `--ca-cert` | DER certificate of an on-prem server, for the device to trust |
| `--dns-server` | DNS server for the device as `ip:port`, e.g. `192.0.2.2:15353` |

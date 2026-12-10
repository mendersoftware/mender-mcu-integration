# Copyright 2024 Northern.tech AS
#
#    Licensed under the Apache License, Version 2.0 (the "License");
#    you may not use this file except in compliance with the License.
#    You may obtain a copy of the License at
#
#        http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS,
#    WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#    See the License for the specific language governing permissions and
#    limitations under the License.

import os
import re
import sys
import random
import shutil
import logging
import tempfile
import subprocess
import pytest

import helpers
from helpers import THIS_DIR

from os import path
from pathlib import Path

sys.path += [path.join(path.dirname(__file__), "mender_server/")]
sys.path += [
    path.join(path.dirname(__file__), "mender_server/backend/tests/integration/")
]

from server import Server
from device import NativeSim

logging.getLogger("requests").setLevel(logging.CRITICAL)

logging.basicConfig()
logging.getLogger().setLevel(logging.DEBUG)

collect_ignore = ["mender_server"]

logger = logging.getLogger(__name__)


@pytest.fixture(scope="session", autouse=True)
def check_variables(request):
    token = request.config.getoption("--token")
    user = request.config.getoption("--user")
    password = request.config.getoption("--password")
    if token is None and (user is None or password is None):
        pytest.fail("Set --token (or TEST_AUTH_TOKEN), or both --user and --password")


@pytest.fixture(scope="function", autouse=True)
def testlogger(request):
    logging.getLogger().info("%s is starting.... " % __name__)


def pytest_addoption(parser):
    parser.addoption(
        "--host",
        default="docker.mender.io",
        help="Server URL for tests",
    )
    parser.addoption(
        "--token",
        default=os.getenv("TEST_AUTH_TOKEN"),
        help="Management API auth token (JWT or PAT). Defaults to $TEST_AUTH_TOKEN",
    )
    parser.addoption(
        "--user",
        default=None,
        help="Username to log in with, if no token is given",
    )
    parser.addoption(
        "--password",
        default=None,
        help="Password to log in with, if no token is given",
    )
    parser.addoption(
        "--no-tenants",
        action="store_true",
        help="Server has no tenants (open source Mender)",
    )
    parser.addoption(
        "--ca-cert",
        default=None,
        help="DER certificate of an on-prem server, for the device to trust",
    )
    parser.addoption(
        "--dns-server",
        default=None,
        help='DNS server for the device as "ip:port", e.g. 192.0.2.2:15353',
    )


@pytest.fixture(scope="session", autouse=True)
def server(request):
    token = request.config.getoption("--token")
    server = Server(
        auth_token=token,
        host=request.config.getoption("--host"),
        has_tenants=not request.config.getoption("--no-tenants"),
    )
    if token is None:
        server.login(
            request.config.getoption("--user"),
            request.config.getoption("--password"),
        )
    return server


@pytest.fixture(scope="function", autouse=True)
def get_build_dir():
    return tempfile.mkdtemp()


@pytest.fixture(scope="function")
def mac_address():
    return "02:" + random.randbytes(5).hex(":")


@pytest.fixture(scope="function")
def device(server, get_build_dir, mac_address, request):
    """A native_sim device connected to the test server, stopped after the test.
    It is not compiled yet, so that callbacks and defines can still be set."""
    device = NativeSim(get_build_dir)
    device.set_host(f"https://{server.host}")
    tenant_token = server.get_tenant_token()
    if tenant_token:
        device.set_tenant(tenant_token)
    ca_cert = request.config.getoption("--ca-cert")
    if ca_cert:
        device.set_ca_cert(ca_cert)
    dns_server = request.config.getoption("--dns-server")
    if dns_server:
        device.set_dns_server(dns_server)
    device.set_mac(mac_address)
    yield device
    device.stop()


@pytest.fixture(autouse=True, scope="function")
def teardown():
    yield
    if os.path.exists(helpers.get_header_file()):
        os.remove(helpers.get_header_file())


@pytest.fixture(scope="function", autouse=True)
def cleanup_device(server):
    yield
    server.decommission_device()


@pytest.fixture(scope="function", autouse=True)
def get_coverage(request, get_build_dir):
    yield
    test_name = f"{re.sub(r'[\[\]]', '_', request.node.name)}.info"
    command = [
        "lcov",
        "--capture",
        "--directory",
        path.join(get_build_dir, "modules/mender-mcu"),
        "--output-file",
        path.join(THIS_DIR, test_name),
        "--rc",
        "lcov_branch_coverage=1",
    ]
    exclude = ["--exclude", "*/modules/crypto/*", "--exclude", "*/zephyr/include/*"]
    command.extend(exclude)

    logger.info(f"Generating coverage for {test_name}")
    try:
        subprocess.check_call(command)
    except subprocess.CalledProcessError as err:
        pytest.fail(err.stderr)
    shutil.rmtree(get_build_dir)


@pytest.fixture(scope="session", autouse=True)
def aggregate_coverage():
    yield
    covfiles = Path(THIS_DIR).rglob("test*.info")
    files = [file for file in covfiles if file.is_file()]
    command = ["lcov"]
    for file in files:
        command.extend(["--add-tracefile", str(file)])
    command.extend(["-o", "coverage.lcov"])

    logger.info("Aggregating coverage reports")
    try:
        subprocess.check_call(command)
    except subprocess.CalledProcessError as err:
        pytest.fail(err.stderr)

    for file in files:
        if path.exists(file):
            os.remove(file)
        else:
            pytest.fail()

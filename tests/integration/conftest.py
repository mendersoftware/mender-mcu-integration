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
from device import NativeSim, sanitizer_reports

pytest_plugins = ["hang_report"]

logging.getLogger("requests").setLevel(logging.CRITICAL)

logging.basicConfig()
logging.getLogger().setLevel(logging.DEBUG)

collect_ignore = ["mender_server"]

logger = logging.getLogger(__name__)


@pytest.fixture(scope="session", autouse=True)
def check_variables():
    if "TEST_AUTH_TOKEN" not in os.environ:
        pytest.fail(f"Failed to set TEST_AUTH_TOKEN")


@pytest.fixture(scope="function", autouse=True)
def testlogger(request):
    logging.getLogger().info("%s is starting.... " % __name__)


def pytest_addoption(parser):
    parser.addoption(
        "--host",
        action="store",
        default="docker.mender.io",
        help="Server URL for tests",
    )
    parser.addoption(
        "--sanitize",
        action="store_true",
        default=False,
        help="Build the device with AddressSanitizer and fail tests on sanitizer reports",
    )


def pytest_configure(config):
    NativeSim.sanitize = config.getoption("--sanitize")


@pytest.fixture(scope="session", autouse=True)
def setup_user():
    # for now this just returns auth token from env
    # but for demo server, it should create a user aswell
    return os.getenv("TEST_AUTH_TOKEN")


@pytest.fixture(scope="session", autouse=True)
def server(setup_user, request):
    host_url = request.config.getoption("--host")
    return Server(auth_token=setup_user, host=host_url)


@pytest.fixture(scope="function", autouse=True)
def get_build_dir():
    build_dir = tempfile.mkdtemp()
    yield build_dir
    # Fixtures using the build dir (coverage, sanitizer reports) are torn down
    # before this one, so it is safe to remove it here
    shutil.rmtree(build_dir, ignore_errors=True)


@pytest.fixture(scope="function", autouse=True)
def check_sanitizers(get_build_dir):
    yield
    if not NativeSim.sanitize:
        return
    reports = sanitizer_reports(get_build_dir)
    if reports:
        pytest.fail(
            "Sanitizer reported errors:\n" + "\n".join(reports), pytrace=False
        )


@pytest.fixture(scope="function")
def mac_address():
    return "02:" + random.randbytes(5).hex(":")


@pytest.fixture(scope="function")
def device(server, get_build_dir, mac_address):
    """A native_sim device connected to the test server, stopped after the test.
    It is not compiled yet, so that callbacks and defines can still be set."""
    device = NativeSim(get_build_dir)
    device.set_host(f"https://{server.host}")
    device.set_tenant(server.get_tenant_token())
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

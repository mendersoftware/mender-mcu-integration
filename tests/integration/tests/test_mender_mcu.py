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
import time
import pytest
import helpers
import logging

logger = logging.getLogger(__name__)

from helpers import stdout
from device import NativeSim

import definitions


def test_deployment_abort(server, get_build_dir, mac_address):

    artifact_name = server.upload_artifact(
        "test-artifact", device_types=("test-device",)
    )

    download_body = r"""
    static int counter = 0; \
    if (counter == 0) { \
        printf("Sleeping in download\n"); \
        k_sleep(K_SECONDS(5)); \
    }\
    counter++; \
    """
    helpers.set_callback(definitions.UM_DOWNLOAD_CALLBACK, download_body)

    device = NativeSim(get_build_dir)
    # Set host and tenant in the device
    device.set_host(f"https://{server.host}")

    # Temporary workaround for the PoC
    device.set_tenant(server.get_tenant_token())
    device.set_mac(mac_address)

    try:
        # Start device
        device.start(pristine=True)
        server.accept_device(mac_address)
        device.status.is_authenticated(timeout=60)

        artifact_name = server.upload_artifact(
            "test-artifact", device_types=("test-device",)
        )
        # Create deployment
        server.create_deployment(artifact_name, server.device_id, True)

        # Wait for download callback to sleep so we can abort
        timeout = 60
        start_time = time.time()
        while time.time() - start_time < timeout:
            line = stdout(device)
            if "Sleeping in download\n" in line:
                server.abort_deployment()
                break

        if not device.status.is_aborted(timeout=60):
            pytest.fail("Deployment did not abort")

        logger.info("Deployment aborted")
    finally:
        device.stop()


@pytest.mark.smoke
def test_authenticate(server, get_build_dir, mac_address):
    device = NativeSim(get_build_dir)
    # Set host and tenant in the device
    device.set_host(f"https://{server.host}")

    # Temporary workaround for the PoC
    device.set_tenant(server.get_tenant_token())
    device.set_mac(mac_address)

    try:
        # Start device
        device.start(pristine=True)
        server.accept_device(mac_address)
        device.status.is_authenticated(timeout=60)
        logger.info("Authenticated")
    except:
        logger.debug("=== Device logs follow ===")
        print(device.get_output())
        logger.debug("=== end of device logs ===")
        raise
    finally:
        device.stop()

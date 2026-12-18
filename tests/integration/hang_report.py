# Copyright 2026 Northern.tech AS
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

"""Fail a test that runs for too long, and print what the device was doing.

The report is printed right away instead of through pytest's captured output,
so it is in the job log even if the job is killed afterwards."""

import re
import signal
import traceback

from pathlib import Path

import pytest

# Fire again if the first failure was swallowed by an `except:` in the test
REPEAT_SECONDS = 5


def pytest_addoption(parser):
    parser.addoption(
        "--test-timeout",
        type=int,
        default=600,
        help="Fail a test after this many seconds, 0 to disable (default: 600)",
    )


def _redact(text):
    # Signed download URLs and JWTs
    text = re.sub(r"(https?://[^\s?'\"]+)\?[^\s'\"]+", r"\1?<redacted>", text)
    return re.sub(r"eyJ[\w-]+\.[\w-]+\.[\w-]*", "<redacted>", text)


def _device_state(device):
    proc = getattr(device, "proc", None)
    if proc is None:
        return "never started"
    returncode = proc.poll()
    if returncode is None:
        return f"running (pid {proc.pid})"
    return f"EXITED with {returncode} (negative means killed by that signal)"


def _report(item, frame, timeout):
    parts = [
        f"\n===== {item.nodeid} exceeded {timeout}s =====",
        f"Device process: {_device_state(item.funcargs.get('device'))}",
        "----- Test is at -----",
        "".join(traceback.format_stack(frame, limit=6)),
    ]
    build_dir = item.funcargs.get("get_build_dir")
    # One output file per device start, named <pid>_<time>.out
    outputs = sorted(Path(build_dir).glob("*.out")) if build_dir else []
    if not outputs:
        parts.append("No device output")
    for number, output in enumerate(outputs, start=1):
        parts.append(f"----- Device output, boot {number} of {len(outputs)} -----")
        parts.append(output.read_text(errors="replace"))
    parts.append("===== end of report =====\n")
    return _redact("\n".join(parts))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    timeout = item.config.getoption("--test-timeout")
    if not timeout:
        return (yield)

    reported = False

    def on_timeout(_signum, frame):
        nonlocal reported
        if not reported:
            reported = True
            report = _report(item, frame, timeout)
            capture = item.config.pluginmanager.getplugin("capturemanager")
            with capture.global_and_fixture_disabled():
                print(report, flush=True)
        pytest.fail(f"Test exceeded {timeout}s, see the report above")

    previous = signal.signal(signal.SIGALRM, on_timeout)
    signal.setitimer(signal.ITIMER_REAL, timeout, REPEAT_SECONDS)
    try:
        return (yield)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)

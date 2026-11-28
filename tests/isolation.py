"""Hermetic-test helpers for every legacy test that exercises app_backend.Api.

What this protects
  * app_backend.PLAN_FILE (normally <app folder>/plan_111477.json) is redirected into a per-test temp folder, so a test
    can never create or overwrite the user's real plan file.
  * The fake engine's scenario is stored in a per-test file named by FAKE_SCENARIO_FILE - never in a fixed global path
    such as /tmp/fake_scenario. FAKE_SCENARIO keeps its original meaning (the scenario *value*).
  * Everything modified (module global, environment variables, temp folder) is restored through addCleanup, which runs
    even if setUp half-fails or the test body raises an assertion error.
"""
import os
import shutil
import tempfile
from pathlib import Path

SCENARIO_FILE_ENV = "FAKE_SCENARIO_FILE"
SCENARIO_ENV = "FAKE_SCENARIO"


def _restore_env(name, old):
    if old is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = old


def isolate_api_test(testcase, ab, scenario="ok"):
    """Call from setUp *before* constructing ab.Api(). Returns (tmp_dir, set_scenario)."""
    tmp = Path(tempfile.mkdtemp(prefix="witdl_legacy_"))
    testcase.addCleanup(shutil.rmtree, str(tmp), True)

    old_plan = ab.PLAN_FILE
    ab.PLAN_FILE = tmp / "plan_111477.json"
    testcase.addCleanup(setattr, ab, "PLAN_FILE", old_plan)

    old_session = getattr(ab, "SESSION_FILE", None)
    if old_session is not None:
        ab.SESSION_FILE = tmp / "session.json"
        testcase.addCleanup(setattr, ab, "SESSION_FILE", old_session)

    scen_file = tmp / "fake_scenario"
    for name in (SCENARIO_FILE_ENV, SCENARIO_ENV):
        testcase.addCleanup(_restore_env, name, os.environ.get(name))
    os.environ[SCENARIO_FILE_ENV] = str(scen_file)
    os.environ.pop(SCENARIO_ENV, None)          # the per-run file is the single source of truth for this test

    def set_scenario(value):
        scen_file.write_text(value)

    set_scenario(scenario)
    return tmp, set_scenario

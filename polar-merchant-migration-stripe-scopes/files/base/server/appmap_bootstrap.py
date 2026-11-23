"""Recording bootstrap, imported from tests/conftest.py only when APPMAP is set.

Two things have to happen before any application module is imported:

* SQLAlchemy's SQL capture listener is not auto-imported by the Python agent, so
  without this import a recording holds no sql_query events.
* githubkit installs meta path finders whose find_spec is a classmethod. The
  agent wraps the raw classmethod object, and calling it raises TypeError on
  Python 3.13 and later, which aborts the import of polar. Importing githubkit
  with the agent's meta path observer detached keeps those two finders
  unwrapped, so githubkit imports normally; nothing inside githubkit is
  recorded as a result.
"""

import sys

import appmap.sqlalchemy  # noqa: F401

_observer = sys.meta_path
_before = list(_observer)
sys.meta_path = list(_observer)

import githubkit  # noqa: E402,F401

_added = [finder for finder in sys.meta_path if finder not in _before]
sys.meta_path = _observer
for _finder in reversed(_added):
    _observer._meta_path.insert(0, _finder)

# The agent's FastAPI hook reads the endpoint as the second positional argument
# of APIRouter.add_api_route. FastAPI itself passes it by keyword from
# FastAPI.add_api_route, which polar.kit.versioning uses for every versioned
# route, and the hook raises IndexError before the app can be built. Unwinding
# the hook costs nothing here: endpoints live in the polar package and are
# instrumented by the package rules, and HTTP events come from the middleware.
import appmap.fastapi  # noqa: E402,F401
import fastapi.routing  # noqa: E402

_add_api_route = fastapi.routing.APIRouter.add_api_route
_unwrapped = getattr(_add_api_route, "__wrapped__", None)
if _unwrapped is not None:
    fastapi.routing.APIRouter.add_api_route = _unwrapped

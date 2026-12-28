"""Who owns each setting, and what to do with a variable whose setting moved.

ONE OWNER PER SETTING (hmkit blocks/settings.md, "One owner per setting";
hmtrip#82). A setting is either deploy-time - an environment variable, read at
start, never shown as a control - or it is a row in `settings` with a control on
a page and nothing else writes it. Never both. "The environment is the default
and the page overrides it" produced, in hmedia, a page that owned a setting it
could be overruled on by a value nobody reading the page could see.

`STORED` is where that is DECLARED, and tests/test_config.py reads it rather
than guessing from names: matching a stored key against its uppercased name is a
naming convention, and hmedia's twin that escaped it was called something else.
Each entry names the module that owns the row, the page that edits it, and the
only environment variables that module may read while doing so.
"""
from __future__ import annotations

import os
import sys
from typing import Mapping


# stored key -> (owning module, where it is edited, env the owner may read).
# The Places key is the app's own (app/plugins.py), set in HMC's page of the app under Plugins.
# No provider key is stored here: the models are called through HMC's gateway, which holds
# the keys (app/hmai.py). HMTRIP_HMC_URL and HMTRIP_HMC_APP_KEY are read by app.settings_store for
# the settings and by app.hmai for the gateway; they reach HMC, and None is a second source of a key.
STORED = {
    "places.key": ("app.gplaces",
                   "HMC -> Settings -> Apps -> HMTrip -> Plugins -> Google Places",
                   ()),
}

# WHAT MOVED OUT OF THE ENVIRONMENT, AND WHERE IT WENT. Empty today: the only
# stored setting was born a row (1.6.0) and never had a variable. It exists now
# because #85 moves the first credential out of HMTRIP_ADMIN_HASH, and a removed
# variable that is still set must be REFUSED, not ignored - deleting the read
# turns "the environment silently wins" into "the environment is silently
# discarded", the same fault facing the other way.
#
# Every value is a path a person can follow in the interface; a name alone is
# not an answer. Take the variable out of hm-deploy.json in the same pass, since
# that is what HMC installs from. And before removing a line from a manifest,
# write the value it carried into the new owner - a default that moves is a
# behaviour change even when no code path knows it.
#
# HMTRIP_ADMIN_HASH (hmtrip#182) is ignored, not listed here: the live pod still
# carries it from the deploy label before 2.43, and refusing it would stop the
# Update that removes the reason for it. Nothing reads it.
MOVED: dict[str, str] = {}


def refuse_moved(env: Mapping[str, str] | None = None) -> None:
    """Stop the process if a moved variable is still set, naming where it went.

    Called at import of both entry points (web and the Telegram runner), so the
    refusal lands when the container starts rather than the first time somebody
    presses the control the variable used to own.

    An EMPTY value is not a value: `NAME: ""` in a manifest says nothing, and
    refusing to start over it would strand a deployment on a line that changes
    no behaviour.
    """
    env = os.environ if env is None else env
    found = [n for n in MOVED if env.get(n)]
    if not found:
        return
    sys.exit("These settings moved out of the environment and into the app, "
             "where one place owns each of them (hmtrip#82). Unset them in the "
             "deployment and set them there instead:\n"
             + "\n".join(f"  {n} -> {MOVED[n]}" for n in found))

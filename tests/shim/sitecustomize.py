"""Test only: points the installed, unmodified command at a local fake forum. Never part of the package.

The released connector has no setting for the address, so the tests replace the constant inside their own process.
"""

import os

from politsim_mcp import upstream

upstream.API_ROOT = os.environ["TEST_API_ROOT"]

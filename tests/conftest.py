"""Isolate storage before any test module imports Keepstack's config singleton."""
import os
import tempfile

os.environ["KEEPSTACK_DATA_DIR"] = tempfile.mkdtemp(prefix="keepstack-test-")
os.environ["KEEPSTACK_AI_ENABLED"] = "false"

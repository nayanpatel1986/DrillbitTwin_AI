"""Lets "pytest" run as checked out: the application refuses to import without these two settings."""
import os
import tempfile

os.environ.setdefault("JWT_SECRET", "test-only")
# Parallel workers inherit the environment of the first process, so each one makes its own database file.
if "DATABASE_URL" not in os.environ or os.environ.get("DRILLBIT_TEST_OWN_DB") == "1":
    os.environ["DRILLBIT_TEST_OWN_DB"] = "1"
    os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(prefix="drillbit-test-"), "test.db")

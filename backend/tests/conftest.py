"""Runs before any test module imports the app: always use a throwaway database."""
import os
import tempfile

os.environ["DB_URL"] = f"sqlite:///{tempfile.mkdtemp()}/test.db"
os.environ["COOKIE_SECURE"] = "0"  # the test client talks plain http
os.environ["OWNER_USERNAME"] = "demo-owner"

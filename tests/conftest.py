"""Tests run against a small real database (30,000 units), built once per session."""

import os

import pytest

from linewatch import config, db
from linewatch.seed import seed

# Set LW_TEST_DATABASE to run parts of the suite side by side, each in its own database.
TEST_DATABASE = os.environ.get("LW_TEST_DATABASE", "linewatch_test")
config.DATABASE = TEST_DATABASE


@pytest.fixture(scope="session")
def database():
    seed(TEST_DATABASE, seed_no=42, units=30_000, wording="dev", direct=True)
    return TEST_DATABASE


@pytest.fixture
def conn(database):
    """Owner connection. Whatever a test changes is rolled back."""
    with db.connect(database) as connection:
        yield connection
        connection.rollback()

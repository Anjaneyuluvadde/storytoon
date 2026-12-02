import os

# Provide a default test database URL before test modules import app.main.
# Tests verifying missing-config fail-fast explicitly clear this variable.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://storytoon:storytoon@localhost:5432/storytoon_test",
)

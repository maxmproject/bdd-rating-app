import os

# app start-up data migrations (V11 import etc.) are tested explicitly in test_migrations.py
os.environ.setdefault("BDD_SKIP_MIGRATIONS", "1")

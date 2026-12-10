"""Tests for reading settings from .env files and the environment."""

import pytest

from insurance_bot.config import database_url, load_env_file, parse_env_lines


def test_env_lines_are_parsed():
    lines = ["# comment", "", "POSTGRES_USER=bot", 'DATABASE_URL="postgresql://a:b@h:5433/db"',
             "export POSTGRES_PORT=5433", "not a setting"]
    assert parse_env_lines(lines) == {
        "POSTGRES_USER": "bot",
        "DATABASE_URL": "postgresql://a:b@h:5433/db",
        "POSTGRES_PORT": "5433",
    }


def test_env_file_does_not_override_existing_values(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=from-file\nOTHER=x\n")
    environ = {"DATABASE_URL": "already-set"}

    load_env_file(env_file, environ)

    assert environ == {"DATABASE_URL": "already-set", "OTHER": "x"}


def test_missing_env_file_is_ignored(tmp_path):
    environ = {}
    load_env_file(tmp_path / "nope.env", environ)
    assert environ == {}


def test_missing_database_url_explains_the_fix():
    with pytest.raises(RuntimeError, match="cp .env.example .env"):
        database_url({})

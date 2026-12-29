"""Guards on what must never be committed: secrets, market data, models."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_gitignore_protects_secrets_data_and_models():
    ignored = set(ROOT.joinpath(".gitignore").read_text().split())
    for entry in [".env", "data/", "models/"]:
        assert entry in ignored, entry


def test_env_example_has_no_real_password():
    text = ROOT.joinpath(".env.example").read_text()
    assert "POSTGRES_PASSWORD=change-me" in text

from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app import local_boot
from app.store import settings
from app.voice import vonage


def test_resolve_relative_vonage_private_key_from_repo_root(tmp_path, monkeypatch):
    fake_root = tmp_path / "repo"
    secret_dir = fake_root / ".secrets"
    secret_dir.mkdir(parents=True)
    key_file = secret_dir / "vonage-private.key"

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    key_file.write_text(pem, encoding="utf-8")

    monkeypatch.setattr(vonage, "ROOT", fake_root)
    server_cwd = fake_root / "server"
    server_cwd.mkdir()
    monkeypatch.chdir(server_cwd)

    resolved = vonage.resolve_vonage_private_key_path(".secrets/vonage-private.key")
    assert resolved == key_file
    assert vonage.resolve_vonage_private_key_path(str(key_file)) == key_file

    token = vonage.build_vonage_app_jwt("app-123", ".secrets/vonage-private.key")
    claims = jwt.decode(token, pub_pem, algorithms=["RS256"])
    assert claims["application_id"] == "app-123"


def test_sync_vonage_updates_env_and_reports_missing_key(tmp_path, monkeypatch):
    fake_root = tmp_path / "repo"
    fake_root.mkdir()
    env_file = fake_root / ".env"
    env_file.write_text(
        "PUBLIC_WEBHOOK_BASE_URL=https://old.ngrok-free.app\nVONAGE_PRIVATE_KEY_PATH=.secrets/vonage-private.key\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(local_boot, "ROOT", fake_root)
    monkeypatch.setattr(vonage, "ROOT", fake_root)
    monkeypatch.setattr(settings, "vonage_application_id", "app-123")
    monkeypatch.setattr(settings, "vonage_private_key_path", ".secrets/vonage-private.key")

    result = local_boot.sync_vonage("https://new-tunnel.ngrok-free.app/")
    assert result == "MISSING_KEY"
    assert "PUBLIC_WEBHOOK_BASE_URL=https://new-tunnel.ngrok-free.app" in env_file.read_text(encoding="utf-8")

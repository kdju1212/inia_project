from pathlib import Path

from pipeline.core.settings import load_settings


def _write_minimal_config(root: Path) -> None:
    (root / "config.yaml").write_text("version: 1\nbudget:\n  daily_usd: 5\n", encoding="utf-8")
    (root / "rules.yaml").write_text("allow_public_upload: false\n", encoding="utf-8")


def test_load_settings_reads_config_and_rules(tmp_path: Path, monkeypatch):
    _write_minimal_config(tmp_path)
    monkeypatch.delenv("MOCK", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    settings = load_settings(repo_root=tmp_path)

    assert settings.config["budget"]["daily_usd"] == 5
    assert settings.rules["allow_public_upload"] is False
    assert len(settings.config_version) == 8


def test_provider_without_key_is_mock(tmp_path: Path, monkeypatch):
    _write_minimal_config(tmp_path)
    monkeypatch.delenv("MOCK", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    settings = load_settings(repo_root=tmp_path)

    assert settings.is_mock("llm") is True


def test_provider_with_key_is_not_mock(tmp_path: Path, monkeypatch):
    _write_minimal_config(tmp_path)
    monkeypatch.delenv("MOCK", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")

    settings = load_settings(repo_root=tmp_path)

    assert settings.is_mock("llm") is False


def test_mock_env_forces_all_providers_mock(tmp_path: Path, monkeypatch):
    _write_minimal_config(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("MOCK", "1")

    settings = load_settings(repo_root=tmp_path)

    assert settings.mock_all is True
    assert settings.is_mock("llm") is True


def test_config_version_changes_when_config_changes(tmp_path: Path, monkeypatch):
    _write_minimal_config(tmp_path)
    monkeypatch.delenv("MOCK", raising=False)
    first = load_settings(repo_root=tmp_path).config_version

    (tmp_path / "config.yaml").write_text("version: 2\nbudget:\n  daily_usd: 99\n", encoding="utf-8")
    second = load_settings(repo_root=tmp_path).config_version

    assert first != second


def test_placeholder_image_provider_forces_mock_images(tmp_path, monkeypatch):
    import shutil

    import yaml

    from pipeline.core.settings import REPO_ROOT, load_settings

    for name in ("config.yaml", "rules.yaml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    monkeypatch.delenv("MOCK", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    cfg = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    cfg["images"]["provider"] = "gemini"
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    assert not load_settings(tmp_path).is_mock("images")
    cfg["images"]["provider"] = "placeholder"
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    assert load_settings(tmp_path).is_mock("images")


def test_cloudflare_provider_uses_cloudflare_token(tmp_path, monkeypatch):
    import shutil

    import yaml

    from pipeline.clients import get_client
    from pipeline.clients.images_cloudflare import CloudflareImageClient
    from pipeline.core.settings import REPO_ROOT, load_settings

    for name in ("config.yaml", "rules.yaml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    cfg = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    cfg["images"]["provider"] = "cloudflare"
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    monkeypatch.delenv("MOCK", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    assert load_settings(tmp_path).is_mock("images")  # Gemini 키만 있으면 목
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    settings = load_settings(tmp_path)
    assert not settings.is_mock("images")
    assert isinstance(get_client("images", settings), CloudflareImageClient)

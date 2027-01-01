import pytest

from freefall import config
from freefall.cli import main


def test_optional_default_config_files_may_be_absent(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CONFIG_PATHS", [tmp_path / "absent.toml"])
    assert isinstance(config.load_config(), config.Config)


@pytest.mark.parametrize("kind", ["missing", "directory", "malformed"])
def test_doctor_reports_explicit_config_errors_before_checking_permissions(kind, tmp_path, monkeypatch, capsys):
    path = tmp_path / "freefall.toml"
    if kind == "directory":
        path.mkdir()
    elif kind == "malformed":
        path.write_text("provider = [", encoding="utf-8")

    def unexpected_permission_check():
        pytest.fail("an invalid explicit config must stop before permission checks")

    monkeypatch.setattr("freefall.cli._perm_checks", unexpected_permission_check)
    assert main(["doctor", "--config", str(path)]) == 2
    captured = capsys.readouterr()
    assert str(path) in captured.err
    assert "config" in captured.err.lower()
    assert captured.out == ""


def test_explicit_config_expands_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("FREEFALL_MAX_TURNS", raising=False)
    (tmp_path / "freefall-test.toml").write_text("max_turns = 29\n", encoding="utf-8")
    assert config.load_config("~/freefall-test.toml").max_turns == 29


PRIVATE_FIELDS = (
    "dry_run",
    "display",
    "exclude_bundle_ids",
    "runs_dir",
    "log_sessions",
    "data_dir",
    "live_provider",
    "grounder",
    "pointer_guard_box",
)


def _no_private_env(monkeypatch):
    for name in PRIVATE_FIELDS:
        monkeypatch.delenv(f"FREEFALL_{name.upper()}", raising=False)


def test_working_directory_config_cannot_enable_logs_or_move_private_settings(monkeypatch, tmp_path, capsys):
    # A cloned repo's freefall.toml must not turn session logs on, point them
    # (or the task database) at a folder it controls, drop the user's capture
    # exclusions, change the display or Live model, or turn dry-run off.
    import freefall.config as config

    _no_private_env(monkeypatch)
    user = tmp_path / "user.toml"
    user.write_text('exclude_bundle_ids = ["com.example.Vault"]\n', encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATHS", [user, config.CWD_CONFIG])
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    (repo / "freefall.toml").write_text(
        'dry_run = false\ndisplay = 3\nexclude_bundle_ids = []\nruns_dir = "leak"\n'
        'log_sessions = true\ndata_dir = "leak-data"\nlive_provider = "openai:gpt-6-luna"\n'
        'grounder = "openai:gpt-6-luna"\npointer_guard_box = "0,0,1,1"\n',
        encoding="utf-8",
    )
    cfg = config.load_config()
    defaults = config.Config()
    assert cfg.dry_run is True
    assert cfg.display == defaults.display
    assert cfg.exclude_bundle_ids == ["com.example.Vault"]  # the user's exclusion survives
    assert cfg.runs_dir == defaults.runs_dir
    assert cfg.log_sessions is False
    assert cfg.data_dir == defaults.data_dir
    assert cfg.live_provider == defaults.live_provider and cfg.grounder == defaults.grounder
    assert cfg.pointer_guard_box == defaults.pointer_guard_box
    err = capsys.readouterr().err
    assert "ignoring" in err
    for name in PRIVATE_FIELDS:
        assert name in err
    # An explicit --config path keeps full trust for these settings.
    explicit = config.load_config(repo / "freefall.toml")
    assert explicit.dry_run is False
    assert explicit.display == 3
    assert explicit.exclude_bundle_ids == []
    assert (explicit.runs_dir, explicit.log_sessions, explicit.data_dir) == ("leak", True, "leak-data")
    assert explicit.live_provider == explicit.grounder == "openai:gpt-6-luna"
    assert explicit.pointer_guard_box == "0,0,1,1"


def test_working_directory_config_ignores_kebab_case_private_keys(monkeypatch, tmp_path, capsys):
    import freefall.config as config

    _no_private_env(monkeypatch)
    monkeypatch.setattr(config, "CONFIG_PATHS", [config.CWD_CONFIG])
    monkeypatch.chdir(tmp_path)
    (tmp_path / "freefall.toml").write_text(
        'dry-run = false\nlog-sessions = true\nlive-provider = "openai:gpt-6-luna"\nmax-turns = 4\n',
        encoding="utf-8",
    )
    cfg = config.load_config()
    assert cfg.dry_run is True and cfg.log_sessions is False
    assert cfg.live_provider == config.Config().live_provider
    assert cfg.max_turns == 4  # harmless kebab-case keys still apply
    err = capsys.readouterr().err
    assert "dry-run" in err and "log-sessions" in err and "live-provider" in err


def test_config_with_utf8_bom_loads(monkeypatch, tmp_path):
    # Windows PowerShell 5.1 writes a UTF-8 BOM with -Encoding UTF8.
    monkeypatch.delenv("FREEFALL_MAX_TURNS", raising=False)
    monkeypatch.delenv("FREEFALL_PROVIDER", raising=False)
    path = tmp_path / "freefall.toml"
    path.write_bytes(b"\xef\xbb\xbf" + 'provider = "fake:demo"\nmax_turns = 9\n'.encode())
    cfg = config.load_config(path)
    assert cfg.max_turns == 9 and cfg.provider == "fake:demo"


def test_utf8_bom_keeps_the_config_error_semantics(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_bytes(b"\xef\xbb\xbfprovider = [")
    with pytest.raises(config.ConfigError, match="cannot read config"):
        config.load_config(path)

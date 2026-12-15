from pathlib import Path

from app.automation import dispatcher
from app.automation import safety


def test_report_rejects_sibling_prefix_and_symlink_escape(tmp_path, monkeypatch):
    root = tmp_path / 'work'
    root.mkdir()
    outside = tmp_path / 'work-escape'
    outside.mkdir()
    home = tmp_path / 'home'
    home.mkdir()
    (root / 'link').symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr(safety, '_BLOCKED_PATH_PREFIXES', [])
    monkeypatch.setattr(Path, 'cwd', classmethod(lambda cls: root))

    obj = dispatcher.ActionDispatcher.__new__(dispatcher.ActionDispatcher)
    obj._llm_generator = None
    obj._host = None
    obj.desktop = None
    for target in (outside / 'bad.md', root / 'link' / 'bad.md'):
        result = obj._handle_skill('write_report', {'markdown': '# Report\n\nHello', 'output_path': str(target), 'open': False})
        assert not (outside / 'bad.md').exists()
        assert str(home / 'Documents' / 'bad.md') in result
    result = obj._handle_skill('write_report', {'markdown': '# Report\n\nHello', 'output_path': str(root / 'good.md'), 'open': False})
    assert (root / 'good.md').exists(), result


def test_report_never_uses_filesystem_root_or_blocked_cwd_as_allowlist(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    home.mkdir()
    blocked = tmp_path / 'reserved'
    blocked.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr(safety, '_BLOCKED_PATH_PREFIXES', [blocked])
    # Keep the temporary test tree outside the special /tmp allowance.
    monkeypatch.setattr(dispatcher, '_REPORT_TEMP_ROOT', tmp_path / 'unused', raising=False)
    obj = dispatcher.ActionDispatcher.__new__(dispatcher.ActionDispatcher)
    obj._llm_generator = None
    obj._host = None
    obj.desktop = None
    for cwd, target in [(Path('/'), outside / 'outside.md'), (Path('/'), blocked / 'root.md'), (blocked, blocked / 'cwd.md')]:
        monkeypatch.setattr(Path, 'cwd', classmethod(lambda cls: cwd))
        result = obj._handle_skill('write_report', {'markdown': '# Report', 'output_path': str(target), 'open': False})
        assert not target.exists()
        assert str(home / 'Documents' / target.name) in result


def test_reserved_temp_target_and_fallback_symlink_are_rejected(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    home.mkdir()
    reserved = tmp_path / 'reserved'
    reserved.mkdir()
    (home / 'Documents').symlink_to(reserved, target_is_directory=True)
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr(safety, '_BLOCKED_PATH_PREFIXES', [reserved])
    monkeypatch.setattr(dispatcher, '_REPORT_TEMP_ROOT', tmp_path)
    obj = dispatcher.ActionDispatcher.__new__(dispatcher.ActionDispatcher)
    obj._llm_generator = None
    obj._host = None
    obj.desktop = None
    result = obj._handle_skill('write_report', {'markdown': '# Report', 'output_path': str(reserved / 'bad.md'), 'open': False})
    assert 'Error:' in result
    assert not (reserved / 'bad.md').exists()


def test_reserved_root_is_checked_through_symlink(tmp_path, monkeypatch):
    reserved = tmp_path / 'reserved'
    reserved.mkdir()
    alias = tmp_path / 'alias'
    alias.symlink_to(reserved, target_is_directory=True)
    monkeypatch.setattr(safety, '_BLOCKED_PATH_PREFIXES', [alias])
    assert safety.path_blocked((reserved / 'bad.md').resolve())

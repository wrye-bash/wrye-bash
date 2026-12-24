# -*- coding: utf-8 -*-
#
# GPL License and Copyright Notice ============================================
#  This file is part of Wrye Bash.
#
#  Wrye Bash is free software: you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation, either version 3
#  of the License, or (at your option) any later version.
#
#  Wrye Bash is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Wrye Bash.  If not, see <https://www.gnu.org/licenses/>.
#
#  Wrye Bash copyright (C) 2005-2009 Wrye, 2010-2026 Wrye Bash Team
#  https://github.com/wrye-bash
#
# =============================================================================
"""Tests for the wbnexus module. All names and numbers are made up."""
import json
import os
import sys
import time

import pytest

from ...bosh import wbnexus
from ...bosh.wbnexus import MAYBE, RESULTS_NAME, UPDATE, NexusResults, \
    game_domain, nexus_mark

_GAME = 'examplegame'
_NAME = 'Example Mod 1 1.0 2026-01-01T00-00Z abc.7z'

def _entry(size=100, **kwargs):
    return {'mod_id': 1, 'file_id': 2, 'version': '1.0', 'category_id': 1,
            'size': size, 'identified_by': 'name',
            'checked': '2026-01-01T00:00:00Z', **kwargs}

def _write(folder, packages=None, game=_GAME, fmt=1, mtime=None):
    path = folder / RESULTS_NAME
    data = {'format': fmt, 'game_domain': game,
            'packages': {_NAME: _entry()} if packages is None else packages}
    path.write_text(json.dumps(data), encoding='utf-8')
    if mtime is not None:
        os.utime(path, (mtime, mtime))

def test_no_file(tmp_path):
    assert NexusResults(tmp_path, _GAME).entry(_NAME, 100) is None

def test_entry(tmp_path):
    _write(tmp_path)
    assert NexusResults(tmp_path, _GAME).entry(_NAME, 100) == _entry()

def test_name_ignores_case(tmp_path):
    _write(tmp_path)
    assert NexusResults(tmp_path, _GAME).entry(_NAME.upper(), 100)

def test_other_size(tmp_path):
    _write(tmp_path)
    assert NexusResults(tmp_path, _GAME).entry(_NAME, 101) is None

def test_other_name(tmp_path):
    _write(tmp_path)
    assert NexusResults(tmp_path, _GAME).entry('Other.7z', 100) is None

def test_other_game(tmp_path):
    _write(tmp_path, game='othergame')
    assert NexusResults(tmp_path, _GAME).entry(_NAME, 100) is None

def test_unknown_format(tmp_path):
    _write(tmp_path, fmt=2)
    assert NexusResults(tmp_path, _GAME).entry(_NAME, 100) is None

def test_broken_files(tmp_path):
    for text in ('', '{', '[]', '{"format": 1}', '{"format": 1, '
            f'"game_domain": "{_GAME}", "packages": []}}'):
        (tmp_path / RESULTS_NAME).write_text(text, encoding='utf-8')
        assert NexusResults(tmp_path, _GAME).entry(_NAME, 100) is None

def test_bad_entry_skipped(tmp_path):
    _write(tmp_path, packages={_NAME: 'not an entry', 'B.7z': _entry(5)})
    results = NexusResults(tmp_path, _GAME)
    assert results.entry(_NAME, 100) is None
    assert results.entry('B.7z', 5) == _entry(5)

def test_reads_again_when_changed(tmp_path):
    _write(tmp_path, mtime=1_000_000)
    results = NexusResults(tmp_path, _GAME, min_interval=0)
    assert results.entry(_NAME, 100)['version'] == '1.0'
    _write(tmp_path, packages={_NAME: _entry(version='1.1')},
        mtime=1_000_010)
    assert results.entry(_NAME, 100)['version'] == '1.1'

def test_reads_once_when_unchanged(tmp_path, monkeypatch):
    _write(tmp_path)
    results = NexusResults(tmp_path, _GAME)
    reads = []
    real_read = results._read
    monkeypatch.setattr(results, '_read',
        lambda: reads.append(1) or real_read())
    for _ in range(3):
        assert results.entry(_NAME, 100)
    assert len(reads) == 1

def test_file_removed(tmp_path):
    _write(tmp_path)
    results = NexusResults(tmp_path, _GAME, min_interval=0)
    assert results.entry(_NAME, 100)
    (tmp_path / RESULTS_NAME).unlink()
    assert results.entry(_NAME, 100) is None

def test_looks_at_file_at_most_once_a_second(tmp_path):
    results = NexusResults(tmp_path, _GAME)
    assert results.entry(_NAME, 100) is None
    _write(tmp_path) # too soon after the last look to be seen
    assert results.entry(_NAME, 100) is None

def test_game_domain():
    assert game_domain('https://www.nexusmods.com/examplegame/') == \
        'examplegame'
    assert game_domain('https://www.nexusmods.com/examplegame') == \
        'examplegame'
    assert game_domain('') == ''

# Marks -----------------------------------------------------------------------
def _new(fid, name='New.7z', version='2.0'):
    return {'file_id': fid, 'file_name': name, 'version': version}

def _no_name(_name): return False

def test_mark_update():
    ent = _entry(update=_new(3))
    assert nexus_mark(ent, frozenset(), _no_name) == (
        UPDATE, [(3, 'New.7z', '2.0')])

def test_mark_update_ignored_or_present():
    ent = _entry(update=_new(3))
    assert nexus_mark(ent, frozenset({3}), _no_name) == ('', [])
    assert nexus_mark(ent, frozenset(), lambda n: n == 'New.7z') == ('', [])

def test_mark_maybe():
    ent = _entry(maybe=[_new(4, 'A.7z'), _new(5, 'B.7z'), 'junk'])
    assert nexus_mark(ent, frozenset({4}), _no_name) == (
        MAYBE, [(5, 'B.7z', '2.0')])
    assert nexus_mark(ent, frozenset({4, 5}), _no_name) == ('', [])

def test_mark_nothing():
    assert nexus_mark(None, frozenset(), _no_name) == ('', [])
    assert nexus_mark(_entry(), frozenset(), _no_name) == ('', [])
    assert nexus_mark(_entry(update={'file_id': 'x'}), frozenset(),
                      _no_name) == ('', [])

def test_results_for(tmp_path):
    assert wbnexus.results_for(tmp_path, '') is None
    assert wbnexus.results_for(tmp_path, _GAME) is \
        wbnexus.results_for(tmp_path, _GAME)

class _Inst:
    is_marker = False
    def __init__(self, name, size, ignored=()):
        self.fn_key, self.fsize = name, size
        self.extras_dict = {wbnexus.IGNORED_KEY: list(ignored)}

def test_package_mark(tmp_path, monkeypatch):
    from ... import bass, bush
    monkeypatch.setitem(bass.dirs, 'installers', tmp_path)
    monkeypatch.setattr(bush.game, 'nexusUrl',
                        f'https://www.nexusmods.com/{_GAME}/')
    _write(tmp_path, packages={_NAME: _entry(update=_new(3, 'New.7z', '2'))})
    mark, text = wbnexus.package_mark(_Inst(_NAME, 100), _no_name)
    assert mark == UPDATE and 'New.7z' in text and '2' in text
    assert wbnexus.package_mark(_Inst(_NAME, 100, ignored=[3]),
                                _no_name) == ('', '')
    assert wbnexus.package_mark(_Inst(_NAME, 99), _no_name) == ('', '')
    monkeypatch.setattr(bush.game, 'nexusUrl', '')
    assert wbnexus.package_mark(_Inst(_NAME, 100), _no_name) == ('', '')

# Running the downloader ------------------------------------------------------
_FAKE = """import json, sys, time
args = sys.argv[1:]
assert args[0] == '--check-updates', args
folder, game = args[1], args[2]
ids = json.load(open(args[args.index('--ids') + 1], encoding='utf-8'))
only = [args[i + 1] for i, a in enumerate(args) if a == '--only']
if 'sleep' in only:
    time.sleep(30)
print('@progress 1/1 A.7z', flush=True)
if 'slow' in only:
    time.sleep(1)
print('ids', sorted(ids.items()), 'only', only)
json.dump({'format': 1, 'game_domain': game, 'packages': {
    'A.7z': {'size': 1, 'mod_id': ids.get('A.7z', 9)}}},
    open(folder + '/wbnexus.json', 'w', encoding='utf-8'))
sys.exit(1)
"""

@pytest.fixture
def fake_downloader(tmp_path):
    """A stand-in for the downloader: a .bat that runs a Python script."""
    script = tmp_path / 'fake.py'
    script.write_text(_FAKE, encoding='utf-8')
    bat = tmp_path / 'fake.bat'
    bat.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding='utf-8')
    folder = tmp_path / 'installers'
    folder.mkdir()
    return str(bat), folder

@pytest.mark.skipif(os.name != 'nt', reason='the stand-in is a .bat')
def test_run_check(fake_downloader):
    exe, folder = fake_downloader
    results = wbnexus.results_for(folder, _GAME)
    assert results.entry('A.7z', 1) is None # looked just now: no file
    code, printed = wbnexus.run_check(exe, folder, _GAME, {'A.7z': 5},
        only=['A.7z'], wait=lambda step: None)
    assert code == 1
    assert "ids [('A.7z', 5)] only ['A.7z']" in printed
    assert '@progress' not in printed
    # Seen at once, though it was looked at less than a second ago
    assert results.entry('A.7z', 1)['mod_id'] == 5

@pytest.mark.skipif(os.name != 'nt', reason='the stand-in is a .bat')
def test_run_check_stopped(fake_downloader):
    exe, folder = fake_downloader
    class Stop(Exception): pass
    def _stop(_step): raise Stop
    start = time.monotonic()
    with pytest.raises(Stop):
        wbnexus.run_check(exe, folder, _GAME, {}, only=['sleep'], wait=_stop)
    assert time.monotonic() - start < 10

def test_run_check_no_exe(tmp_path):
    with pytest.raises(OSError):
        wbnexus.run_check(str(tmp_path / 'missing.exe'), tmp_path, _GAME, {})

@pytest.mark.skipif(os.name != 'nt', reason='the stand-in is a .bat')
def test_run_check_tells_the_step(fake_downloader):
    exe, folder = fake_downloader
    steps = set()
    wbnexus.run_check(exe, folder, _GAME, {}, only=['slow'],
                      wait=steps.add)
    assert '1/1 A.7z' in steps

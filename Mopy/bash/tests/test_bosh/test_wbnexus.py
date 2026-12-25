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
from ...bosh.wbnexus import MAYBE, RESULTS_NAME, RESUMED_KEY, UPDATE, \
    NexusResults, game_domain, nexus_mark

_GAME = 'examplegame'
_NAME = 'Example Mod 1 1.0 2026-01-01T00-00Z abc.7z'

def _entry(size=100, **kwargs):
    return {'mod_id': 1, 'file_id': 2, 'version': '1.0', 'category_id': 1,
            'size': size, 'identified_by': 'name',
            'checked': '2026-01-01T00:00:00Z', **kwargs}

def _not_found(mod_id, size=100, checked='2026-01-02T00:00:00Z'):
    return {'mod_id': mod_id, 'size': size, 'not_found': True,
            'checked': checked}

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

def test_mark_choices():
    ent = _entry(choices=[_new(3, 'A.7z'), _new(4, 'B.7z'), 'junk'])
    assert nexus_mark(ent, frozenset(), _no_name) == (
        UPDATE, [(3, 'A.7z', '2.0'), (4, 'B.7z', '2.0')])
    assert nexus_mark(ent, frozenset({3}), _no_name) == (
        UPDATE, [(4, 'B.7z', '2.0')])
    assert nexus_mark(ent, frozenset({3, 4}), _no_name) == ('', [])
    # one of them is in Bash Installers: the choice was made
    assert nexus_mark(ent, frozenset(), lambda n: n == 'B.7z') == ('', [])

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

def _use_folder(monkeypatch, folder):
    """Make folder Bash Installers of a game on Nexus."""
    from ... import bass, bush
    monkeypatch.setitem(bass.dirs, 'installers', folder)
    monkeypatch.setattr(bush.game, 'nexusUrl',
                        f'https://www.nexusmods.com/{_GAME}/')

_GONE = 'Gone Mod-111-1-0-1600000001.7z'

def test_package_mark(tmp_path, monkeypatch):
    from ... import bush
    _use_folder(monkeypatch, tmp_path)
    _write(tmp_path, packages={_NAME: _entry(update=_new(3, 'New.7z', '2')),
                               _GONE: _not_found(111)})
    mark, text = wbnexus.package_mark(_Inst(_NAME, 100), _no_name)
    assert mark == UPDATE and 'New.7z' in text and '2' in text
    assert wbnexus.package_mark(_Inst(_NAME, 100, ignored=[3]),
                                _no_name) == ('', '')
    assert wbnexus.package_mark(_Inst(_NAME, 99), _no_name) == ('', '')
    mark, text = wbnexus.package_mark(_Inst(_GONE, 100), _no_name)
    assert mark == '' and 'not found' in text
    _write(tmp_path, packages={_NAME: _entry(choices=[
        _new(3, 'A.7z', '2'), _new(4, 'B.7z', '3')])}, mtime=1_000_000)
    wbnexus.game_results().look_again()
    mark, text = wbnexus.package_mark(_Inst(_NAME, 100), _no_name)
    assert mark == UPDATE and 'A.7z (2), B.7z (3)' in text
    monkeypatch.setattr(bush.game, 'nexusUrl', '')
    assert wbnexus.package_mark(_Inst(_NAME, 100), _no_name) == ('', '')

def test_skips_checks(tmp_path, monkeypatch):
    _use_folder(monkeypatch, tmp_path)
    found = 'Found Mod-222-1-0-1600000001.7z'
    _write(tmp_path, packages={_GONE: _not_found(111),
                               found: _entry(mod_id=222)})
    gone = _Inst(_GONE, 100)
    assert wbnexus.skips_checks(gone)
    assert not wbnexus.skips_checks(gone, 222) # its Mod ID is another now
    assert not wbnexus.skips_checks(_Inst(_GONE, 99)) # another archive now
    assert not wbnexus.skips_checks(_Inst(found, 100))
    assert not wbnexus.skips_checks(_Inst('Other.7z', 100)) # never checked

def test_resume_checks(tmp_path, monkeypatch):
    _use_folder(monkeypatch, tmp_path)
    _write(tmp_path, packages={_GONE: _not_found(111)}, mtime=1_000_000)
    gone = _Inst(_GONE, 100)
    assert wbnexus.resume_checks(gone)
    assert gone.extras_dict[RESUMED_KEY] == '2026-01-02T00:00:00Z'
    assert not wbnexus.skips_checks(gone)
    assert not wbnexus.resume_checks(gone) # nothing left to resume
    # A later check reports its mod not found again
    _write(tmp_path, packages={_GONE: _not_found(
        111, checked='2026-01-03T00:00:00Z')}, mtime=1_000_010)
    wbnexus.game_results().look_again()
    assert wbnexus.skips_checks(gone)
    # And one after it finds the mod
    _write(tmp_path, packages={_GONE: _entry(mod_id=111)}, mtime=1_000_020)
    wbnexus.game_results().look_again()
    assert not wbnexus.skips_checks(gone)

def test_report_groups():
    marks = {'U.7z': (UPDATE, [(3, 'U2.7z', '2')]),
             'P.7z': (UPDATE, [(6, 'P2.7z', '2'), (7, 'P3.7z', '2')]),
             'M.7z': (MAYBE, [(4, 'M2.7z', '2'), (5, 'M3.7z', '3')])}
    result = {'checked': ['U.7z', 'P.7z', 'M.7z', 'C.7z'],
              'unidentified': ['I.7z'],
              'no_md5_match': ['X.7z'], 'mod_not_found': ['G.7z'],
              'not_checked': [['N.7z', 'Nexus API Error 500']]}
    groups = wbnexus.report_groups(result, lambda n: marks.get(n, ('', [])))
    assert [items for _title, items in groups] == [
        ['U.7z\n      -> U2.7z'], ['P.7z\n      -> P2.7z\n      -> P3.7z'],
        ['M.7z\n      ?  M2.7z\n      ?  M3.7z'],
        ['C.7z'], ['I.7z'], ['X.7z'], ['G.7z'],
        ['N.7z: Nexus API Error 500']]

def test_saved_name():
    assert wbnexus.saved_name('Mod: Part 2 <beta>?.7z') == \
           'Mod_ Part 2 _beta__.7z'
    assert wbnexus.saved_name('Plain-1-0.7z') == 'Plain-1-0.7z'

def test_download_item(tmp_path, monkeypatch):
    _use_folder(monkeypatch, tmp_path)
    _write(tmp_path, packages={
        'A.7z': _entry(mod_id=5, update=_new(22, 'A2.7z')),
        'B.7z': _entry(mod_id=5, maybe=[_new(23, 'B2.7z')]),
        'C.7z': _entry(mod_id=0, update=_new(24, 'C2.7z'))})
    item = wbnexus.download_item
    assert item(_Inst('A.7z', 100), _no_name) == {'mod_id': 5,
                                                  'file_id': 22}
    assert item(_Inst('A.7z', 100, ignored=[22]), _no_name) is None
    assert item(_Inst('A.7z', 100), lambda n: n == 'A2.7z') is None # has it
    assert item(_Inst('A.7z', 100), lambda n: n == 'A2.7z', again=True) == \
           {'mod_id': 5, 'file_id': 22}
    assert item(_Inst('A.7z', 100, ignored=[22]), _no_name,
                again=True) is None
    assert item(_Inst('B.7z', 100), _no_name, again=True) is None
    assert item(_Inst('B.7z', 100), _no_name) is None
    assert item(_Inst('C.7z', 100), _no_name) is None

def test_download_items_with_choices(tmp_path, monkeypatch):
    _use_folder(monkeypatch, tmp_path)
    two = [_new(22, 'A2.7z', '2'), _new(23, 'A3.7z', '2')]
    _write(tmp_path, packages={
        'A.7z': _entry(mod_id=5, choices=two),
        'Again.7z': _entry(mod_id=5, choices=two),
        'B.7z': _entry(mod_id=6, update=_new(24, 'B2.7z')),
        'B again.7z': _entry(mod_id=6, update=_new(24, 'B2.7z'))})
    insts = [_Inst(n, 100) for n in ('A.7z', 'Again.7z', 'B.7z',
                                     'B again.7z')]
    assert wbnexus.download_items(insts, _no_name) == [
        {'mod_id': 5, 'package': 'A.7z', 'choices': [
            {'file_id': 22, 'file_name': 'A2.7z', 'version': '2'},
            {'file_id': 23, 'file_name': 'A3.7z', 'version': '2'}]},
        {'mod_id': 6, 'file_id': 24}]
    # one of a choice is here: the arrow is gone, Download Update still
    # asks for all of them
    have = {'A2.7z', 'B2.7z'}.__contains__
    assert wbnexus.download_items(insts, have) == []
    assert wbnexus.download_items(insts, have, again=True) == [
        {'mod_id': 5, 'package': 'A.7z', 'choices': [
            {'file_id': 22, 'file_name': 'A2.7z', 'version': '2'},
            {'file_id': 23, 'file_name': 'A3.7z', 'version': '2'}]},
        {'mod_id': 6, 'file_id': 24}]

def test_mark_knows_saved_names(tmp_path, monkeypatch):
    _use_folder(monkeypatch, tmp_path)
    _write(tmp_path, packages={_NAME: _entry(update=_new(3, 'New: 2.7z'))})
    have = {'New_ 2.7z'}
    assert wbnexus.package_files(_Inst(_NAME, 100), have.__contains__) == \
           ('', [])

# Placing an update -----------------------------------------------------------
class _Pkg:
    is_marker = False
    def __init__(self, name, order, is_archive=True):
        self.fn_key, self.order, self.fsize = name, order, 100
        self.is_archive = is_archive
        self.extras_dict = {}

class _IData(dict):
    """What place_updates uses of InstallersData."""
    def __init__(self, *names):
        super().__init__((n, _Pkg(n, i)) for i, n in enumerate(names))

    def sorted_keys(self, keys=None):
        return sorted(keys or self, key=lambda k: self[k].order)

    def moveArchives(self, move_list, new_p):
        rest = [self[k] for k in self.sorted_keys(set(self) - {*move_list})]
        moved = [self[k] for k in move_list]
        for i, inst in enumerate([*rest[:new_p], *moved, *rest[new_p:]]):
            inst.order = i

def test_place_updates(tmp_path, monkeypatch):
    _use_folder(monkeypatch, tmp_path)
    _write(tmp_path, packages={
        'A.7z': _entry(mod_id=5, update=_new(22, 'A: 2.7z')),
        'C.7z': _entry(mod_id=6, update=_new(33, 'C2.7z'))})
    idata = _IData('A.7z', 'B.7z', 'C.7z', 'D.7z', 'A_ 2.7z', 'C2.7z')
    moved = wbnexus.place_updates(idata, {'A_ 2.7z', 'C2.7z', 'D.7z'})
    assert idata.sorted_keys() == ['A.7z', 'A_ 2.7z', 'B.7z', 'C.7z',
                                   'C2.7z', 'D.7z']
    assert moved == {'A_ 2.7z', 'B.7z', 'C.7z', 'C2.7z', 'D.7z'}
    from ...bosh.mod_info import NEXUS_KEY
    assert idata['A_ 2.7z'].extras_dict == {
        NEXUS_KEY: {'mod_id': 5, 'file_id': 22}}
    assert idata['D.7z'].extras_dict == {}

def test_place_updates_of_a_choice(tmp_path, monkeypatch):
    """Each file picked from a choice goes below the package."""
    _use_folder(monkeypatch, tmp_path)
    _write(tmp_path, packages={'A.7z': _entry(mod_id=5, choices=[
        _new(22, 'A2.7z'), _new(23, 'A3.7z')])})
    idata = _IData('A.7z', 'B.7z', 'A3.7z')
    wbnexus.place_updates(idata, {'A3.7z'})
    assert idata.sorted_keys() == ['A.7z', 'A3.7z', 'B.7z']
    from ...bosh.mod_info import NEXUS_KEY
    assert idata['A3.7z'].extras_dict == {
        NEXUS_KEY: {'mod_id': 5, 'file_id': 23}}

def test_place_updates_below_the_lowest(tmp_path, monkeypatch):
    _use_folder(monkeypatch, tmp_path)
    _write(tmp_path, packages={
        'A.7z': _entry(update=_new(22, 'New.7z')),
        'B.7z': _entry(update=_new(22, 'New.7z'))})
    idata = _IData('A.7z', 'B.7z', 'C.7z', 'New.7z')
    wbnexus.place_updates(idata, {'New.7z'})
    assert idata.sorted_keys() == ['A.7z', 'B.7z', 'New.7z', 'C.7z']

def test_place_updates_leaves_others_alone(tmp_path, monkeypatch):
    _use_folder(monkeypatch, tmp_path)
    _write(tmp_path, packages={
        'A.7z': _entry(update=_new(22, 'A2.7z')),
        'A2.7z': _entry(update=_new(23, 'B.7z'))})
    idata = _IData('A.7z', 'B.7z', 'A2.7z')
    # A2.7z is new too, so the update it names is not placed by it; and A2
    # itself is a project here, not an archive
    idata['A2.7z'].is_archive = False
    assert wbnexus.place_updates(idata, {'A2.7z', 'B.7z'}) == set()
    assert idata.sorted_keys() == ['A.7z', 'B.7z', 'A2.7z']
    assert wbnexus.place_updates(idata, set()) == set()

# Running the downloader ------------------------------------------------------
_FAKE = """import json, sys, time
assert sys.argv[1:] == ['--check-list'], sys.argv
req = json.loads(sys.stdin.buffer.read())
names = [p['name'] for p in req['packages']]
def send(**msg):
    print(json.dumps(msg), flush=True)
if 'fail' in names:
    send(type='error', message='No Nexus API key is set.')
    sys.exit(2)
if 'sleep' in names:
    time.sleep(30)
send(type='progress', done=1, total=1, name=names[0])
if 'slow' in names:
    time.sleep(1)
print('not json')
json.dump({'format': 1, 'game_domain': req['game'], 'packages': {
    p['name']: {'size': 1, 'mod_id': p.get('mod_id') or 9}
    for p in req['packages']}},
    open(req['folder'] + '/wbnexus.json', 'w', encoding='utf-8'))
send(type='result', checked=names, unidentified=[], no_md5_match=[],
     mod_not_found=[], no_mod_id=[], not_checked=[['X.7z', 'why']])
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

_FAKE_WINDOW = """import json, sys
assert sys.argv[1:] == ['--download-list'], sys.argv
req = json.loads(sys.stdin.buffer.read())
with open(req['folder'] + '/request.json', 'w', encoding='utf-8') as out:
    json.dump(req, out)
"""

@pytest.mark.skipif(os.name != 'nt', reason='the stand-in is a .bat')
def test_start_downloads(tmp_path):
    script = tmp_path / 'window.py'
    script.write_text(_FAKE_WINDOW, encoding='utf-8')
    bat = tmp_path / 'window.bat'
    bat.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding='utf-8')
    files = [{'mod_id': 1, 'file_id': 2}, {'mod_id': 3, 'package': 'P.7z',
             'choices': [{'file_id': 4, 'file_name': 'Ü.7z', 'version': '2'},
                         {'file_id': 5, 'file_name': 'V.7z', 'version': ''}]}]
    proc = wbnexus.start_downloads(str(bat), tmp_path, _GAME, files)
    assert proc.wait(30) == 0
    assert json.loads((tmp_path / 'request.json').read_text(
        encoding='utf-8')) == {'folder': str(tmp_path), 'game': _GAME,
                               'files': files}

@pytest.mark.skipif(os.name != 'nt', reason='the stand-in is a .bat')
def test_run_check(fake_downloader):
    exe, folder = fake_downloader
    results = wbnexus.results_for(folder, _GAME)
    assert results.entry('A.7z', 1) is None # looked just now: no file
    code, result, other = wbnexus.run_check(exe, folder, _GAME,
        [('A.7z', 5), ('B.7z', 0)], wait=lambda step: None)
    assert code == 1
    assert result['checked'] == ['A.7z', 'B.7z']
    assert result['not_checked'] == [['X.7z', 'why']]
    assert other == 'not json'
    # Seen at once, though it was looked at less than a second ago
    assert results.entry('A.7z', 1)['mod_id'] == 5

@pytest.mark.skipif(os.name != 'nt', reason='the stand-in is a .bat')
def test_run_check_a_long_list(fake_downloader):
    exe, folder = fake_downloader
    # About 150 KB: more than a pipe holds at once
    names = [f'Package {i:04d} with a fairly long name.7z'
             for i in range(3000)]
    _code, result, _other = wbnexus.run_check(exe, folder, _GAME,
        [(n, i) for i, n in enumerate(names, 1)])
    assert result['checked'] == names

@pytest.mark.skipif(os.name != 'nt', reason='the stand-in is a .bat')
def test_run_check_cannot_start(fake_downloader):
    exe, folder = fake_downloader
    code, result, other = wbnexus.run_check(exe, folder, _GAME, [('fail', 0)])
    assert (code, result, other) == (2, None, 'No Nexus API key is set.')

@pytest.mark.skipif(os.name != 'nt', reason='the stand-in is a .bat')
def test_run_check_stopped(fake_downloader):
    exe, folder = fake_downloader
    class Stop(Exception): pass
    def _stop(_step): raise Stop
    start = time.monotonic()
    with pytest.raises(Stop):
        wbnexus.run_check(exe, folder, _GAME, [('sleep', 0)], wait=_stop)
    assert time.monotonic() - start < 10

def test_run_check_no_exe(tmp_path):
    with pytest.raises(OSError):
        wbnexus.run_check(str(tmp_path / 'missing.exe'), tmp_path, _GAME, [])

@pytest.mark.skipif(os.name != 'nt', reason='the stand-in is a .bat')
def test_run_check_tells_the_step(fake_downloader):
    exe, folder = fake_downloader
    steps = set()
    wbnexus.run_check(exe, folder, _GAME, [('slow', 0)], wait=steps.add)
    assert '1/1 slow' in steps

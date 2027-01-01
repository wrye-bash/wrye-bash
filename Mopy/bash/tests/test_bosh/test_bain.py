# -*- coding: utf-8 -*-
#
# GPL License and Copyright Notice ============================================
#  This file is part of Wrye Bash.
#
#  Wrye Bash is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  Wrye Bash is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Wrye Bash; if not, write to the Free Software Foundation,
#  Inc., 59 Temple Place - Suite 330, Boston, MA  02111-1307, USA.
#
#  Wrye Bash copyright (C) 2005-2009 Wrye, 2010-2026 Wrye Bash Team
#  https://github.com/wrye-bash
#
# =============================================================================
import os
from collections import defaultdict

from ... import bass, bolt, bush
from ...bolt import DataDict, FNDict, LowerDict
from ...bosh import bain
from ...bosh.bain import Installer, InstallerProject, InstallersData, \
    _remove_empty_dirs
from ...paths import FName, GPath
from ...wbtemp import TempDir

def test__remove_empty_dirs():
    with TempDir() as tempdir:
        os.mkdir(tex := os.path.join(tempdir, 'textures'))
        os.mkdir(cl := os.path.join(tex, 'clothes'))
        os.mkdir(os.path.join(cl, 'farmclothes02'))
        _remove_empty_dirs(tex)
        assert not os.path.exists(cl)

class _Package(InstallerProject):
    """A project whose files we need not create - we set its file list."""
    def __init__(self, name, order, package_files, **extras):
        self._set_defaults() # skip the init, that needs the directories
        self.fileSizeCrcs = [(os.path.join(*f.split('/')), 1, 0) for f in
                             package_files]
        self.extras_dict.update(extras)
        self.fn_key = FName(name)
        self.order = order
        self.is_active = True
        self._reset_cache() # detect the structure and the destinations

    def _stat_tuple(self, cached_stat=None): return ()
    def _fs_refresh(self, progress, stat_tuple, **kwargs): pass

def _init_bain(monkeypatch, ask_yes=None):
    """All BAIN settings off - but executables are not skipped - and the
    directories of the Data folder known."""
    monkeypatch.setattr(bass, 'settings', defaultdict(bool, {
        'bash.installers.allowOBSEPlugins': True,
        'bash.installers.goodDlls': {}, 'bash.installers.badDlls': {}}))
    monkeypatch.setattr(Installer, 'dataDirsPlus',
                        Installer.dataDirsPlus | bush.game.Bain.data_dirs)
    monkeypatch.setattr(bain, 'data_tracking_stores', lambda: [])
    monkeypatch.setitem(bass.dirs, 'app', GPath(os.path.abspath('Game')))
    monkeypatch.setitem(bass.dirs, 'mods', bass.dirs['app'].join(
        *bush.game.mods_dir_path))
    monkeypatch.setattr(InstallersData, 'overridden_skips', set())
    monkeypatch.setattr(Installer, '_executables_process', {})
    Installer.init_attributes_process()
    Installer.init_global_skips(ask_yes)

def _dests(package):
    return {os.path.join(*d.split(os.sep)).lower().replace(os.sep, '/')
            for d in package.ci_dest_sizeCrc}

def test_destinations_stay_in_data(monkeypatch):
    """No destination leaves the Data folder - be it the path of a file in
    the package or the one its FOMOD installer gives it."""
    _init_bain(monkeypatch)
    leaving = [os.path.join('..', 'a.dds'), f'{os.sep}b.dds',
               os.path.join('Textures', '..', '..', 'c.dds')]
    package = _Package('Package', 0, ['Textures/a.dds'], fomod_active=True,
        fomod_dict_v2=LowerDict({os.path.join('Textures', 'a.dds'): {
            *leaving, os.path.join('Textures', 'd.dds')}}))
    package.hasExtraData = True # accepts any folder, '..' too
    package.refreshDataSizeCrc()
    assert _dests(package) == {'textures/d.dds'}
    assert package.skipDirFiles == {os.path.join('Textures', 'a.dds')}

def test_executables_install_once_allowed(monkeypatch):
    """An executable is installed wherever the package puts it, once the
    user allows it - we ask on installing, once for each executable."""
    asked = [] # we allow the first one and refuse the second
    _init_bain(monkeypatch, lambda _parent, msg, _title: not (
        asked.append(msg) or asked[1:]))
    package = _Package('Package', 0, ['Tool.exe', 'Textures/a.dll',
                                      'Unknown/b.dll']) # skipped, not asked
    assert _dests(package) == {'tool.exe', 'textures/a.dll'} and not asked
    for _install in range(2):
        package.refreshDataSizeCrc(True)
        assert _dests(package) == {'tool.exe'} and len(asked) == 2
    package.refreshDataSizeCrc()
    assert _dests(package) == {'tool.exe'}

def _structure(package_files, **extras):
    """Return the wrapper folder, the BAIN type and the sub-packages detected
    for a package with those files."""
    package = _Package('Package', 0, package_files, **extras)
    return (package.extras_dict.get('root_path', '').rstrip(os.sep),
            package.bain_type, [*package.sub_active])

def test_game_dir_layout_structure(monkeypatch):
    """A package laid out as the game folder is installed as it is laid out,
    less its wrapper folder - one laid out for the Data folder is detected
    the same, whether we are told it is laid out as the game folder or not.
    Adapted from the tests of BeermotorWB's branch for #632."""
    _init_bain(monkeypatch)
    simple = ['Plugin.esp', 'Docs/Readme.txt']
    subs = ['00 Core/Plugin.esp', '01 Extra/Docs/Readme.txt']
    wrapped = ['Some Mod 1.0/Plugin.esp', 'Some Mod 1.0/Docs/Readme.txt']
    for game_dir in (False, True):
        assert _structure(simple, game_dir_layout=game_dir) == ('', 1, [])
        assert _structure(subs, game_dir_layout=game_dir) == (
            '', 2, ['00 Core', '01 Extra'])
        assert _structure(wrapped, game_dir_layout=game_dir) == (
            'Some Mod 1.0', 1, [])
    # A top level binary - not recognized, unless laid out as the game folder
    flat = ['d3d11.dll', 'enbseries/effect.fx']
    assert _structure(flat) == ('', 0, [])
    assert _structure(flat, game_dir_layout=True) == ('', 1, [])
    wrapped = ['Some Preset/d3d11.dll', 'Some Preset/enbseries/effect.fx']
    assert _structure(wrapped) == ('Some Preset', 0, [])
    assert _structure(wrapped, game_dir_layout=True) == ('Some Preset', 1, [])
    # Its Data folder is neither a wrapper folder nor a sub-package
    in_data = ['Data/Textures/a.dds']
    assert _structure(in_data) == ('Data', 1, [])
    assert _structure(in_data, game_dir_layout=True) == ('', 1, [])
    mixed = ['Data/Textures/a.dds', 'Other/effect.fx']
    assert _structure(mixed, game_dir_layout=True) == ('', 1, [])
    # nor are the folders tools want in the game folder
    assert _structure(['enbseries/effect.fx']) == ('enbseries', 0, [])
    assert _structure(['enbseries/effect.fx'], game_dir_layout=True) == (
        '', 1, [])
    # Sub-packages are detected by those folders and by binaries, too
    options = ['Version A/d3d11.dll', 'Version B/Injector.exe',
               'Preset/enbseries/effect.fx']
    assert _structure(options) == ('', 0, [])
    assert _structure(options, game_dir_layout=True) == (
        '', 2, ['Preset', 'Version A', 'Version B'])

def test_game_dir_layout_destinations(monkeypatch):
    """What is in the Data folder of a package laid out as the game folder
    goes through the rules of any other package - the rest leaves the Data
    folder the way it is laid out, except plugins and what is for us."""
    _init_bain(monkeypatch)
    vanilla_master = min(f for f in bush.game.bethDataFiles if
                         f.endswith('.esm'))
    package_files = ['binary.dll', 'Plugin.esp', 'enbseries/effect.fx',
        'wizard.txt', 'fomod/info.xml', 'Data/Plugin.esp', 'Data/--x/c.dds',
        'Data/Textures/a.dds', f'Data/{vanilla_master}', 'Data/Unknown/b.nif']
    package = _Package('Package', 0, package_files, game_dir_layout=True)
    assert _dests(package) == {'plugin.esp', 'textures/a.dds',
                               '../binary.dll', '../enbseries/effect.fx'}
    assert package.hasWizard
    assert InstallersData.overridden_skips == {
        os.path.join('..', 'binary.dll'),
        os.path.join('..', 'enbseries', 'effect.fx')}
    # we map them to their paths in the package to install them
    dest_src = package.refreshDataSizeCrc()
    assert dest_src['Plugin.esp'] == os.path.join('Data', 'Plugin.esp')
    assert dest_src[os.path.join('..', 'binary.dll')] == 'binary.dll'
    # the Data folder of a sub-package
    package = _Package('Package', 0, ['00 Core/binary.dll',
        '00 Core/Data/Plugin.esp', '01 Extra/enbseries/effect.fx',
        '01 Extra/Data/Textures/a.dds', 'Preset/a.fx'], game_dir_layout=True)
    package.sub_active['00 Core'] = True
    package.refreshDataSizeCrc()
    assert _dests(package) == {'plugin.esp', '../binary.dll'}
    assert package.skipDirFiles == {os.path.join('Preset', 'a.fx')}
    # without a Data folder what we know belongs there goes there still
    package = _Package('Package', 0, ['binary.dll', 'enbseries/effect.fx',
        'preset.ini', 'Plugin.esp', 'Textures/a.dds'], game_dir_layout=True)
    assert _dests(package) == {'plugin.esp', 'textures/a.dds', '../binary.dll',
                               '../enbseries/effect.fx', '../preset.ini'}
    # laid out for the Data folder nothing leaves it
    assert _dests(_Package('Package', 0, package_files)) == {
        'plugin.esp', 'binary.dll'}
    # the destinations of a FOMOD are relative to the game folder, too
    def _fomod_dests(fomod_dests, **extras):
        fm_dict = LowerDict((src, {os.path.join(*d.split('/')) for d in dsts})
                            for src, dsts in fomod_dests.items())
        return _dests(_Package('Package', 0, [*fm_dict, 'Data/Unselected.esp',
            'unselected.dll'], fomod_active=True, fomod_dict_v2=fm_dict,
            **extras))
    fomod_dests = {'a.dll': ['d3d11.dll', '../out.dll'], 'b.fx': [
        'enbseries/b.fx'], 'c.dds': ['Data/Textures/c.dds'],
        'd.esp': ['Data/d.esp'], 'e.esp': ['e.esp']}
    assert _fomod_dests(fomod_dests, game_dir_layout=True) == {
        '../d3d11.dll', '../enbseries/b.fx', 'textures/c.dds', 'd.esp'}
    # ...and if none is in a Data folder what belongs there goes there still
    assert _fomod_dests({'a.dll': ['d3d11.dll'], 'c.dds': ['Textures/c.dds'],
        'e.esp': ['e.esp']}, game_dir_layout=True) == {
        '../d3d11.dll', 'textures/c.dds', 'e.esp'}
    assert _fomod_dests({'c.dds': ['Textures/c.dds']}) == {'textures/c.dds'}
    # with the Data folder deeper in the game folder a file has one key still
    monkeypatch.setattr(bush.game, 'mods_dir_path', ['Sub', 'Dir', 'Data'])
    _init_bain(monkeypatch)
    package = _Package('Package', 0, ['top.dll', 'Sub/binary.dll',
        'Sub/Dir/Data/Plugin.esp'], game_dir_layout=True)
    assert _dests(package) == {'plugin.esp', '../../../top.dll',
                               '../../binary.dll'}

def test_uninstall_all(monkeypatch):
    """Uninstall All (bain_uninstall(None)) uninstalls every package - it
    used to compare the packages with their names and raise (#761)."""
    _init_bain(monkeypatch)
    packages = [_Package(f'Package {i}', i, ['Textures/a.dds'])
                for i in range(2)]
    idata = InstallersData.__new__(InstallersData) # skip the init
    DataDict.__init__(idata, {p.fn_key: p for p in packages})
    idata.data_sizeCrcDate = LowerDict()
    idata.refreshTracked = idata.refresh_ns = lambda *args: None
    idata.bain_uninstall(None, progress=bolt.Progress(), rui_data={})
    assert not any(p.is_active for p in packages)

def test_sub_active(monkeypatch):
    """The check marks stay with their sub-packages when others come and go -
    and are stored as the two lists that older versions read."""
    _init_bain(monkeypatch)
    monkeypatch.setitem(bass.dirs, 'installers', GPath('Bash Installers'))
    package = _Package('Package', 0, ['01 Extra/a.esp', '02 Patch/b.esp'])
    assert package.sub_active == FNDict.fromkeys(['01 Extra', '02 Patch'],
                                                 False)
    package.sub_active['02 patch'] = True
    package.fileSizeCrcs.append((os.path.join('00 Core', 'Textures', 'c'),1,0))
    package._reset_cache()
    assert package.sub_active == FNDict({'00 Core': False, '01 Extra': False,
                                         '02 Patch': True})
    package.fileSizeCrcs[-1] = os.path.join('02 Patch v2', 'b.esp'), 1, 0
    package._reset_cache() # a renamed one keeps it too
    assert package.sub_active['02 Patch v2']
    _cls, _args, stored = package.__reduce__()
    dex = stored.index(sub_names := ['', '00 Core', '01 Extra', '02 Patch v2'])
    assert stored[dex + 1] == [True, False, False, True]
    assert {type(sub_name) for sub_name in sub_names} == {str}
    loaded = _Package('Package', 0, [])
    loaded.__setstate__(stored)
    assert loaded.sub_active == package.sub_active and loaded.is_active

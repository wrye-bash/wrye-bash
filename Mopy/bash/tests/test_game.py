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
"""Tests for the game packages."""
from types import SimpleNamespace

import pytest

from . import set_game
from .. import bosh, bush
from ..bolt import RefrData
from ..exception import BoltError
from ..game.fallout4vr import SteamFallout4VRGameInfo
from ..game.skyrim import SteamSkyrimGameInfo
from ..game.starfield import SteamStarfieldGameInfo
from ..paths import FName, GPath

@pytest.mark.parametrize('loadorder, plugins, expected', [
    ('A.esp B.esp', 'B.esp A.esp', 'B.esp A.esp'),
    # M.esp was ESM flagged outside of Bash
    ('A.esp M.esp B.esp', 'A.esp M.esp', 'M.esp A.esp B.esp'),
    ('A.esp B.esp', 'B.esp A.esp Skyrim.esm', 'B.esp A.esp'),
    # new plugins - not in the order of their names, but by date
    ('B.esp', 'B.esp', 'B.esp F.esp C.esp A.esp E.esp D.esp'),
])
def test_textfile_desync(monkeypatch, tmp_path, loadorder, plugins, expected):
    """Keep the order of plugins.txt, unless it's impossible. Add the new
    plugins last, by date."""
    lo_handler, _mod_infos, lo_txt, _act_txt = _textfile_game(monkeypatch,
        tmp_path, f'Skyrim.esm {loadorder}', plugins, expected)
    lo, _act = lo_handler.get_load_order(None, None, RefrData(), False)
    assert lo == lo_txt.read_text().split()
    assert lo == ['Skyrim.esm', *expected.split()]

def _textfile_game(monkeypatch, tmp_path, loadorder, plugins, by_date):
    handler_type = SteamSkyrimGameInfo.lo_handler
    monkeypatch.setattr(handler_type, 'force_load_first', ()) # init edits it
    lo_txt, act_txt = tmp_path / 'loadorder.txt', tmp_path / 'plugins.txt'
    lo_txt.write_text('\n'.join(loadorder.split()))
    act_txt.write_text('\n'.join(plugins.split()))
    mod_infos = {FName(p): SimpleNamespace(
        _is_master=p in ('Skyrim.esm', 'M.esp'), ftime=i) for i, p in
        enumerate(['Skyrim.esm', *by_date.split()])}
    return handler_type(GPath(act_txt), SteamSkyrimGameInfo, mod_infos,
        loadorder_txt_path=GPath(lo_txt)), mod_infos, lo_txt, act_txt

@pytest.mark.parametrize('loot_order', ['A.esp B.esp D.esp',
                                        'D.esp B.esp A.esp'])
def test_textfile_deleted(monkeypatch, tmp_path, loot_order):
    """Drop a plugin that another program deleted, LOOT may have sorted the
    rest or not."""
    lo_handler, mod_infos, lo_txt, act_txt = _textfile_game(monkeypatch,
        tmp_path, 'Skyrim.esm A.esp B.esp C.esp D.esp', 'A.esp C.esp D.esp',
        'A.esp B.esp C.esp D.esp')
    _lo, act = lo_handler.get_load_order(None, None, RefrData(), False)
    del mod_infos[deleted := FName('C.esp')]
    if (new_lo := loot_order.split())[0] != 'A.esp':
        lo_txt.write_text('\n'.join(['Skyrim.esm', *new_lo]))
        act_txt.write_text('\n'.join(x for x in new_lo if x != 'B.esp'))
    lo, act = lo_handler.get_load_order(None, tuple(act),
        RefrData(to_del={deleted}), False)
    assert lo == lo_txt.read_text().split() == ['Skyrim.esm', *new_lo]
    assert act == ['Skyrim.esm', *act_txt.read_text().split()]
    assert sorted(act) == ['A.esp', 'D.esp', 'Skyrim.esm']
    del mod_infos[deleted := FName('Skyrim.esm')] # still in loadorder.txt
    with pytest.raises(BoltError):
        lo_handler.get_load_order(None, tuple(act), RefrData(to_del={deleted}),
                                  False)

def test_pinned_plugin_deleted(monkeypatch, tmp_path):
    """The plugins that always load first may be deleted while we run."""
    handler_type = SteamSkyrimGameInfo.lo_handler
    monkeypatch.setattr(handler_type, 'force_load_first', (
        update_esm := FName('Update.esm'),))
    all_mods = ['Skyrim.esm', 'Update.esm', 'Z.esm', 'A.esp']
    mod_infos = {FName(p): SimpleNamespace(_is_master='esm' in p, ftime=i) for
        i, p in enumerate(all_mods)}
    lo_handler = handler_type(GPath(tmp_path / 'plugins.txt'),
        SteamSkyrimGameInfo, mod_infos,
        loadorder_txt_path=GPath(tmp_path / 'loadorder.txt'))
    def _fixed_lo(plugins):
        lo, act, _fix_lo = lo_handler.set_load_order([*plugins], [*plugins])
        assert lo == act
        return lo
    assert _fixed_lo(mod_infos) == all_mods
    update_info = mod_infos.pop(update_esm)
    assert _fixed_lo(mod_infos) == [*mod_infos]
    # put it first again if it comes back
    without_update = [*mod_infos]
    mod_infos[update_esm] = update_info
    assert _fixed_lo(without_update) == all_mods

def test_asterisk_no_plugins_txt(monkeypatch, tmp_path):
    """If plugins.txt is gone write the load order that we cached."""
    handler_type = SteamFallout4VRGameInfo.lo_handler
    monkeypatch.setattr(handler_type, 'force_load_first', ())
    cached_lo = [*map(FName, ('Fallout4.esm', 'B.esp', 'A.esp', 'C.esp'))]
    mod_infos = {p: SimpleNamespace(_is_master=p == 'Fallout4.esm', ftime=i,
        _is_esl=False) for i, p in enumerate(sorted(cached_lo))}
    cached_act = [p for p in cached_lo if p != 'A.esp']
    (act_txt := tmp_path / 'plugins.txt').touch()
    lo_handler = handler_type(GPath(act_txt), SteamFallout4VRGameInfo,
                              mod_infos)
    act_txt.unlink()
    lo, act = lo_handler.get_load_order(tuple(cached_lo), tuple(cached_act),
                                        RefrData(), False)
    assert (lo, act) == (cached_lo, cached_act)
    assert act_txt.read_text().split()[-3:] == ['*B.esp', 'A.esp', '*C.esp']

def test_sf_sort_masters_key(monkeypatch):
    """We also sort the masters lists, those contain MasterInfos."""
    monkeypatch.setattr(bush, 'game', bush.game) # put the game back after us
    set_game('Starfield (Steam)')
    monkeypatch.setattr(bosh, 'modInfos', {})
    missing = bosh.MasterInfo(parent_minf=None, master_size=0, was_scale=(),
                              master_name=FName('Missing.esm'))
    assert bush.game.master_flags.sort_masters_key(missing, SimpleNamespace(
        _shipwrecks=())) == (False, False, False)

def test_sf_gone_plugin(monkeypatch):
    """plugins.txt may list plugins that are gone - we can't sort those."""
    monkeypatch.setattr(bush, 'game', bush.game) # put the game back after us
    set_game('Starfield (Steam)')
    monkeypatch.setattr(bosh, 'modInfos', {})
    lo_handler = object.__new__(bush.game.lo_handler)
    lo_handler._game_handle = bush.game
    lo_handler._mod_infos = {p: bosh.MasterInfo(
        parent_minf=None, master_size=0, was_scale=(), master_name=p) for p in
        map(FName, ('A.esp', 'B.esp'))}
    lo_handler._shipwrecks = set()
    lo_handler._blue_masters = lo_handler._blue_ships = {}
    lo = [*map(FName, ('B.esp', 'Gone.esp', 'A.esp'))]
    lo_handler._readd_mods(lo, [], ())
    assert lo == ['B.esp', 'A.esp', 'Gone.esp']

def test_sf_strings_bsas():
    """BlueprintShips-X.esm may keep its strings in the BA2s of X."""
    av_bsas = {FName(b): b for b in ('SFBGS050 - Main.ba2',
        'SFBGS050 - Textures.ba2', 'sfta03 - main.ba2',
        'BlueprintShips-Starfield - Localization.ba2',
        'Starfield - Localization.ba2', 'Other - Main.ba2')}
    def _str_bsas(plugin):
        return SteamStarfieldGameInfo.Bsa.attached_bsas(av_bsas,
            FName(plugin), for_strings=True)
    sfbgs050_bsas = ['SFBGS050 - Main.ba2', 'SFBGS050 - Textures.ba2']
    assert _str_bsas('BlueprintShips-SFBGS050.esm') == sfbgs050_bsas
    assert _str_bsas('blueprintships-sfta03.esm') == ['sfta03 - main.ba2']
    # Their own BA2s come first
    assert _str_bsas('BlueprintShips-Starfield.esm') == [
        'BlueprintShips-Starfield - Localization.ba2',
        'Starfield - Localization.ba2']
    # Any other plugin only gets its own
    assert _str_bsas('SFBGS050.esm') == sfbgs050_bsas
    assert _str_bsas('Other.esp') == ['Other - Main.ba2']
    assert _str_bsas('Unrelated.esm') == []
    # The BA2s the game attaches to them are their own only
    assert SteamStarfieldGameInfo.Bsa.attached_bsas(av_bsas,
        FName('BlueprintShips-SFBGS050.esm')) == []

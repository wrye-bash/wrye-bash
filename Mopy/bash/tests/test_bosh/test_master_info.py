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
"""Tests for MasterInfo, the entries of the masters lists."""
import pytest

from ... import bosh
from ...bolt import FName, FNDict
from ...bosh import MasterInfo

class _FakeModInfo:
    """All a MasterInfo needs from the mod info it wraps."""
    def __init__(self, is_ghost=False):
        self.is_ghost = is_ghost

@pytest.fixture
def mod_infos(monkeypatch):
    """Installs a fake modInfos with two plugins, one of them a ghost."""
    fake_infos = FNDict({'Present.esp': _FakeModInfo(),
                         'Ghost.esp': _FakeModInfo(is_ghost=True)})
    monkeypatch.setattr(bosh, 'modInfos', fake_infos)
    return fake_infos

def _new_master_info(master_name):
    return MasterInfo(parent_minf=None, master_name=FName(master_name),
                      master_size=0, was_scale=set())

class TestMasterInfo:
    def test_init_present(self, mod_infos):
        mas_info = _new_master_info('present.ESP') # case insensitive
        assert mas_info.mod_info is mod_infos['Present.esp']
        assert mas_info.old_name == mas_info.curr_name == 'Present.esp'
        assert not mas_info.is_ghost

    def test_init_missing(self, mod_infos):
        mas_info = _new_master_info('Missing.esp')
        assert mas_info.mod_info is None
        assert mas_info.old_name == mas_info.curr_name == 'Missing.esp'
        assert not mas_info.is_ghost

    def test_rename_missing_to_present(self, mod_infos):
        """A missing master that gets renamed to an installed plugin must be
        backed by that plugin, else it keeps displaying as missing."""
        mas_info = _new_master_info('Missing.esp')
        ghost_info = mod_infos['Ghost.esp']
        assert mas_info.rename_if_present('Ghost.esp') is ghost_info
        assert mas_info.mod_info is ghost_info
        assert mas_info.curr_name == 'Ghost.esp'
        assert mas_info.old_name == 'Missing.esp' # the name in the file
        assert mas_info.is_ghost

    def test_rename_present_to_present(self, mod_infos):
        mas_info = _new_master_info('Ghost.esp')
        assert mas_info.rename_if_present('Present.esp')
        assert mas_info.mod_info is mod_infos['Present.esp']
        assert mas_info.curr_name == 'Present.esp'
        assert not mas_info.is_ghost

    def test_rename_to_missing(self, mod_infos):
        """Renaming to a plugin that is not installed is refused."""
        for master_name in ('Present.esp', 'Missing.esp'):
            mas_info = _new_master_info(master_name)
            backing_info = mas_info.mod_info
            for not_installed in ('Other.esp', '', None):
                assert mas_info.rename_if_present(not_installed) is None
                assert mas_info.mod_info is backing_info
                assert mas_info.curr_name == master_name

    def test_disable_master(self, mod_infos, monkeypatch):
        monkeypatch.setattr(bosh.ModInfo, 'unique_name',
                            staticmethod(lambda name_str: FName(name_str)))
        mas_info = _new_master_info('Present.esm')
        mas_info.rename_if_present('Present.esp')
        mas_info.disable_master()
        assert mas_info.mod_info is None
        assert mas_info.curr_name == 'XXPresent.esp'
        assert mas_info.old_name == 'Present.esm'

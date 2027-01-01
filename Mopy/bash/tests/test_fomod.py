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

from ..fomod import FomodInstaller
from ..wbtemp import TempDir

_module_config = """<config><moduleName>Test</moduleName>
<requiredInstallFiles>
<file source="a.dll" destination="d3d11.dll"/>
<file source="b.dds" destination="Data/Textures/b.dds"/>
<folder source="Data"/>
</requiredInstallFiles></config>"""

def test_game_dir_layout():
    """The Data folder is dropped from the destinations of a FOMOD, unless
    the package is laid out as the game folder."""
    def _p(path): return os.path.join(*path.split('/'))
    with TempDir() as tempdir:
        mc_path = os.path.join(tempdir, 'ModuleConfig.xml')
        with open(mc_path, 'w', encoding='utf-8') as out:
            out.write(_module_config)
        for layout, in_data in ((False, ''), (True, 'Data/')):
            parser = FomodInstaller(mc_path, ['a.dll', 'b.dds', _p(
                'Data/c.esp')], '', '', '', game_dir_layout=layout)
            assert parser.get_fomod_files() == {'d3d11.dll': 'a.dll',
                _p(f'{in_data}Textures/b.dds'): 'b.dds',
                _p(f'{in_data}c.esp'): _p('Data/c.esp')}

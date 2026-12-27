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
"""Tests for the env package."""
import pytest

from ..env import canonize_ci_path, os_name

@pytest.mark.skipif(os_name == 'nt', reason='Windows is case-insensitive')
def test_canonize_ci_path_relative(monkeypatch, tmp_path):
    """Relative paths are looked up in the current directory."""
    (tmp_path / 'Docs').mkdir()
    (tmp_path / 'Docs' / 'Readme.txt').touch()
    monkeypatch.chdir(tmp_path)
    # Not even its first component exists - this used to loop forever
    assert canonize_ci_path('mods/skse/plugins') is None
    # Compare strings, as Paths compare case-insensitively
    assert canonize_ci_path('docs/README.txt').s == 'Docs/Readme.txt'

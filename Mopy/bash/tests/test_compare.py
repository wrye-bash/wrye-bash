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
"""Tests for comparing the objects that hold the data of the records."""
import pytest

from ..bolt import Flags
from ..brec import MelBase, MelModelCompare, MelString, MelUInt8Flags

class _FacegenFlags(Flags):
    head: bool

@pytest.mark.parametrize('attr, val, new_val, is_same', [
    ('modPath', 'a\\b.nif', 'A\\b.NIF', True),
    ('modPath', 'a\\b.nif', 'a\\c.nif', False),
    ('modb_p', b'\x01', b'\x02', True),
    ('modt_p', b'\x01', b'\x02', True),
    # 3D name, texture set and 3D index - we sort them on saving a plugin
    ('alternateTextures', [('Slide', 1, 0), ('Grip', 2, 1)],
     [('Grip', 2, 1), ('Slide', 1, 0)], True),
    ('alternateTextures', [('Slide', 1, 0)], [('Slide', 2, 0)], False),
    ('alternateTextures', [('Slide', 1, 0)], None, False),
    ('alternateTextures', [], None, True),
    ('facegen_model_flags', _FacegenFlags(0), None, True),
    ('facegen_model_flags', _FacegenFlags(1), None, False),
])
def test_compare_models(attr, val, new_val, is_same):
    """A model only changes if something we can see does."""
    mel_model = MelModelCompare('model', MelString(b'MODL', 'modPath'),
        MelBase(b'MODB', 'modb_p'), MelBase(b'MODT', 'modt_p'),
        MelBase(b'MODS', 'alternateTextures'),
        MelUInt8Flags(b'MODD', 'facegen_model_flags', _FacegenFlags))
    model, other = mel_model.mel_object_type(), mel_model.mel_object_type()
    model.modPath = other.modPath = 'a\\b.nif'
    setattr(model, attr, val)
    setattr(other, attr, val)
    assert model == other
    setattr(other, attr, new_val)
    assert (model == other) is (other == model) is is_same
    assert (model != other) is not is_same

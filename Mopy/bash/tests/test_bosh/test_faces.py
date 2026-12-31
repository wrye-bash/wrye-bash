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
"""Tests for importing faces to npc records."""
import pytest

from .. import set_game
from ... import bush
from ...bolt import FName
from ...bosh.faces import PCFaces
from ...brec import FormId, RecHeader
# The tests set up every game - RecordType.sig_to_class[b'NPC_'] is the class
# of the records module imported last, whatever the game set
from ...game.oblivion.records import MreNpc_
from ...mod_files import MasterMap

@pytest.fixture(autouse=True)
def _oblivion(monkeypatch):
    """setRace knows the races of the master of bush.game."""
    monkeypatch.setattr(bush, 'game', bush.game) # put the game back after us
    set_game('Oblivion (Steam)')

@pytest.mark.parametrize('race, skeleton, fnam', [
    pytest.param(0x023fe9, 'SkeletonBeast.NIF', b'\xdc<', id='Argonian'),
    pytest.param(0x0223c7, 'SkeletonBeast.NIF', b'T[', id='Khajiit'),
    pytest.param(0x000907, 'skeleton.nif', b'\x8e5', id='Imperial'),
])
def test_set_npc_attrs_race(race, skeleton, fnam):
    """The npc gets the skeleton and the FNAM of the race of the face - an
    int in the faces read from saves, mapped to the FormId setRace gets."""
    face_masters = [bush.game.master_file]
    plugin_masters = [*face_masters, FName('Faces.esp')]
    face = PCFaces.PCFace()
    face.race, face.eye, face.hair = race, None, None
    face.hairLength = face.hairRed = face.hairBlue = face.hairGreen = 0
    npc = MreNpc_(RecHeader(b'NPC_', arg2=FormId.from_tuple(
        (plugin_masters[-1], 0x800)), _entering_context=True))
    PCFaces._set_npc_attrs(npc, face, MasterMap(face_masters, plugin_masters))
    assert npc.race == FormId.from_tuple((face_masters[0], race))
    assert npc.model.modPath == rf'Characters\_Male\{skeleton}'
    assert npc.fnam == fnam

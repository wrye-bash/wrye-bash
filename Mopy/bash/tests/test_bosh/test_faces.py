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
import struct
from types import SimpleNamespace

import pytest

from .. import set_game
from ... import bush
from ...bolt import FName
from ...bosh._saves import Save_NPCEdits, SaveFile, SreNPC
from ...bosh.faces import PCFaces
from ...bosh.save_headers import OblivionSaveHeader, _PcNameStr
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

# Saves -----------------------------------------------------------------------
def _achr(pc_name: bytes):
    """The player ACHR of a save - 520 bytes of FaceGen data, the irefs of the
    race, hair and eyes, the hair length and color, the gender, the name and
    the iref of the class."""
    return (b'\x01' * 99 + b'\x02' * 520 + struct.pack('<3If4sB', 1, 2, 3, 0.5,
        b'\4\5\6\0', 1) + bytes([len(pc_name) + 1]) + pc_name + b'\0'
        + struct.pack('<I', 4) + b'\x07' * 9)

def _save_file(pc_name: bytes, npc_class=0x237a8):
    """A loaded save with the records of the player."""
    save_file = SaveFile(SimpleNamespace(fn_key=FName('Save1.ess')))
    save_file.header = header = object.__new__(OblivionSaveHeader)
    header.pc_name_pstr = _PcNameStr(pc_name)
    header.masters = save_file._masters = [bush.game.master_file]
    save_file.fids = [0, 0x907, 0x90475, 0x27306, npc_class]
    save_file.irefs = {f: i for i, f in enumerate(save_file.fids)}
    save_file.fid_recNum = {0x7: SreNPC().getTuple(125),
                            0x14: (49, 0, 125, _achr(pc_name))}
    return save_file

def _import_face(save_file, face, *flag_names):
    import_flags = PCFaces.pcf_flags()
    for flag_name in flag_names:
        setattr(import_flags, flag_name, True)
    PCFaces.save_setPlayerFace(save_file, face, import_flags)

@pytest.mark.parametrize('pc_name', [b'Bob', b'Zo\xeb', b'Ren\xe9e \x81'])
@pytest.mark.parametrize('face_name', [b'Al', b'Jos\xe9', b'\xcc\xee\xe4\x8d'])
def test_import_name(pc_name, face_name):
    """The name of the face keeps its bytes, and the class is right after it
    however long the names are."""
    face = PCFaces.save_getPlayerFace(_save_file(face_name))
    assert (face.race, face.npc_class) == (0x907, 0x237a8)
    save_file = _save_file(pc_name)
    _import_face(save_file, face, 'pcf_name', 'pcf_class')
    assert save_file.header.pc_name_pstr.raw == face_name
    assert save_file.fid_recNum[0x14][-1] == _achr(face_name)

def test_import_no_name():
    """An NPC of a plugin may have no name - then keep that of the player."""
    face = PCFaces.save_getPlayerFace(_save_file(b'Al'))
    face.pcName = ''
    _import_face(save_file := _save_file(b'Bob'), face, 'pcf_name')
    assert save_file.header.pc_name_pstr.raw == b'Bob'
    assert save_file.fid_recNum[0x14][-1] == _achr(b'Bob')

def test_rename_player(monkeypatch):
    """Renaming the player renames them in the ACHR record too, else we would
    not find the face data anymore."""
    monkeypatch.setattr(Save_NPCEdits, '_load_save', lambda self: None)
    monkeypatch.setattr(SaveFile, 'safeSave', lambda self: None)
    npc_edits = Save_NPCEdits(SimpleNamespace(header=SimpleNamespace()))
    npc_edits.saveFile = save_file = _save_file(b'Zo\xeb')
    for new_name, new_bytes in (('Hélène', b'H\xe9l\xe8ne'), ('Al', b'Al')):
        npc_edits.renamePlayer(new_name)
        assert save_file.fid_recNum[0x14][-1] == _achr(new_bytes)

def test_get_npc():
    """The NPCs created in game may have no change record."""
    save_file = _save_file(b'Bob')
    assert save_file.get_npc(0xFF000810) is None
    assert save_file.get_npc()[1] == 125

@pytest.mark.parametrize('save_class, face_class, new_class', [
    pytest.param(0x237a8, 0x1000777, 0x2000777, id='of a mod'),
    pytest.param(0x237a8, 0x22843, 0x237a8, id='custom class in the face'),
    pytest.param(0x22843, 0x237a8, 0x22843, id='custom class in the save')])
def test_import_fids(save_class, face_class, new_class):
    """The FormIDs of a mod get the index the mod has in the save, and we
    leave the custom classes where they are."""
    face = PCFaces.save_getPlayerFace(_save_file(b'Bob'))
    face.face_masters = [bush.game.master_file, FName('Mod.esp')]
    face.race, face.hair, face.eye = 0x1000123, 0x1000124, 0x27307
    face.npc_class = face_class
    save_file = _save_file(b'Bob', save_class)
    save_file._masters.append(FName('Other.esp'))
    _import_face(save_file, face, 'pcf_race', 'pcf_hair', 'pcf_eye',
                 'pcf_class')
    new_face = PCFaces.save_getPlayerFace(save_file)
    assert save_file._masters[2:] == ['Mod.esp']
    assert (new_face.race, new_face.hair, new_face.eye, new_face.npc_class
            ) == (0x2000123, 0x2000124, 0x27307, new_class)

def test_custom_class_master_order():
    """Oblivion.esm may not be the first master of the plugin of the face."""
    face = PCFaces.save_getPlayerFace(_save_file(b'Bob'))
    face.face_masters = [FName('Mod.esp'), bush.game.master_file]
    face.race = face.hair = face.eye = None
    face.npc_class = 0x1022843
    _import_face(save_file := _save_file(b'Bob'), face, 'pcf_class')
    assert PCFaces.save_getPlayerFace(save_file).npc_class == 0x237a8

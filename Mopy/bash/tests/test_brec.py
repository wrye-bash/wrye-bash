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
"""Tests for the records - only the headers for now."""
import io

from .. import bass
from ..bolt import struct_pack, structs_cache
from ..brec import ZERO_FID, ModReader, RecHeader, RecordHeader, unpack_header
from ..game.oblivion.records import MreTes4
from ..paths import GPath

def test_edit_plugin_header(monkeypatch, tmp_path):
    """Keep the bytes of what we don't edit, whatever encoding it is in."""
    monkeypatch.setitem(bass.dirs, 'mods', GPath(tmp_path))
    (tmp_path / 'Дом.esp').touch() # we have that one
    header = MreTes4(RecHeader(arg2=ZERO_FID, _entering_context=True))
    for sub_sig, sub_data in (subrecords := [
        (b'CNAM', b'Bob\0'), (b'SNAM', 'Новый\nмеч \0'.encode('cp1251')),
        (b'MAST', b'Mod Stra\xdfe.esp\0'), (b'MAST', b'A.esp\0'),
        (b'MAST', b'c.esp\0'), (b'MAST', b'C.ESP\0'), # the same as FNames
        (b'MAST', 'Дом.esp\0'.encode('cp1251')),
        (b'MAST', '新しい剣.esp\0'.encode('cp932'))]):
        with ModReader('test.esp', io.BytesIO(sub_data)) as ins:
            header.melSet.loaders[sub_sig].load_mel(header, ins, sub_sig,
                                                    len(sub_data))
    assert [*header.masters[:2], header.masters[4]] == [
        'Mod Straße.esp', 'A.esp', 'Дом.esp']
    header.author, header.masters[1] = 'Zoë', 'B.esp'
    header.dumpData(out := io.BytesIO())
    # cp1252 if the encoding in the settings is automatic
    edits = {b'Bob\0': b'Zo\xeb\0', b'A.esp\0': b'B.esp\0'}
    for _sub_sig, sub_data in subrecords:
        assert edits.get(sub_data, sub_data) in out.getvalue()

def test_morrowind_record_header(monkeypatch):
    """Those have no form ids, the last field is the flags."""
    header_format = '=4sIII'
    for att, val in {'rec_header_size': 16, 'has_form_ids': False,
                     'rec_pack_format_str': header_format,
                     'header_unpack': structs_cache[header_format].unpack,
                     'plugin_form_version': 0,
                     'valid_record_sigs': {b'TES3'}}.items():
        monkeypatch.setattr(RecordHeader, att, val)
    raw_header = struct_pack(header_format, b'TES3', 300, 0, 0x2400)
    with ModReader('test.esp', io.BytesIO(raw_header)) as ins:
        rec_header = unpack_header(ins)
    assert rec_header.blob_size == 300
    assert rec_header.flags1 == 0x2400
    assert rec_header.fid.is_null()
    assert rec_header.pack_head() == raw_header

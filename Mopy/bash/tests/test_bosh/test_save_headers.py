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
import io
import struct
import zlib
from types import SimpleNamespace

import pytest

from ... import bosh, paths, plugin_types
from ...bosh.save_headers import MorrowindSaveHeader, OblivionSaveHeader, \
    StarfieldSaveHeader, _PcNameStr, _write_s16_list
from ...exception import SaveHeaderError
from ...game import _SFPluginFlag
from ...paths import FName

# Helpers ---------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _sf_scale_flags(monkeypatch):
    """The plugin table has a block per scale flag - ESL, then MID for
    Starfield. Those are only set up when a game's install is."""
    monkeypatch.setattr(plugin_types, 'scale_flags', {
        _SFPluginFlag.ESL: 253, _SFPluginFlag.MID: 252})

def _str16(bstr: bytes):
    return struct.pack('<H', len(bstr)) + bstr

# creation name, creation id and flags of a plugin
_creation = (b'Creation Name', b'TM_0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0',
             b'\1\0')
_no_creation = (b'', b'', b'')

def _sf_plugin(name: bytes, form_version, creation_data):
    """A plugin entry of a Starfield save's plugin table - creation_data is
    None for the plugins that carry no creation metadata."""
    entry = _str16(name)
    if form_version >= 140:
        entry += b'\0' if creation_data is None else b'\1'
    if creation_data is not None:
        # creation name, id, flags and achievement friendly
        entry += b''.join(map(_str16, creation_data)) + b'\1'
    return entry

def _sf_save(form_version, regular, light=(), medium=(), tail=b''):
    """Decompressed contents of a Starfield save: its header, its plugin
    table - (name, creation_data) pairs - and tail for the rest of it."""
    header = (struct.pack('<IBI', 186, 12, 7) + _str16(b'Barrett')
        + struct.pack('<I', 42) + _str16(b'New Atlantis')
        + _str16(b'3d.4h.5m.3 days.4 hours.5 minutes')
        + _str16(b'HumanRace') + struct.pack('<HffQI', 0, 1.0, 2.0, 0, 0)
        + b'\0' * 8)
    def _block(count_fmt, plugins):
        return struct.pack(count_fmt, len(plugins)) + b''.join(
            _sf_plugin(n, form_version, c) for n, c in plugins)
    table = (_block('<B', regular) + _block('<H', light)
             + _block('<I', medium))
    return (b'SFS_SAVEGAME' + struct.pack('<I', len(header)) + header
        + bytes([form_version]) + _str16(b'1.12.30.0') + _str16(b'1.7.23.0')
        # the plugin table size includes the two bytes after it
        + struct.pack('<H', len(table) + 2) + b'\0\0' + table + tail)

def _bcps(payload: bytes, chunk_size=0, align=16):
    """Wrap payload in a BCPS container, as the game does: it is split into
    chunk_size chunks, each compressed separately and padded to a multiple of
    align - see SFS.bt in Nexus-Mods/StarfieldSaveTool."""
    chunk_size = chunk_size or len(payload)
    chunks = [zlib.compress(payload[i:i + chunk_size])
              for i in range(0, len(payload), chunk_size)]
    chunk_sizes = struct.pack(f'<{len(chunks)}I', *map(len, chunks))
    return (struct.pack('<4sIQQQQQQQI4s', b'BCPS', 1, 72, 0,
        72 + len(chunk_sizes), len(payload), 0, chunk_size, align, 0,
        b'ZIP ') + chunk_sizes + b''.join(
        c + b'\xff' * (-len(c) % align) for c in chunks))

def _read_header(container: bytes):
    return StarfieldSaveHeader(SimpleNamespace(abs_path='Save1.sfs'),
                               ins=io.BytesIO(container))

def _check_masters(form_version, regular, light, medium, **bcps_kwargs):
    sf_save = _sf_save(form_version, regular, light, medium)
    header = _read_header(_bcps(sf_save, **bcps_kwargs))
    assert header.masters_regular == [n.decode() for n, _c in regular]
    assert header.scale_masters == {
        _SFPluginFlag.ESL: [n.decode() for n, _c in light],
        _SFPluginFlag.MID: [n.decode() for n, _c in medium]}
    return header

# Starfield plugin table ------------------------------------------------------
@pytest.mark.parametrize('form_version', [122, 139])
def test_sf_v122_creation_metadata(form_version):
    """Before 140 there was no flag for the creation metadata: the plugins
    the game had hardcoded as core lack it, whatever their case - but not
    ones we pin since, like ShatteredSpace.esm (#730)."""
    regular = [(b'Starfield.esm', None), (b'Constellation.esm', None),
        (b'OLDMARS.ESM', None), (b'BlueprintShips-Starfield.esm', None),
        (b'SFBGS003.esm', None), (b'sfbgs006.esm', None),
        (b'SFBGS007.esm', None), (b'SFBGS008.esm', None),
        (b'ShatteredSpace.esm', _creation), (b'SFBGS004.esm', _creation),
        (b'Unofficial Starfield Patch.esm', _no_creation)]
    light = [(b'Light.esm', _creation)]
    medium = [(b'Medium.esm', _no_creation)]
    _check_masters(form_version, regular, light, medium)

def test_sf_v140_creation_flag():
    """From 140 on, a flag before the creation metadata says if it's
    there - the names don't matter."""
    regular = [(b'Starfield.esm', None), (b'SFBGS003.esm', _creation),
               (b'ShatteredSpace.esm', None), (b'Mod.esm', _no_creation)]
    light = [(b'Light.esm', None)]
    medium = [(b'Medium.esm', _creation)]
    header = _check_masters(140, regular, light, medium)
    assert header.pcName == 'Barrett'

def test_remap_masters():
    """The masters are looked up as FNames, and those we don't rename keep
    their bytes - whatever encoding we used to decode them."""
    regular = [b'Starfield.esm', b'\x81A.esm']
    header = _read_header(_bcps(_sf_save(140, [(m, None) for m in regular],
        [(b'Light.esm', None)], [(b'Medium.esm', None)])))
    star, other, _light, medium = header.masters_paths
    header.remap_masters({FName('LIGHT.esm'): FName('Light 2.esm')})
    assert header.masters_paths == [star, other, 'Light 2.esm', medium]
    assert header.scale_masters_paths[_SFPluginFlag.ESL] == ['Light 2.esm']
    _write_s16_list(out := io.BytesIO(), header.masters)
    assert out.getvalue() == b''.join(map(_str16, (*regular, b'Light 2.esm',
                                                   b'Medium.esm')))

def test_player_name_encoding():
    """The newer games may use utf-8, don't take it for another encoding."""
    assert _PcNameStr('Довакин'.encode('utf-8')) == 'Довакин'

# BCPS chunks -----------------------------------------------------------------
_regular = [(b'Starfield.esm', None),
            *((b'Mod%02d.esm' % i, _creation) for i in range(20))]
_light = [(b'Light.esm', _creation)]
_medium = [(b'Medium.esm', _no_creation)]

@pytest.mark.parametrize('chunk_size', [64, 1 << 18])
def test_bcps_chunks(chunk_size):
    """The header and plugin table may span several chunks - or the whole
    save may be smaller than one chunk."""
    _check_masters(140, _regular, _light, _medium, chunk_size=chunk_size)

def test_bcps_inflates_needed_chunks_only():
    """Reading the header must not inflate the rest of the save - here the
    chunks past the first one are garbage."""
    sf_save = _sf_save(140, _regular, _light, _medium,
                       tail=bytes(range(256)) * 64)
    container = _bcps(sf_save, chunk_size=4096)
    comp_location, = struct.unpack_from('<Q', container, 24)
    first_comp_size, = struct.unpack_from('<I', container, 72)
    first_end = comp_location + first_comp_size
    container = container[:first_end] + b'\xff' * (len(container) - first_end)
    header = _read_header(container)
    assert header.masters_regular == [n.decode() for n, _c in _regular]

def test_bcps_broken_chunk():
    """A chunk the header needs that does not inflate fails the read."""
    container = _bcps(_sf_save(140, _regular, _light, _medium),
                      chunk_size=64)
    with pytest.raises(SaveHeaderError, match='ZLIB error while '
                       'decompressing zlib-compressed header'):
        _read_header(container[:len(container) // 2])

def test_morrowind_broken_save(monkeypatch):
    """The ones we can't load, or that have no data of the player, must raise
    the error that marks them as corrupted - else we don't boot."""
    save_path = SimpleNamespace(abs_path='Save1.ess')
    a_plugin = SimpleNamespace(header=SimpleNamespace(pc_curr_health=None))
    for mod_info in (False, a_plugin):
        monkeypatch.setattr(bosh, 'modInfos', SimpleNamespace(
            get_update_info=lambda _path: mod_info))
        with pytest.raises(SaveHeaderError, match='Save1.ess'):
            MorrowindSaveHeader(save_path, ins=io.BytesIO())

# Keeping the bytes of the strings --------------------------------------------
def _bzstr8(bstr: bytes):
    return bytes([len(bstr) + 1]) + bstr + b'\0'

def _ob_save(*masters: bytes, pc_name=b'Bob', cell=b'Weye'):
    """An Oblivion save - the address after the masters moves with them."""
    header = (struct.pack('<I', 1) + _bzstr8(pc_name) + struct.pack('<H', 1)
        + _bzstr8(cell) + struct.pack('<fI', 1.0, 0) + b'\0' * 16
        + struct.pack('<III', 8, 0, 0))
    ob_save = (b'TES4SAVEGAME\x00\x7d' + b'\0' * 16
        + struct.pack('<II', 125, len(header)) + header
        + bytes([len(masters)]) + b''.join(bytes([len(m)]) + m for m in
                                           masters))
    return ob_save + struct.pack('<I', len(ob_save) + 100) + b'The rest'

@pytest.mark.parametrize('encoding, new_name', [
    ('cp1252', 'Été.esp'), ('cp1251', 'Новый.esp'), (None, 'Été.esp')])
def test_rename_master(monkeypatch, encoding, new_name):
    """Renaming a master keeps the bytes of the others, whatever encoding
    those are in."""
    monkeypatch.setattr(paths, 'pluginEncoding', encoding)
    masters = [b'Oblivion.esm', b'A.esp', b'caf\xe9.esp',
               'Мод.esp'.encode('cp1251'), 'モ.esp'.encode('cp932')]
    header = OblivionSaveHeader(SimpleNamespace(abs_path='Save1.ess'),
                                ins=(ins := io.BytesIO(_ob_save(*masters))))
    header.remap_masters({FName('A.esp'): FName(new_name)})
    with pytest.raises(AttributeError): # we failed to write, so try again
        header.write_header(ins, None)
    ins.seek(0)
    header.write_header(ins, out := io.BytesIO())
    masters[1] = new_name.encode(encoding or 'cp1252')
    assert out.getvalue() == _ob_save(*masters)

@pytest.mark.parametrize('encoding, new_name', [
    ('cp1252', 'José'), ('cp1251', 'Ольга'), (None, 'José')])
def test_rename_player(monkeypatch, encoding, new_name):
    """We keep the bytes of the name and the location of the player, unless
    the player is renamed."""
    monkeypatch.setattr(paths, 'pluginEncoding', encoding)
    def _save(pc_name: bytes):
        return _ob_save(b'caf\xe9.esp', pc_name=pc_name, cell=b'Ch\xe2teau')
    def _check_dump(pc_name: bytes):
        header.dump_header(out := io.BytesIO())
        # the address is not part of the header
        assert out.getvalue() == _save(pc_name)[:-len(b'1234The rest')]
    for old_bytes in ('Zoë'.encode('cp1252'), 'Яна'.encode('cp1251')):
        header = OblivionSaveHeader(SimpleNamespace(abs_path='Save1.ess'),
            load_image=True, ins=io.BytesIO(_save(old_bytes)))
        _check_dump(old_bytes)
        header.pcName = new_name
        _check_dump(new_name.encode(encoding or 'cp1252'))

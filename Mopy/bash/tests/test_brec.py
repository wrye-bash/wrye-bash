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
"""Tests for the records - mostly the strings and the headers for now."""
import copy
import io
import re
from types import SimpleNamespace

import pytest

from .. import bass, paths
from ..bolt import ChardetStr, PathStr, PluginStr, RawStr, struct_pack, \
    structs_cache
from ..brec import ZERO_FID, AutoFixedString, FormId, MelBounds, MelEdid, \
    MelGroup, MelPath, MelPaths, MelRecord, MelString, MobObjects, ModReader, \
    MreRecord, RecHeader, RecordHeader, ShortFidWriteContext, Subrecord, \
    unpack_header
from ..game.oblivion.records import MreTes4
from ..game.skyrim.records import MreDobj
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
    header.author = 'Al'
    header.masters = [header.masters[0], 'B.esp', *header.masters[2:]]
    header.dumpData(out := io.BytesIO())
    edits = {b'Bob\0': b'Al\0', b'A.esp\0': b'B.esp\0'}
    for _sub_sig, sub_data in subrecords:
        assert edits.get(sub_data, sub_data) in out.getvalue()

@pytest.fixture(autouse=True)
def _cp1252(monkeypatch):
    monkeypatch.setattr(paths, 'pluginEncoding', 'cp1252')

class TestPluginStrings:
    _japanese = 'アーケイの祝福を受けた剣'

    @pytest.mark.parametrize('encoding, raw, uni_str, dumped', [
        ('cp1252', b'\xc9p\xe9e dor\xe9e', 'Épée dorée', None), # as we read it
        ('utf-8', b'\xc9p\xe9e dor\xe9e', 'Épée dorée',
         b'\xc3\x89p\xc3\xa9e dor\xc3\xa9e'),
        # cp1252 can't encode this, better keep the bytes than mangle them
        ('cp1252', _japanese.encode('cp932'), _japanese, None),
        # some texts mix encodings
        ('cp1252', b'It\x92s\n\xe2\x80\x9cYou\xe2\x80\x9d', 'It’s\n“You”',
         b'It\x92s\n\x93You\x94'),
        (None, b'It\x92s\n\xe2\x80\x9cYou\xe2\x80\x9d', 'It’s\n“You”', None),
    ])
    def test_reencode(self, monkeypatch, encoding, raw, uni_str, dumped):
        """Dump the strings in pluginEncoding if we can, else as we read them.
        It must make no difference if we had to decode them or not."""
        monkeypatch.setattr(paths, 'pluginEncoding', encoding)
        mel_full = MelString(b'FULL', 'full')
        mel_obj = MelGroup('test_group', mel_full).mel_object_type()
        with ModReader('test.esp', io.BytesIO(raw)) as ins:
            mel_full.load_mel(mel_obj, ins, b'FULL', len(raw))
        for do_decode in (False, True):
            if do_decode: assert mel_obj.full == uni_str
            assert mel_full.pack_subrecord_data(mel_obj) == (dumped or raw)

    def test_fixed_string(self, monkeypatch):
        """Don't guess the encoding of a string we have encoded."""
        monkeypatch.setattr(paths, 'pluginEncoding', 'cp1252')
        fixed_str = AutoFixedString(ChardetStr.from_unicode('José'), 8)
        assert fixed_str.dump() == b'Jos\xe9\x00\x00\x00\x00'

    def test_case(self):
        """The case matters for all the strings but the paths. The eids are
        used as keys, along with plain strings."""
        test_group = MelGroup('test_group', MelEdid(),
            MelPath(b'MODL', 'mod_path'), MelPaths(b'KFFZ', 'anims'))
        mel_obj = test_group.mel_object_type()
        for mel, raw in zip(test_group.elements, (b'IronSword\x00',
                b'Armor\\Iron.nif\x00', b'A.kf\x00b.kf\x00')):
            with ModReader('test.esp', io.BytesIO(raw)) as ins:
                mel.load_mel(mel_obj, ins, mel.mel_sig, len(raw))
        assert mel_obj.eid == 'IronSword' != mel_obj.eid.lower()
        assert 'IronSword' in {mel_obj.eid} and mel_obj.eid in {'IronSword'}
        assert 'ironsword' not in {mel_obj.eid}
        assert mel_obj.mod_path == 'armor\\iron.NIF'
        assert mel_obj.anims == ['a.kf', 'B.kf']

_test_group = MelGroup('test_group', MelEdid(), MelPaths(b'KFFZ', 'anims'))
_eid_el, _anims_el = _test_group.elements

def _load(element, raw_bytes):
    mel_obj = _test_group.mel_object_type()
    with ModReader('test.esp', io.BytesIO(raw_bytes)) as ins:
        element.load_mel(mel_obj, ins, element.mel_sig, len(raw_bytes))
    return mel_obj

def _dump(element, mel_obj):
    element.dumpData(mel_obj, out := io.BytesIO())
    return out.getvalue()[Subrecord.sub_header_size:]

def _stored(element, mel_obj):
    return getattr(type(mel_obj), element.attr).peek(mel_obj)

class TestLazyStrings:
    @pytest.mark.parametrize('raw_bytes', [b'IronSword\x00', b'Caf\xe9\x00',
        b'a\nb \r\n \x00', # don't normalize the newlines
        b'a\x81\x8d\x90b\x00']) # can't be decoded in cp1252
    def test_decode_on_access(self, raw_bytes):
        """Only decode if asked to and don't let this affect the dump."""
        mel_obj = _load(_eid_el, raw_bytes)
        assert _dump(_eid_el, mel_obj) == raw_bytes
        obj_copy = copy.deepcopy(mel_obj)
        for o in (mel_obj, obj_copy):
            assert o.has_mel_data()
            assert type(_stored(_eid_el, o)) is RawStr
        assert isinstance(mel_obj.eid, str)
        assert mel_obj.eid is mel_obj.eid # decoded once
        assert type(_stored(_eid_el, obj_copy)) is RawStr
        assert _dump(_eid_el, mel_obj) == raw_bytes
        assert mel_obj.eid == obj_copy.eid

    def test_set(self):
        mel_obj = _load(_eid_el, b'Caf\xe9\x00')
        mel_obj.eid += '\n\xe9' # a plain str, encoded on dump
        assert _dump(_eid_el, mel_obj) == b'Caf\xe9\n\xe9\x00'
        mel_obj.eid = None
        assert _dump(_eid_el, mel_obj) == b''
        del mel_obj.eid # back to the default
        assert mel_obj.eid is None

    def test_missing(self):
        """Fall back to the defaults, see GetAttrer."""
        mel_obj = _test_group.mel_object_type()
        assert mel_obj.eid is None
        assert mel_obj.anims == []
        assert not mel_obj.has_mel_data()

    def test_copy_missing_group(self):
        """The copy must not get the groups that the original lacks, we would
        dump their required subrecords."""
        outer = MelGroup('outer', MelBounds(is_required=True))
        mel_obj = outer.mel_object_type()
        for obj in (mel_obj, copy.copy(mel_obj), copy.deepcopy(mel_obj)):
            assert not obj.has_mel_data()

    def test_string_list(self, monkeypatch):
        mel_obj = _load(_anims_el, raw_bytes := b'A.kf\x00b\xe9.kf\x00\x00')
        assert _dump(_anims_el, mel_obj) == raw_bytes
        mel_obj.anims.append('c.kf')
        assert mel_obj.anims == ['a.kf', 'B\xe9.kf', 'c.kf'] # ignores the case
        assert _dump(_anims_el, mel_obj) == \
               b'A.kf\x00b\xe9.kf\x00c.kf\x00\x00'
        monkeypatch.setattr(paths, 'pluginEncoding', 'utf-8')
        mel_obj = _load(_anims_el, raw_bytes)
        assert _dump(_anims_el, mel_obj) == b'A.kf\x00b\xc3\xa9.kf\x00\x00'

class TestPluginStr:
    def test_is_a_str(self):
        """The code using the strings must not need to convert them."""
        pstr = PluginStr(b'Caf\xe9\x00\x00')
        assert re.sub('Caf', 'caf', pstr) == 'caf\xe9'
        assert ', '.join([pstr, pstr]) == 'Caf\xe9, Caf\xe9'
        assert 'Caf\xe9s'.startswith(pstr)
        assert type(pstr.lower()) is str
        assert pstr.raw == b'Caf\xe9'

    @pytest.mark.parametrize('uni_str', ['abc', 'Caf\xe9', '\u041c\u043e'])
    def test_from_unicode(self, uni_str):
        for str_type in (PluginStr, PathStr):
            pstr = str_type.from_unicode(uni_str)
            assert str(pstr) == uni_str
            assert pstr.raw.decode(pstr.encoding) == uni_str
            assert str_type.from_unicode(pstr).raw == pstr.raw

class TestPluginHeader:
    @pytest.fixture
    def plugin_header(self):
        return MreTes4(RecHeader(arg2=ZERO_FID, _entering_context=True))

    @pytest.mark.parametrize('encoding', ['cp1252', None])
    def test_set_description(self, monkeypatch, plugin_header, encoding):
        """Always dump Windows newlines, whatever the encoding."""
        monkeypatch.setattr(paths, 'pluginEncoding', encoding)
        plugin_header.author = 'a'
        plugin_header.description = 'a\nb \xf1'
        assert plugin_header.author == 'a'
        assert plugin_header.description == 'a\nb \xf1'
        plugin_header.dumpData(out := io.BytesIO())
        assert b'a\r\nb \xf1\x00' in out.getvalue()

    def test_set_author(self, plugin_header):
        plugin_header.author = 'Caf\xe9\n'
        assert plugin_header.author == 'Caf\xe9'
        plugin_header.dumpData(out := io.BytesIO())
        assert b'Caf\xe9\x00' in out.getvalue()

    def test_keep_newlines(self, monkeypatch, plugin_header):
        """Dump the author and the description as we read them - converting the
        newlines would make a long one lose the bash tags at its end."""
        monkeypatch.setattr(paths, 'pluginEncoding', 'cp1252')
        raws = b'\xe0\nb\x00', b'\xe0\nb\n' * 200 + b'{{BASH:Delev}}\x00'
        for mel, raw in zip((MreTes4.MelAuthor(), MreTes4.MelDescription()),
                            raws):
            with ModReader('test.esp', io.BytesIO(raw)) as ins:
                mel.load_mel(plugin_header, ins, mel.mel_sig, len(raw))
        assert plugin_header.author == 'àb'
        assert plugin_header.description == 'à\nb\n' * 200 + '{{BASH:Delev}}'
        plugin_header.dumpData(out := io.BytesIO())
        assert all(raw in out.getvalue() for raw in raws)

    @pytest.mark.parametrize('encoding, author', [('cp1251', 'Яна'),
                                                  ('utf-8', 'José')])
    def test_keep_author(self, monkeypatch, plugin_header, encoding, author):
        """chardet guesses the encoding of those wrong, so don't dump the text
        we decoded. Encode the new ones in the encoding of the plugins."""
        monkeypatch.setattr(paths, 'pluginEncoding', encoding)
        raw = author.encode(encoding) + b'\x00'
        with ModReader('test.esp', io.BytesIO(raw)) as ins:
            MreTes4.MelAuthor().load_mel(plugin_header, ins, b'CNAM', len(raw))
        plugin_header.author = plugin_header.author # the mod details do this
        plugin_header.dumpData(out := io.BytesIO())
        assert raw in out.getvalue()
        plugin_header.author = new_author = author * 2
        plugin_header.dumpData(out := io.BytesIO())
        assert new_author.encode(encoding) in out.getvalue()

    @pytest.mark.parametrize('new_masters, new_sizes', [
        (['A.esm', 'B.esp'], [1, 2]), # set when editing the header in the GUI
        (['A.esm', 'C.esp'], [1, 2]), # rename
        (['C.esm', 'a.ESM', 'B.esp'], [0, 1, 2]), # add
        (['B.esp'], [2]), # remove
    ])
    def test_keep_master_sizes(self, plugin_header, new_masters, new_sizes):
        plugin_header.masters = ['A.esm', 'B.esp']
        assert plugin_header.master_sizes == [0, 0]
        plugin_header.master_sizes = [1, 2]
        plugin_header.masters = new_masters
        assert plugin_header.masters == new_masters
        assert plugin_header.master_sizes == new_sizes

    def test_keep_master_bytes(self, monkeypatch, plugin_header):
        """Editing the header must not encode the masters we don't rename."""
        monkeypatch.setattr(paths, 'pluginEncoding', 'cp1251')
        mel_mast, *_mel_size = MreTes4.MelMasterNames().elements
        for raw in (raw_masters := (b'\xcc\xee\xe4.esp\x00', b'A.esp\x00')):
            with ModReader('test.esp', io.BytesIO(raw)) as ins:
                mel_mast.load_mel(plugin_header, ins, b'MAST', len(raw))
        plugin_header.masters = [plugin_header.masters_paths[0], 'B.esp']
        plugin_header.dumpData(out := io.BytesIO())
        assert raw_masters[0] in out.getvalue()
        assert b'B.esp\x00' in out.getvalue()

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

def test_record_attributes():
    """The records need the attributes of MreRecord, f.i. data has their bytes,
    so the elements can't use those."""
    record_classes = [MelRecord]
    for rec_class in record_classes: # of all games
        record_classes.extend(rec_class.__subclasses__())
        if rec_class.melSet:
            assert not {*MreRecord.__slots__} & {
                *rec_class.melSet.getSlotsUsed()}, rec_class

def test_dump_dobj():
    """MelExtra wraps an element that is a wrapper itself there."""
    raw_dnam = b'ABCD\x01\0\0\0PCMD\x02\0\0\0junk'
    mel_dnam = MreDobj.melSet.loaders[b'DNAM']
    dobj = SimpleNamespace(default_objects=[])
    with ModReader('test.esp', io.BytesIO(raw_dnam)) as ins:
        mel_dnam.load_mel(dobj, ins, b'DNAM', len(raw_dnam))
    with ShortFidWriteContext():
        mel_dnam.dumpData(dobj, out := io.BytesIO())
    assert out.getvalue().endswith(raw_dnam)

def test_sort_group():
    """Those with a NULL FormID may have their eid as key, they go first."""
    keys = [None, 'fA', 'sB', FormId(0x800), FormId(0x801)]
    group = SimpleNamespace(id_records=dict.fromkeys(reversed(keys)))
    with ShortFidWriteContext():
        MobObjects._sort_group(group)
    assert [*group.id_records] == keys

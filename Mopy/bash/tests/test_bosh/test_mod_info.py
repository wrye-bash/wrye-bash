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
"""Tests for the mod_info module. All names and values are made up."""
import os
import shutil

from ...bosh import mod_info
from ...bosh.mod_info import Field, cached_read, find_info_xml, \
    parse_info_xml, read_info_xml, resolve, set_edit, store_read
from ...wbtemp import new_temp_dir

_XML = '''<?xml version="1.0" encoding="UTF-8"?>
<fomod>
    <Name>Example Mod</Name>
    <Author>Example Author</Author>
    <Version>1.2</Version>
    <Website>https://example.com/mod</Website>
    <Id>123</Id>
    <DownloadId>-1</DownloadId>
    <Description>An [b]example[/b] mod.</Description>
</fomod>'''
_FIELDS = {'mod_id': '123', 'version': '1.2', 'author': 'Example Author',
           'url': 'https://example.com/mod',
           'description': 'An [b]example[/b] mod.'}
_INFO = os.path.join('fomod', 'info.xml')

class _Inst:
    """Stands in for an Installer: only what mod_info uses."""
    is_marker = is_archive = False

    def __init__(self, name='Example Mod.7z', files=(_INFO,), root='',
                 abs_path=''):
        self.fn_key = name
        self.fileSizeCrcs = [(f, 1, 0) for f in files]
        self.extras_dict = {'root_path': root} if root else {}
        self.fsize, self.ftime = 100, 1000.0
        self.abs_path = abs_path

# Reading ---------------------------------------------------------------------
def test_parse():
    assert parse_info_xml(_XML.encode('utf-8')) == _FIELDS

def test_parse_utf16_no_declaration():
    xml = _XML.split('\n', 1)[1]
    assert parse_info_xml(xml.encode('utf-16')) == _FIELDS

def test_parse_lower_case_and_empty():
    xml = b'<fomod><version>2</version><author> </author><id>0</id></fomod>'
    assert parse_info_xml(xml) == {'version': '2'}

def test_parse_id_not_a_number():
    assert parse_info_xml(b'<fomod><Id>abc</Id></fomod>') == {}

def test_parse_not_xml():
    for data in (b'', b'not xml', b'<fomod>', b'\xff\xfe\x00'):
        assert parse_info_xml(data) == {}

def test_find_top_and_under_root():
    root = 'Wrapper' + os.sep
    assert find_info_xml(_Inst(files=('a.esp', _INFO.upper()))) == \
        _INFO.upper()
    assert find_info_xml(_Inst(files=(_INFO, root + _INFO),
                               root=root)) == root + _INFO
    assert find_info_xml(_Inst(files=('a.esp',))) == ''

def test_find_marker():
    marker = _Inst()
    marker.is_marker = True
    assert find_info_xml(marker) == ''

def test_read_project(tmp_path):
    (tmp_path / 'fomod').mkdir()
    (tmp_path / _INFO).write_text(_XML, encoding='utf-8')
    assert read_info_xml(_Inst(abs_path=tmp_path), _INFO) == _FIELDS

def test_read_archive_cleans_up(tmp_path, monkeypatch):
    src = tmp_path / 'src'
    (src / 'fomod').mkdir(parents=True)
    (src / _INFO).write_text(_XML, encoding='utf-8')
    unpacked = []
    def unpack(files):
        unpack_dir = new_temp_dir(base_dir=tmp_path)
        shutil.copytree(src, unpack_dir, dirs_exist_ok=True)
        unpacked.append(unpack_dir)
        return unpack_dir
    inst = _Inst()
    inst.is_archive = True
    inst.unpackToTemp = unpack
    assert read_info_xml(inst, _INFO) == _FIELDS
    assert not os.path.exists(unpacked[0])

def test_read_missing(tmp_path):
    assert read_info_xml(_Inst(abs_path=tmp_path), _INFO) is None

def test_cache():
    inst = _Inst()
    assert cached_read(inst) is None
    store_read(inst, {'version': '1'})
    assert cached_read(inst) == {'version': '1'}
    inst.fsize = 101
    assert cached_read(inst) is None

# Resolving -------------------------------------------------------------------
def test_from_info_xml():
    info = resolve(_Inst(), _FIELDS)
    xml = mod_info._src_xml()
    assert info.mod_id == Field('123', xml)
    assert info.version == Field('1.2', xml)
    assert info.author == Field('Example Author', xml)
    assert info.url == Field('https://example.com/mod', xml)
    assert info.use_url
    assert info.custom_url() == 'https://example.com/mod'
    assert info.description.value == 'An [b]example[/b] mod.'

def test_mod_id_from_name():
    inst = _Inst(name='Example Mod-456-1-0.7z')
    assert resolve(inst, {}).mod_id == Field('456', mod_info.src_name())
    assert resolve(inst, _FIELDS).mod_id.value == '123'

def test_nothing():
    info = resolve(_Inst(), None)
    assert info.mod_id == info.version == info.url == Field()
    assert not info.use_url and info.custom_url() == ''

def test_marker():
    marker = _Inst(name='==Example==')
    marker.is_marker = True
    assert resolve(marker, _FIELDS).version == Field()

# Editing ---------------------------------------------------------------------
def test_edit_wins_and_clears():
    inst = _Inst()
    assert set_edit(inst, 'version', ' 2.0 ', _FIELDS)
    assert resolve(inst, _FIELDS).version == Field('2.0',
                                                   mod_info._src_edit())
    assert set_edit(inst, 'version', '', _FIELDS)
    assert resolve(inst, _FIELDS).version.value == '1.2'
    assert mod_info.EDITS_KEY not in inst.extras_dict

def test_edit_same_as_package_not_saved():
    inst = _Inst()
    assert not set_edit(inst, 'author', 'Example Author', _FIELDS)
    assert mod_info.EDITS_KEY not in inst.extras_dict

def test_mod_id_digits_only():
    inst = _Inst()
    set_edit(inst, 'mod_id', '12a', {})
    assert resolve(inst, {}).mod_id == Field()
    set_edit(inst, 'mod_id', '789', {})
    assert resolve(inst, {}).mod_id.value == '789'

def test_use_url_untick():
    inst = _Inst()
    assert set_edit(inst, 'use_url', False, _FIELDS)
    info = resolve(inst, _FIELDS)
    assert not info.use_url and info.custom_url() == ''
    assert not set_edit(inst, 'use_url', False, _FIELDS)

def test_edits_dict_replaced_not_changed():
    """Duplicate shares the dict with a shallow copy: never change it in
    place."""
    inst = _Inst()
    set_edit(inst, 'author', 'Someone', {})
    dup = _Inst()
    dup.extras_dict = dict(inst.extras_dict)
    set_edit(dup, 'author', 'Someone Else', {})
    assert resolve(inst, {}).author.value == 'Someone'

# Nexus and resetting ---------------------------------------------------------
def test_nexus_id_before_info_xml():
    inst = _Inst(name='Example Mod-456-1-0.7z')
    mod_info.set_nexus_ids(inst, 789, 10)
    assert resolve(inst, _FIELDS).mod_id == Field('789',
                                                  mod_info._src_nexus())
    set_edit(inst, 'mod_id', '5', _FIELDS)
    assert resolve(inst, _FIELDS).mod_id.value == '5'

def test_reset_mod_id():
    inst = _Inst(name='Example Mod-456-1-0.7z')
    assert not mod_info.has_saved_mod_id(inst)
    assert not mod_info.reset_mod_id(inst)
    mod_info.set_nexus_ids(inst, 789)
    set_edit(inst, 'mod_id', '5', {})
    set_edit(inst, 'author', 'Someone', {})
    assert mod_info.has_saved_mod_id(inst)
    assert mod_info.reset_mod_id(inst)
    assert not mod_info.has_saved_mod_id(inst)
    info = resolve(inst, {})
    assert info.mod_id == Field('456', mod_info.src_name())
    assert info.author.value == 'Someone' # other edits stay

def test_mod_id():
    inst = _Inst(name='Example Mod-456-1-0.7z')
    assert mod_info.mod_id(inst) == 456 # from its name
    store_read(inst, {'mod_id': '123'})
    assert mod_info.mod_id(inst) == 123
    mod_info.set_nexus_ids(inst, 789)
    assert mod_info.mod_id(inst) == 789
    set_edit(inst, 'mod_id', '5', {})
    assert mod_info.mod_id(inst) == 5
    assert mod_info.mod_id(_Inst(name='No ID.7z')) == 0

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
"""Tests for the csv files we export and import."""
import csv

import pytest

from ..brec import FormId, MelSpitOld, attr_csv_struct
from ..game.oblivion.records import MreIngr
from ..parsers import ActorFactions, FactionRelations, FullNames, ItemPrices
from ..paths import FName, GPath

def test_spell_flags():
    """The spell flags we export must be those of the records."""
    csv_flags = {att for att in attr_csv_struct if 'spell_flags.' in att}
    rec_flags = MelSpitOld.SpellFlagsOld(0xFF).getTrueAttrs()
    assert csv_flags == {f'spell_flags.{x}' for x in rec_flags}

def test_csv_columns():
    """Import what we export as it was."""
    for att, *vals in (('full', 'The "Big" One', '"a", "b"', '', None),
                       ('enchantment_charge', 1600, 0, None)):
        from_csv, _header, to_csv = attr_csv_struct[att]
        for val in vals:
            csv_field, = next(csv.reader([to_csv(val)]))
            assert from_csv(csv_field) == val

def test_decimal_comma():
    """Spreadsheets save the floats we export as the user's locale wants."""
    assert attr_csv_struct['weight'][0]('12,5') == 12.5

def test_broken_line():
    """A line we can't read must not affect the ones after it."""
    csv_columns = {'eid': 0, 'effects': (1, None)}
    with pytest.raises(IndexError):
        MreIngr.parse_csv_line([], csv_columns)
    assert csv_columns == {'eid': 0, 'effects': (1, None)}

def test_read_csv(tmp_path):
    """Skip the lines we can't read and go on."""
    csv_path = GPath(tmp_path / 'test_Prices.csv')
    with csv_path.open_bom('w') as out:
        out.write('Mod Name,ObjectIndex,Value,Editor Id,Name,Type\n'
                  'a.esp,0x000801\n' # cut
                  'a.esp,0x000802,2,eid2,name2,XXXX\n' # unknown record type
                  'a.esp,0x000803,3,eid3,name3,MISC\n')
    parser = ItemPrices()
    parser.read_csv(csv_path)
    assert {**parser.id_stored_data} == {
        b'MISC': {FormId.from_tuple((FName('a.esp'), 0x803)): {
            'value': 3, 'eid': 'eid3', 'full': 'name3'}}}

def _read_lines(parser, tmp_path, *csv_lines):
    csv_path = GPath(tmp_path / 'test.csv')
    with csv_path.open_bom('w') as out:
        out.write('\n'.join(csv_lines))
    parser.read_csv(csv_path)
    return [(sig, fid.object_dex, val) for sig, d in
            parser.id_stored_data.items() for fid, val in d.items()]

def test_relations_without_values(tmp_path):
    """The FO4 files of 311 to 315 - don't read the missing values as 0."""
    assert _read_lines(FactionRelations(), tmp_path,
        'a,a.esp,0x000801,b,a.esp,0x000802,') == []

def test_factions_of_other_types(tmp_path):
    """One line with a type we have no factions for is not for the rest."""
    fid_dex = [(sig, dex) for sig, dex, _val in _read_lines(
        ActorFactions(), tmp_path, *(
            f'{s},a,a.esp,0x00080{i},b,a.esp,0x000810,1' for i, s in
            enumerate(('XXXX', '', 'MISC', 'NPC_'))))]
    assert fid_dex == [(b'NPC_', 0x803)]

def test_names_with_notes(tmp_path):
    """Look for the name in its column, there may be others after it."""
    assert [val['full'] for *_id, val in _read_lines(FullNames(), tmp_path,
        'MISC,a.esp,0x000801,a,None,checked', # was deleting this name
        'MISC,a.esp,0x000802,b,Plate,none')] == ['Plate']

def test_unreadable_numbers():
    """None means that the subrecord is missing - only for the None we write,
    we would delete those that have a number we can't read."""
    for att in ('enchantment_charge', 'projPerShot', 'weight'):
        assert attr_csv_struct[att][0]('None') is None
    for att in ('enchantment_charge', 'projPerShot'):
        assert attr_csv_struct[att][0]('7.0') == 0
    with pytest.raises(ValueError):
        attr_csv_struct['weight'][0]('1.234,5')

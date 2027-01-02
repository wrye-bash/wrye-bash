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
"""Tests for the ini_files module - WIP."""
import codecs
import os

import pytest

from .. import bosh
from ..bolt import FNDict
from ..game.starfield import SteamStarfieldGameInfo
from ..games_lo import _mk_ini
from ..ini_files import GameIni, IniFileInfo, OBSEIniFile, \
    get_ini_type_and_encoding
from ..paths import FName, GPath

def test_parse_ini_line():
    res = IniFileInfo.parse_ini_line('key=value')
    assert res == ('key=value', 'key', 'value', None, False)
    res = IniFileInfo.parse_ini_line('key=')
    assert res == ('key=', 'key', '', None, False)
    res = IniFileInfo.parse_ini_line(';-key=value')
    assert res == ('key=value', 'key', 'value', None, True)
    res = IniFileInfo.parse_ini_line('  key   =   value    ')
    assert res == ('key   =   value', 'key', 'value', None, False)
    res = IniFileInfo.parse_ini_line('   key     =    ')
    assert res == ('key     =', 'key', '', None, False) # value is stripped!
    res = IniFileInfo.parse_ini_line(';-   key  =   value')
    assert res == ('key  =   value', 'key', 'value', None, True)
    res = IniFileInfo.parse_ini_line(';-key  =   value')
    assert res == ('key  =   value', 'key', 'value', None, True)
    res = IniFileInfo.parse_ini_line('  [    section  ]  ')
    assert res == ('[    section  ]', None, None, 'section', False)
    res = OBSEIniFile.parse_ini_line('  [    section  ]  ')
    assert res == ('', None, None, None, False) # failed
    res = OBSEIniFile.parse_ini_line('  set setting to value   ')
    assert res == ('set setting to value', 'setting', 'value', ']set[', False)
    res = OBSEIniFile.parse_ini_line('  setGS setting value   ')
    assert res == ('setGS setting value', 'setting', 'value', ']setGS[', False)

def _game_ini(ini_dir, *, edit_custom=False, **ini_contents):
    """Write the INIs in ini_contents (name -> str or raw bytes content) to
    ini_dir and return the GameIni we edit: main.ini, with custom.ini as its
    Custom INI - or, if edit_custom, custom.ini, overriding main.ini, as for
    Starfield."""
    ini_dir.mkdir()
    for ini_name, content in ini_contents.items():
        if isinstance(content, str):
            content = content.encode('cp1252')
        (ini_dir / f'{ini_name}.ini').write_bytes(content)
    def _ini(ini_name, **kwargs):
        return GameIni(GPath(os.fspath(ini_dir / f'{ini_name}.ini')),
                       'cp1252', **kwargs)
    if edit_custom:
        return _ini('custom', base_ini=_ini('main'))
    return _ini('main', custom_ini=_ini('custom'))

def test_game_ini_language(tmp_path):
    """The Custom INI overrides the main INI - neither has to exist."""
    def _lang(case_dir, **ini_contents):
        return _game_ini(tmp_path / case_dir, **ini_contents).get_ini_language(
            SteamStarfieldGameInfo)
    assert _lang('none') == 'en' # the default
    assert _lang('main', main='[General]\nsLanguage=es\n') == 'es'
    assert _lang('custom', main='[General]\nsLanguage=es\n',
                 custom='[General]\nsLanguage=de\n') == 'de'
    # Starfield - we edit its Custom INI, overriding its default INI
    assert _lang('sf', edit_custom=True,
                 main='[General]\nsLanguage=es\n') == 'es'
    assert _lang('sf_custom', edit_custom=True,
                 main='[General]\nsLanguage=es\n',
                 custom='[General]\nsLanguage=de\n') == 'de'

def test_get_game_ini(monkeypatch, tmp_path):
    """Wizards may not match the case of the game INI's name."""
    main_ini = _game_ini(tmp_path / 'inis')
    monkeypatch.setattr(bosh, 'gameInis', [main_ini])
    assert bosh.get_game_ini('Main.INI', is_abs=False) is main_ini
    assert bosh.get_game_ini('other.ini', is_abs=False) is None
    assert bosh.get_game_ini(main_ini.abs_path) is main_ini

@pytest.mark.parametrize('encoding, comment, plugin', [
    ('ascii', 'Settings', 'Café.esp'), ('ascii', 'Settings', 'Weiß.esp'),
    ('cp1252', 'Réglages', 'Café.esp'), ('utf-8', 'Réglages', 'Café.esp'),
    ('utf-8-sig', 'Réglages', 'Café.esp'), ('utf-8', 'Ángel', 'Café.esp'),
    ('cp1251', 'Настройки игры', 'Замок.esp')])
def test_morrowind_ini(tmp_path, encoding, comment, plugin):
    """Morrowind does not know UTF-8 - write the active plugins in cp1252,
    unless its INI is in another ANSI encoding, and read them back."""
    ini_path = tmp_path / 'Morrowind.ini'
    ini_path.write_bytes(f'; {comment}\n[Game Files]\n'.encode(encoding))
    ini_args = ('Morrowind.ini', 'Game Files', 'GameFile%(lo_idx)s'), False
    _mk_ini(*ini_args, GPath(ini_path)).write_modfile([plugin])
    game_encoding = 'cp1251' if encoding == 'cp1251' else 'cp1252'
    assert plugin.encode(game_encoding) in ini_path.read_bytes()
    assert _mk_ini(*ini_args, GPath(ini_path)).parse_modfile()[0] == [plugin]

def test_game_ini_encodings(tmp_path):
    """Users may save game INIs as UTF-8, with a BOM even - we read their
    settings, but flag those that are not cp1252 as corrupted, and keep the
    bytes we cannot decode as they are when writing them back."""
    bom_ini = _game_ini(tmp_path / 'bom',
                        main=codecs.BOM_UTF8 + b'[General]\nsLanguage=fr\n')
    assert bom_ini.get_ini_language(SteamStarfieldGameInfo) == 'fr'
    assert not bom_ini.isCorrupted
    comment = '; Отключаем вступление'.encode('utf-8') # has an 0x81 byte
    utf8_ini = _game_ini(tmp_path / 'utf8',
                         main=b'[General]\n%s\nsLanguage=pl\n' % comment)
    assert utf8_ini.get_ini_language(SteamStarfieldGameInfo) == 'pl'
    assert utf8_ini.isCorrupted
    utf8_ini.saveSetting('General', 'sIntroSequence', '')
    assert {comment, b'sLanguage=pl', b'sIntroSequence='} <= {*map(bytes.strip,
        (tmp_path / 'utf8' / 'main.ini').read_bytes().splitlines())}
    # a cp1252 INI with a stray undefined byte
    stray_ini = _game_ini(tmp_path / 'stray',
                          main=b'[General]\n; caf\xe9 \x81\nsLanguage=it\n')
    assert stray_ini.get_ini_language(SteamStarfieldGameInfo) == 'it'

@pytest.mark.parametrize('encoding, comment', [
    ('cp1252', 'Settings'), ('cp1252', 'Réglages'), ('utf-8', 'Réglages'),
    ('utf-8-sig', 'Réglages'), ('cp1251', 'Настройки мода'),
    ('utf-8', 'Настройки мода'), ('cp1252', 'Weiß'), # chardet says MacRoman
    ('cp1251', 'Швидкість камери')]) # and MacCyrillic
def test_keep_ini_encoding(tmp_path, encoding, comment):
    """The INIs of mods come in any encoding - don't change it."""
    def _content(sname):
        return f'; {comment}\n[General]\nsName={sname}\n'
    ini_path = tmp_path / 'mod.ini'
    ini_path.write_bytes(_content('Bob').encode(encoding))
    ini_type, ini_encoding = get_ini_type_and_encoding(ini_path)
    mod_ini = ini_type(GPath(ini_path), ini_encoding)
    mod_ini.saveSettings({'General': {'sName': 'Bob’s'}})
    assert ini_path.read_text(encoding) == _content('Bob’s')
    assert mod_ini.getSetting('General', 'sName', '') == 'Bob’s'
    if encoding.startswith('cp'): # can't write this, so leave the file alone
        with pytest.raises(UnicodeEncodeError):
            mod_ini.saveSettings({'General': {'sName': '鮑勃'}})
        assert ini_path.read_text(encoding) == _content('Bob’s')

def test_unknown_ini_encoding(tmp_path):
    """chardet can't tell the encoding of some very short INIs, and of those
    that are ASCII but have a ~{ in them."""
    ini_path = tmp_path / 'tiny.ini'
    for content, val in (('[A]\nb=メニュー', ''), ('; ~{ Mod }~\n[A]\nb=1', '1')):
        ini_path.write_bytes(content.encode('cp932'))
        ini_type, ini_encoding = get_ini_type_and_encoding(ini_path)
        tiny_ini = ini_type(GPath(ini_path), ini_encoding)
        assert tiny_ini.getSetting('A', 'b', '') == val

def test_tweak_changes_encoding(tmp_path):
    """Another program may save a tweak in another encoding while we run."""
    tweak_path = tmp_path / 'tweak.ini'
    tweak_path.write_bytes(b'[A]\nb=1\n')
    tweak = bosh.INIInfo(GPath(tweak_path), 'ascii')
    assert tweak.getSetting('A', 'b', '') == '1'
    for encoding in ('utf-8', 'cp1252', 'utf-8-sig'):
        tweak_path.write_bytes('[A]\nb=Élodie\n'.encode(encoding))
        assert tweak.getSetting('A', 'b', '') == 'Élodie'

def test_sf_bsas_from_inis(tmp_path):
    """Starfield's vanilla archive lists are in its default Starfield.ini,
    StarfieldCustom.ini, which we edit, overrides them key by key."""
    game_ini = _game_ini(tmp_path / 'inis', edit_custom=True,
        main='[Archive]\nsResourceStartUpArchiveList=Starfield - '
             'Localization.ba2, BlueprintShips-Starfield - Localization.ba2'
             '\nsResourceArchiveList=Starfield - Misc.ba2, Old.ba2\n'
             'sResourceEnglishVoiceList=Starfield - Voices01.ba2\n',
        custom='[Archive]\nsResourceArchiveList=Starfield - Misc.ba2\n'
               'sResourceArchiveList2=Mod - Main.ba2\n')
    class _Bsa:
        def __init__(self, bsa_name): self.fn_key = FName(bsa_name)
    av_bsas = FNDict((b, _Bsa(b)) for b in ('Starfield - Localization.ba2',
        'BlueprintShips-Starfield - Localization.ba2', 'Starfield - Misc.ba2',
        'Old.ba2', 'Mod - Main.ba2', 'Starfield - Voices01.ba2',
        'Unlisted.ba2'))
    bsa_lo = SteamStarfieldGameInfo.Ini.get_bsas_from_inis(av_bsas,
        *game_ini.setting_inis)
    assert {str(b.fn_key): b.lo_src for b in bsa_lo} == {
        'Starfield - Localization.ba2':
            'Loaded from: main.ini (sResourceStartUpArchiveList)',
        'BlueprintShips-Starfield - Localization.ba2':
            'Loaded from: main.ini (sResourceStartUpArchiveList)',
        'Starfield - Misc.ba2':
            'Loaded from: custom.ini (sResourceArchiveList)',
        'Mod - Main.ba2': 'Loaded from: custom.ini (sResourceArchiveList2)',
        'Starfield - Voices01.ba2':
            'Loaded from: main.ini (sResourceEnglishVoiceList)'}
    # The INI-loaded BSAs are taken out of the available ones
    assert [*av_bsas] == ['Old.ba2', 'Unlisted.ba2']
    # The missing strings check looks in the Localization BA2s first
    sf_bsa = SteamStarfieldGameInfo.Bsa
    hi_to_lo = sorted(bsa_lo, key=lambda b: sf_bsa.heuristic_sort_key(b,
                                                                      bsa_lo))
    assert {str(b.fn_key) for b in hi_to_lo[:2]} == {
        'Starfield - Localization.ba2',
        'BlueprintShips-Starfield - Localization.ba2'}

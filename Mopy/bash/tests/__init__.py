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
"""Sets up the necessary environment to run Wrye Bash tests. This whole file is
quite hacky, but running tests for WB is going to be a bit hacky no matter
what."""
import locale
import os
import sys
import tomllib
import traceback

import wx as _wx

# set in _emulate_startup used in set_game - we need to init translations
# before importing
bush = None

class FailedTest(Exception):
    """Misc exception for when a test should fail for meta reasons."""

_meta_cache = {}
def get_meta_value(base_file_path, meta_key):
    """Returns the value corresponding to the given meta key from the meta file
    for the specified file. Gives helpful error messages if the file is
    missing, malformed, is missing the specified key, etc."""
    base_file_path = f'{base_file_path}' # To support paths.Path as well
    meta_file = f'{base_file_path}.meta'
    try:
        parsed_meta = _meta_cache[base_file_path]
    except KeyError:
        try:
            with open(meta_file, 'rb') as ins:
                parsed_meta = _meta_cache[base_file_path] = tomllib.load(ins)
        except FileNotFoundError:
            raise FailedTest(f'{base_file_path} is missing a .meta file.')
        except tomllib.TOMLDecodeError:
            traceback.print_exc()
            raise FailedTest(f'{meta_file} has malformed TOML syntax. Check '
                f'the log for a traceback pointing to the problem.')
    try:
        return parsed_meta[meta_key]
    except KeyError:
        raise FailedTest(f"{meta_file} is missing the key '{meta_key}'")

def iter_games(resource_subfolder, *, add_path=False):
    """Yields all games for which resources from the specified subfolder are
    available."""
    full_subfolder = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  'test_resources', resource_subfolder)
    for game_folder in os.listdir(full_subfolder):
        # Don't return README.md as a game
        if os.path.isdir(fp := os.path.join(full_subfolder, game_folder)):
            yield (game_folder, fp) if add_path else game_folder

def iter_resources(resource_subfolder, filter_by_game=frozenset()):
    """Yields all resources in the specified test_resources subfolder. Note
    that absolute paths are returned, as the intended use case of this method
    is for testing AFile-based classes.

    :param resource_subfolder: The subfolder to test_resources to iterate.
    :param filter_by_game: If nonempty, limits yielded resources to ones from
        that game's subfolder only."""
    for game_folder, fp in iter_games(resource_subfolder, add_path=True):
        if not filter_by_game or game_folder in filter_by_game:
            for resource_file in os.listdir(fp):
                yield os.path.join(fp, resource_file)

# Here be hacks ---------------------------------------------------------------
# Maps the resource subfolder game names back to unique_display_names
resource_to_unique_display_name = {
    'enderal': 'Enderal (Steam)',
    'enderalse': 'Enderal Special Edition (Steam)',
    'fallout3': 'Fallout 3 (Steam)',
    'fallout4': 'Fallout 4 (Steam)',
    'fallout4vr': 'Fallout 4 VR (Steam)',
    'falloutnv': 'Fallout New Vegas (Steam)',
    'morrowind': 'Morrowind (Steam)',
    'oblivion': 'Oblivion (Steam)',
    'skyrim': 'Skyrim (Steam)',
    'skyrimse': 'Skyrim Special Edition (Steam)',
    'skyrimvr': 'Skyrim VR (Steam)',
}
# Cache for created and initialized GameInfos
_game_cache = {}
def set_game(gm_unique_display_name):
    """Hotswitches bush.game to the game with the specified resource subfolder
    name."""
    # noinspection PyProtectedMember
    try:
        bush.game = _game_cache[gm_unique_display_name]
    except KeyError:
        bush.game = new_game = bush._allGames[gm_unique_display_name]('')
        new_game.init()
        _game_cache[gm_unique_display_name] = new_game

_wx_app = None

class _BaseApp(_wx.App):
    """Copy paste from bash.py"""
    def MainLoop(self, restore_stdio=True):
        """Not sure what RestoreStdio does so I omit the call in game
        selection dialog.""" # TODO: check standalone also
        rv = _wx.PyApp.MainLoop(self)
        if restore_stdio: self.RestoreStdio()
        return rv

    def InitLocale(self):
        if sys.platform.startswith('win') and sys.version_info > (3,8):
            locale.setlocale(locale.LC_CTYPE, 'C')

def _emulate_startup():
    """Emulates a normal Wrye Bash startup, but without launching basher
    etc."""
    global _wx_app, bush
    _wx_app = _BaseApp()
    # wx shows pending warnings in a modal dialog at exit - hangs if headless
    _wx.Log.SetActiveTarget(_wx.LogStderr())
    # bush needs _() to be available, so need to do to install NullTranslations
    from .. import localize
    from .. import bass, bush, paths
    # for Skyrim VR's ESL dll check - absolute, as in WB, but need not exist
    bass.dirs['mods'] = paths.GPath(__file__).head.join('mods')
    # noinspection PyProtectedMember
    bush._supportedGames()
    from ..game.patch_game import PatchGame
    # Filter out the abstract classes (they have unique_display_name == '')
    all_unique_dns = sorted(game_class.unique_display_name
                            for game_class in PatchGame.supported_games()
                            if game_class.unique_display_name)
    for gm_unique_display_name in all_unique_dns:
        if gm_unique_display_name != 'Oblivion (Steam)':
            set_game(gm_unique_display_name)
    else: # pick Oblivion as the most fully supported
        set_game('Oblivion (Steam)')

_emulate_startup()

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
"""The env module encapsulates OS-specific classes and methods. This is the
central import point, always import directly from here to get the right
implementations for the current OS."""
from __future__ import annotations

import platform
from collections.abc import Iterable, Callable
from typing import Any

# First import the shared API
from .common import *
from .common import file_operation as _default_file_operation
from ..bolt import deprint
from ..exception import CancelError, NonExistentDriveError
from ..paths import Path, empty_path
from ..wbtemp import cleanup_temp_dir, new_temp_dir

_TShellWindow = '_AComponent | _Window | None'
_ConfirmationPrompt = Callable[[Any, str, str], bool] | None

# Then check which OS we are running on and import *only* from there
match platform.system():
    case 'Windows': from .windows import *
    case 'Linux': from .linux import *
    case 'Darwin': from .linux import * # let's not have a separate file yet
    case _: raise ImportError(f'Wrye Bash does not support '
                              f'{platform.system()} yet')

# Game store management is environment specific -------------------------------
def _get_ws_game_paths(*args, skip_ws_games, **kwargs):
    return [] if skip_ws_games else get_ws_game_paths(*args, **kwargs)

_GAME_STORES = {
        ' 1. Steam:': (get_steam_game_paths,
            'The following supported games were found via Steam:',
            'No supported games were found via Steam.'),
        ' 2. GOG (via Windows Registry):': (get_gog_game_paths,
            'The following supported games were found via GOG:',
            'No supported games were found via GOG.'),
        ' 3. Disc Versions (via Windows Registry):': (get_disc_game_paths,
            'The following disc versions of supported games were found:',
            'No disc versions of supported games were found.'),
        ' 4. Windows Store (Legacy):': (get_legacy_ws_game_paths,
            'The following supported games with modding enabled were found '
            'via the legacy Windows Store:',
            'No supported games with modding enabled were found via the legacy '
            'Windows Store.'),
        ' 5. Windows Store:': (_get_ws_game_paths,
            'The following supported games were found via the Windows Store:',
            'No supported games were found via the Windows Store.'),
        ' 6. Epic Games Store:': (get_egs_game_paths,
            'The following supported games were found via the Epic Games Store:',
            'No supported games were found via the Epic Games Store.'),
}

# _GAME_STORES clients - keep them dumb
def store_msgs(skip_ws_games):
    res = {k: [f, nf] for k, (_func, f, nf) in _GAME_STORES.items()}
    if skip_ws_games:
        res[' 5. Windows Store:'][1] = 'Windows Store game detection was ' \
                                       'disabled via bash.ini.'
    return res

def get_game_paths_from_stores(game_types, game_stores, **kwargs):
    for gt_display_name, game_type in game_types.items():
        for game_st, (get_paths, _found, _not_found) in _GAME_STORES.items():
            if game_store_paths := get_paths(game_type,
                    game_stores=game_stores, **kwargs):
                game_stores[game_st][gt_display_name] = game_store_paths

def _resolve(parent: _TShellWindow):
    """Resolve a parent window to a wx.Window for ifileoperation"""
    try:
        return parent._resolve(parent) # type: ignore
    except AttributeError:
        return parent   # type: ignore

# Higher level APIs using imported OS-specific ones ---------------------------
def to_os_path(questionable_path: Path) -> Path | None:
    """Convenience method for converting a path of unknown origin to a path
    compatible with this OS/FS. See canonize_ci_path and convert_separators
    for more information."""
    return canonize_ci_path(convert_separators(questionable_path.s))

def shellDelete(files: Iterable[Path], parent: _TShellWindow = None, *,
                ask_confirm: _ConfirmationPrompt=None, recycle=False,
                __shell=True):
    operate = file_operation if __shell else _default_file_operation
    srcs_dsts = dict.fromkeys(files, empty_path)
    try:
        return operate(FileOperationType.DELETE, srcs_dsts, allow_undo=recycle,
            ask_confirm=ask_confirm, silent=False, parent=_resolve(parent))
    except CancelError:
        if ask_confirm:
            # The user selected to cancel the operation, so don't raise the
            # error
            return None
        raise

def shellDeletePass(node: Path, parent: _TShellWindow = None, *, __shell=True):
    """Delete tmp dirs/files - ignore errors (but log them)."""
    if node.exists():
        try: shellDelete([node], parent, __shell=__shell)
        except OSError: deprint(f'Error deleting {node}:', traceback=True)

def shellMove(sources_dests: dict[Path, Path | Iterable[Path]],
        parent: _TShellWindow = None, *, ask_confirm: _ConfirmationPrompt=None,
        allow_undo=False, auto_rename=False, silent=False, __shell=True):
    operate = file_operation if __shell else _default_file_operation
    return operate(FileOperationType.MOVE, sources_dests,
        parent=_resolve(parent), ask_confirm=ask_confirm, allow_undo=allow_undo,
        rename_on_collision=auto_rename, silent=silent)

def shellCopy(sources_dests: dict[Path, Path | Iterable[Path]],
        parent: _TShellWindow = None, *, ask_confirm: _ConfirmationPrompt=None,
        allow_undo=False, auto_rename=False, __shell=True):
    operate = file_operation if __shell else _default_file_operation
    return operate(FileOperationType.COPY, sources_dests,
        allow_undo=allow_undo, ask_confirm=ask_confirm,
        rename_on_collision=auto_rename, silent=False, parent=_resolve(parent))

def shellMakeDirs(dirs: Iterable[Path], parent: _TShellWindow = None):
    if not dirs: return
    #--Skip dirs that already exist
    dirs = [x for x in dirs if not x.exists()]
    #--Check for dirs that are impossible to create (the drive they are
    #  supposed to be on doesn't exist)
    errorPaths = [d for d in dirs if not drive_exists(d)]
    if errorPaths:
        raise NonExistentDriveError(errorPaths)
    if os_name == 'posix':
        return # drive_exists creates the directories on posix
    #--Checks complete, start working
    move_dirs: dict[Path, Path] = {}
    tempDirs: list[Path] = []
    try:
        for folder in dirs:
            # Attempt creating the directory via normal methods, only fall back
            # to shellMove if UAC or something else stopped it
            try:
                folder.makedirs()
            except: ##: tighten
                # Failed, try the UAC workaround
                tmpDir = new_temp_dir(bolt_path=True)
                tempDirs.append(tmpDir)
                toMake = []
                while not folder.exists() and folder != folder.head:
                    # Need to test against dir == dir.head to prevent
                    # infinite recursion if the final bit doesn't exist
                    toMake.append(folder.tail)
                    folder = folder.head
                if not toMake:
                    continue
                toMake.reverse()
                move_dirs[toMake[0]] = folder.join(toMake[0])
                tmpDir.join(*toMake).makedirs()
        if move_dirs:
            # fromDirs will only get filled if folder.makedirs() failed
            shellMove(move_dirs, parent=parent)
    finally:
        for tmpDir in tempDirs:
            cleanup_temp_dir(tmpDir)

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
"""Common code used by all platforms, as well as shared helper code used
internally by various platforms. Helper methods and classes must be prefixed
with an underscore so they don't get exposed to the rest of the codebase."""

from __future__ import annotations

__all__ = ['FileOperationType', 'copy_or_reflink2', 'copy_to',
           'file_operation', 'get_egs_game_paths',
           'get_game_version_fallback', 'get_legacy_ws_game_paths',
           'is_case_sensitive', 'move_to', 'os_name', 'popen_common',
           'set_cwd', 'startupinfo']

import datetime
import errno
import functools
import json
import os
import shutil
import stat
import subprocess
import uuid
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path as PPath ##: To be obsoleted when we refactor Path
from typing import TypeVar, Any

from .. import bass # for _AppLauncher.find_launcher
from ..bolt import deprint
from ..exception import StateError
from ..paths import GPath as _GPath, Path as _Path, decoder, undefinedPath

os_name = os.name ##:(600) usages belong to env
startupinfo = subprocess.STARTUPINFO( # hide the windows of commands we run
    dwFlags=subprocess.STARTF_USESHOWWINDOW) if os_name == 'nt' else None

try:
    from send2trash import send2trash, TrashPermissionError
except ImportError:
    # Don't log on Windows, we use IFileOperation there
    if os_name != 'nt':
        deprint('send2trash missing, recycling will not be possible')
    send2trash = TrashPermissionError = None

try:
    import vdf
except ImportError:
    vdf = None # We will raise an error on boot in bash._import_deps

# Copies - linux.py overrides them with reflinking ones if it can -------------
_copy_or_reflink = shutil.copyfile
copy_or_reflink2 = shutil.copy2

# Internals ===================================================================
_StrPath = TypeVar('_StrPath', str, os.PathLike[str], covariant=True)

@functools.cache
def _find_legendary_games():
    """Reads the manifests from the third-party Legendary launcher to find all
    games installed via the Epic Games Store."""
    found_lgd_games = {}
    # Look at the XDG location first (Linux only, won't be defined on all Linux
    # systems and obviously not on Windows)
    user_config_path = os.getenv('XDG_CONFIG_HOME')
    if not user_config_path:
        # Use the fallback location (which exists on Windows as well, and so is
        # the only location used there)
        user_config_path = os.path.join(os.path.expanduser('~'), '.config')
    lgd_installed_path = os.path.join(user_config_path, 'legendary',
        'installed.json')
    try:
        with open(lgd_installed_path, 'r', encoding='utf-8') as ins:
            lgd_installed_data = json.load(ins)
        for lgd_game in lgd_installed_data.values():
            found_lgd_games[lgd_game['app_name']] = _GPath(
                lgd_game['install_path'])
    except FileNotFoundError:
        pass # Legendary is not installed or no games are installed
    except (json.JSONDecodeError, KeyError):
        deprint('Failed to parse Legendary manifest file', traceback=True)
    return found_lgd_games

##: This typing assumes a VDF root node is always a dict, is that correct?
@functools.cache
def _parse_vdf(vdf_path: _StrPath, *, vdf_root: str) -> dict | None:
    """Parse the specified KeyValues file (.vdf or .acf extension, so generally
    just called 'VDF') and return its root node."""
    try:
        with open(vdf_path, 'rb') as ins:
            # Checked all the VDFs shipped by Steam. Some are ASCII, some are
            # UTF-8, some are UTF-8 with BOM and some are binary data. Let's go
            # with this for now and hope this file will never be binary
            vdf_data = decoder(ins.read())
    except OSError:
        # Be silent about this, often just means someone transferred a Steam
        # library to another location/computer and some games haven't been
        # reinstalled yet
        return None
    except UnicodeError:
        deprint(f'Failed to parse {vdf_path}: failed to determine its '
                f'encoding', traceback=True)
        return None
    try:
        # Do this in its own try because vdf does not use a custom error type -
        # don't want to accidentally catch a SyntaxError from decoder(), for
        # example
        parsed_vdf = vdf.loads(vdf_data)
    except SyntaxError:
        deprint(f'Failed to parse {vdf_path}: file has invalid syntax',
            traceback=True)
        return None
    vdf_root = parsed_vdf.get(vdf_root)
    if vdf_root is None:
        deprint(f"Failed to parse {vdf_path}: expected root node "
                f"'{vdf_root}', but got '{next(iter(parsed_vdf))}' "
                f"instead", traceback=True)
        return None
    return vdf_root

def _parse_version_string(full_ver):
    # xSE uses commas in its version fields, so use this 'heuristic'
    split_on = ',' if ',' in full_ver else '.'
    try:
        return tuple([int(part) for part in full_ver.split(split_on)])
    except ValueError:
        return 0, 0, 0, 0

@functools.cache
def _get_steam_manifests(steam_path: _StrPath) -> dict[int, str]:
    """Read the libraryfolders.vdf file used by Steam for storing the Steam
    library folder locations and return the installed app IDs along with the
    paths at which the corresponding manifests are stored."""
    lf_vdf_path = os.path.join(steam_path, 'config', 'libraryfolders.vdf')
    lf_dict = _parse_vdf(lf_vdf_path, vdf_root='libraryfolders')
    if lf_dict is None:
        return {}
    steam_manifests = {}
    for library_folder_info in lf_dict.values():
        if not (library_folder_info and isinstance(library_folder_info, dict)):
            continue
        lf_path = library_folder_info.get('path')
        if not lf_path or not isinstance(lf_path, str): continue
        lf_apps = library_folder_info.get('apps')
        if not lf_apps or not isinstance(lf_apps, dict): continue
        for steam_game_id in lf_apps.keys():
            try:
                steam_manifests[int(steam_game_id)] = os.path.join(lf_path,
                    'steamapps', f'appmanifest_{steam_game_id}.acf')
            except ValueError:
                continue
    return steam_manifests

def _parse_steam_manifests(submod, steam_path: _StrPath | None):
    """Parse the Steam game manifests (appmanifest_*.acf files) for this game
    to determine the paths (if any) this game has been installed at via
    Steam."""
    if not (wanted_game_ids := submod.St.steam_ids) or steam_path is None:
        return []
    steam_manifests = _get_steam_manifests(steam_path)
    steam_paths = []
    for wanted_game_id in wanted_game_ids:
        wanted_manifest_path = steam_manifests.get(wanted_game_id)
        if not wanted_manifest_path: continue
        wanted_game_dict = _parse_vdf(wanted_manifest_path,
            vdf_root='AppState')
        if not wanted_game_dict: continue
        wanted_game_dir = wanted_game_dict.get('installdir')
        if not wanted_game_dir: continue
        steam_paths.append(os.path.join(os.path.dirname(wanted_manifest_path),
            'common', wanted_game_dir))
    return steam_paths

# Windows store dataclasses
@dataclass(slots=True)
class _LegacyWinAppVersionInfo:
    full_name: str
    install_location: _Path
    mutable_location: _Path
    # NOTE: the version parsed here is from the package name or app manifest
    # which do not agree in general with the canonical "game version" found in
    # the executable.  We store it only as a fallback in case the Windows Store
    # changes (again) to where we cannot parse the EXE for the real version.
    _version: str | tuple
    install_time: datetime.datetime
    entry_point: str

@dataclass
class _LegacyWinAppInfo:
    # There are three names used for Windows Apps:
    # app name: The human readable form ex: `BethesdaSoftworks.SkyrimSE-PC`
    # win_app_name: The app name along with the publisher id
    #   ex: `BethesdaSoftworks.SkyrimSE-PC_3275kfvn8vcwc`
    # full_name: The unique app name, includes version and platform
    #   ex: `BethesdaSoftworks.TESMorrowind-PC_1.0.0.0_x86__3275kfvn8vcwc`
    legacy_publisher_name : str = ''
    publisher_id : str = ''
    win_app_name : str = ''
    versions: dict[str, _LegacyWinAppVersionInfo] = field(init=False,
                                                    default_factory=dict)

    @property
    def installed(self):
        return bool(self.versions)

    def get_installed_version(self):
        """Get the most recently installed version of the app."""
        if self.installed:
            return sorted(self.versions.values(),
                          key=lambda x: x.install_time)[-1]
        return None

    def __repr__(self): return (f'_LegacyWinAppInfo('
        f'legacy_publisher_name={self.legacy_publisher_name},'
        f'publisher_id={self.publisher_id}, win_app_name={self.win_app_name}, '
        f'versions=<{len(self.versions)} version(s)>)')

def _get_language_paths(language_dirs: list[str],
        main_location: _Path) -> list[_Path]:
    """Utility function that checks a list of language dirs for a game and, if
    that list isn't empty, joins a main location path with all those dirs and
    returns a list of all such present language paths. If the list is empty, it
    just returns a list containing the main location path."""
    if language_dirs:
        language_locations = [main_location.join(l) for l in language_dirs]
        return [p for p in language_locations if p.is_dir()]
    else:
        return [main_location]

# API - Functions =============================================================
def copy_to(src: _Path, dest: _Path | str, set_time=None):
    """Copy src to dest, making its folder if needed, and give dest the
    mtime of src, or set_time. A folder is copied with its contents, keeping
    their mtimes - set_time is for files only."""
    dest = _GPath(dest)
    if src.is_dir():
        shutil.copytree(src.s, dest.s, copy_function=copy_or_reflink2)
        return
    _retry(_copy_or_reflink, src, dest)
    dest.mtime = set_time or src.mtime

def move_to(src: _Path, dest: _Path | str, *, check_exist=True):
    """Move src to dest, making dest's folder if needed. A file replaces the
    one at dest, a folder there raises. If it fails, both stay as they were."""
    if check_exist and not src.exists():
        raise StateError(f'{src} cannot be moved because it does not exist.')
    dest = _GPath(dest)
    if dest.cs == src.cs: return
    if not src.is_dir(): _retry(_move_file, src, dest)
    elif _retry(_move_dir, src, dest): src.rmtree(safety=src.stail) # copied

def popen_common(popen_cmd, **kwargs):
    """Wrapper around subprocess.Popen with commonly needed parameters."""
    return subprocess.Popen(popen_cmd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            startupinfo=startupinfo, **kwargs)

def get_game_version_fallback(test_path, ws_info):
    """A fallback method of determining the game version for Windows Store
    games. The version returned by this method is not consistent with the
    usual executable version, so this should only be used in the event that
    a permission error prevents parsing the game file for version
    information. This may happen at a developer's whim: Bethesda's games
    originally could not be parsed, but were later updated so they could be
    parsed. Single use in bush.game_version."""
    warn_msg = _(u'Warning: %(game_file)s could not be parsed for version '
                 u'information.') % {'game_file': test_path}
    if ws_info.installed:
        deprint(f'{warn_msg} ' + _(
            'A fallback has been used, but may not be accurate.'))
        return ws_info.get_installed_version()._version
    else:
        deprint(f'{warn_msg} ' + _(
            'This is not a legacy Windows Store game, your system likely '
            'needs to be configured for file permissions. See the Wrye Bash '
            'General Readme for more information.'))
        return 0, 0, 0, 0

def get_legacy_ws_game_paths(submod, **_kwargs):
    """Check legacy Windows Store-supplied game paths for the game detection
    file(s)."""
    # Delayed import to pull in the right version, and avoid circular imports
    from . import get_legacy_ws_game_info
    app_info = get_legacy_ws_game_info(submod)
    # Select the most recently installed entry
    installed_version = app_info.get_installed_version()
    return _get_language_paths(submod.Ws.ws_language_dirs,
        installed_version.mutable_location) if installed_version else []

def get_egs_game_paths(submod, **_kwargs):
    """Check the Epic Games Store manifests to find if the specified game is
    installed via the EGS and return its install path."""
    if egs_anames := submod.Eg.egs_app_names:
        # Delayed import to pull in the right version
        from . import find_egs_games
        egs_games = find_egs_games()
        for egs_an in egs_anames:
            # Use the first AppName that's present
            if egs_an in egs_games:
                return _get_language_paths(submod.Eg.egs_language_dirs,
                    egs_games[egs_an])
    return []

# API - Filesystem methods ====================================================
_T = TypeVar('T')

class FileOperationType(Enum):
    MOVE = 'MOVE'
    COPY = 'COPY'
    RENAME = 'RENAME'
    DELETE = 'DELETE'

def _retry(operation: Callable[..., _T], from_path: _Path, to_path: _Path) -> _T:
    """Helper to auto-retry an operation if it fails due to a missing
    folder, or a read-only file in its way, which Windows' shell replaces."""
    try:
        return operation(from_path, to_path)
    except OSError: # reflink may raise OSError instead of FileNotFoundError
        from . import clear_read_only # platform modules import us
        if (to_dir := to_path.shead) and not os.path.exists(to_dir):
            os.makedirs(to_dir)
        elif os.access(to_path, os.W_OK) or not clear_read_only(to_path):
            raise
        return operation(from_path, to_path)

def _copy_file(src: _Path, dst: _Path):
    """Copy a file - if that fails remove the partial copy, unless dst
    existed before."""
    existed = os.path.lexists(dst)
    if os.path.exists(dst) and os.path.samefile(src, dst):
        # say through a junction or mount - on Windows copy2 reports it in use
        raise shutil.SameFileError(f'{src} and {dst} are the same file')
    try:
        copy_or_reflink2(src, dst)
    except BaseException:
        if not existed:
            with suppress(OSError): os.remove(dst)
        raise

def _move_file(src: _Path, dst: _Path):
    """Move a file - across volumes copy it, then remove the source, or the
    copy if that fails: a failed move leaves the source where it was."""
    if os.path.islink(src) and not os.path.islink(dst) and \
            os.path.exists(dst) and os.path.samefile(src, dst):
        # the link would replace its own target
        raise shutil.SameFileError(f'{src} links to {dst}')
    try:
        os.replace(src, dst)
        # POSIX does nothing for two hard links of one file - drop the source
        # one, as Windows does
        if os.path.lexists(src) and os.path.samefile(src, dst) and \
                _other_entry(src, dst):
            os.remove(src)
        return
    except OSError as e:
        if e.errno != errno.EXDEV: raise
    if os.path.lexists(dst) and os.path.samestat(os.lstat(src),
                                                 os.lstat(dst)):
        # one file through two mounts - nothing to copy
        if _other_entry(src, dst): os.remove(src)
        return
    if os.path.islink(src) and not os.path.lexists(dst):
        return _move_link(src, dst)
    existed = os.path.lexists(dst)
    _copy_file(src, dst)
    try:
        src.remove() # on Windows clears read-only, which the copy has too
    except BaseException:
        if not existed and os.path.lexists(src):
            with suppress(OSError): dst.remove()
        raise

def _other_entry(src: _Path, dst: _Path):
    """Whether src and dst, one file, are two directory entries - not one
    reached through a symlinked folder, or under two names a case
    insensitive file system takes for one."""
    (src_dir, src_name), (dst_dir, dst_name) = map(os.path.split, (src, dst))
    return not os.path.samefile(src_dir, dst_dir) or src_name != dst_name \
        and {src_name, dst_name} <= {*os.listdir(src_dir)}

def _move_link(src: _Path, dst: _Path):
    """Move a symlink across volumes - as a link, like shutil.move."""
    os.symlink(os.readlink(src), dst)
    try:
        os.remove(src)
    except BaseException:
        if os.path.lexists(src):
            with suppress(OSError): os.remove(dst)
        raise

def _copy_dir(src: _Path, dst: _Path, symlinks=False):
    """Copy a folder that does not exist at dst - removing a partial copy."""
    existed = os.path.lexists(dst)
    try:
        shutil.copytree(src, dst, symlinks=symlinks,
                        copy_function=copy_or_reflink2)
    except FileExistsError: # dst is not ours - copytree raises Error inside
        raise
    except BaseException:
        if existed: raise
        try:
            shutil.rmtree(dst)
        except OSError: # copies keep folder permissions, e.g. r-x on POSIX
            from . import clear_read_only_tree # platform modules import us
            with suppress(OSError):
                if os.name != 'nt': # clear_read_only_tree skips dst itself
                    os.chmod(dst, stat.S_IMODE(os.stat(dst).st_mode) |
                             stat.S_IRWXU)
                clear_read_only_tree(dst)
            shutil.rmtree(dst, ignore_errors=True)
        raise

def _move_dir(src: _Path, dst: _Path) -> bool:
    """Move a folder that does not exist at dst - across volumes copy it and
    return True: removing the source is left to the caller, as the move
    went through."""
    try:
        os.rename(src, dst)
        return False
    except OSError as e:
        if e.errno != errno.EXDEV: raise
    if os.path.islink(src):
        _move_link(src, dst)
        return False
    _copy_dir(src, dst, symlinks=True)
    return True

def __copy_or_move(sources_dests: dict[_Path, _Path | Iterable[_Path]],
        rename_on_collision: bool, ask_confirm, parent,
        move: bool, done: dict | None) -> dict[str, str]:
    """Copy files using shutil. If done is passed, the pairs that went
    through are added to it as they do - it is all the caller gets if we
    raise."""
    # NOTE 1: Using stdlib methods we can't support `allow_undo`
    # NOTE 2: progress dialogs: NOT IMPLEMENTED (so `silent` is ignored)
    # TODO(241): rename_on_collision NOT IMPLEMENTED
    operation_results: dict[str, str] = {}
    if done is None: done = {}
    for src_path, to_paths in sources_dests.items():
        if isinstance(to_paths, _Path):
            to_paths = [to_paths]
        for i, to_path in enumerate(to_paths):
            # If we're moving, all but the last operation needs to be a copy
            should_move = move and i + 1 >= len(to_paths)
            from_path_s = os.fspath(src_path)
            to_path_s = os.fspath(to_path)
            if src_path.is_dir():
                # Copying a directory: check for collision
                if to_path.is_file():
                    raise NotADirectoryError(to_path_s)
                elif to_path.is_dir():
                    if should_move and os.path.samefile(src_path, to_path):
                        # its own destination, through a symlinked folder or
                        # a name a case insensitive file system takes for it
                        operation_results[from_path_s] = to_path_s
                        done[src_path] = to_path
                        continue
                    # Collision: merge contents
                    sub_items = {
                        src_path.join(sub_item): to_path.join(sub_item)
                        for sub_item in os.listdir(src_path)
                    }
                    sub_done = {}
                    sub_results = __copy_or_move(sub_items,
                        rename_on_collision, ask_confirm, parent, should_move,
                        sub_done)
                    if sub_results:
                        # At least some of the sub-items were copied
                        operation_results[from_path_s] = to_path_s
                    if len(sub_done) == len(sub_items): # all of them
                        if should_move: # remove the emptied source
                            with suppress(OSError): os.rmdir(src_path)
                        done[src_path] = to_path
                elif should_move:
                    copied = _retry(_move_dir, src_path, to_path)
                    operation_results[from_path_s] = to_path_s
                    done[src_path] = to_path
                    if copied: src_path.rmtree(safety=src_path.stail)
                else:
                    _retry(_copy_dir, src_path, to_path)
                    operation_results[from_path_s] = to_path_s
                    done[src_path] = to_path
            elif src_path.is_file():
                # Copying a file: check for collisions if the user wants
                # prompts
                if ask_confirm:
                    if to_path.is_file():
                        msg = _('Overwrite %(destination)s with '
                                '%(source)s?') % {'destination': to_path_s,
                                                  'source': from_path_s}
                        if not ask_confirm(parent, msg, _('Overwrite file?')):
                            continue
                # Perform the copy/move
                _retry(_move_file if should_move else _copy_file, src_path,
                       to_path)
                operation_results[from_path_s] = to_path_s
                done[src_path] = to_path
            else:
                raise FileNotFoundError(from_path_s)
    return operation_results

def file_operation(operation: FileOperationType,
        sources_dests: dict[_StrPath, _StrPath | Iterable[_StrPath]],
        allow_undo=True,
        ask_confirm: Callable[[Any, str, str], bool] | None = None,
        rename_on_collision=False, silent=False, parent=None, done=None
    ) -> dict[str, str]:
    """file_operation API. Performs a filesystem operation on the specified
    files.

    NOTE: This generic version is still WIP: it doesn't support all the
    optional features, and returns an empty mapping for the results.

    :param operation: One of the FileOperationType enum values, corresponding
        to a move, copy, rename, or delete operation.
    :param sources_dests: A mapping of source paths to destinations. The format
        of destinations depends on the operation:
        - For FileOperationTYpe.DELETE: destinations are ignored, they may be
          anything.
        - For FileOperationType.COPY, MOVE: destinations should be the path to
          the full destination name (not the destination containing directory).
          For COPY, the destination may be an iterable, in which case the file
          is copied to multiple targets.
        - For FileOperationType.RENAME: destinations should be file names only,
          without directories.
        Destinations may be anything supporting the os.PathLike interface: str,
        paths.Path, pathlib.Path, etc). Parent directories for moves and copies
        will be created for you, without prompting.
    :param allow_undo: If possible, preserve undo information so the operation
        can be undone. For deletions, this will attempt to use the recylce bin.
    :param ask_confirm: show custom prompts if a callback (askYes) is passed.
        The callback takes a parent window, a message, and a title, and returns
        True if the user confirms the action, False otherwise.
    :param rename_on_collision: If True, automatically renames files on a move
        or copy when collisions occur.
    :param silent: If True, do not display progress dialogs.
    :param parent: The parent window for any dialogs.
    :param done: For a copy or move, a dict the pairs that went through are
        added to as they do - all the caller gets if we raise.

    :return: A mapping of source file paths to their final new path.  For a
        deletion operation, the final path will be None.
        TODO: Implement this.
    """
    if not sources_dests: # Nothing to operate on
        return {}
    gpath_abs = lambda x: _GPath(os.path.abspath(x))
    sources_dests = {gpath_abs(k): v for k, v in sources_dests.items()}
    if operation is FileOperationType.DELETE:
        # allow_undo: use send2trash if present, otherwise we can't do anything
        #             about this with only stdlib
        # rename_on_collision: NOT IMPLEMENTED
        # silent: no real effect (no progress dialog in the implementation)
        if ask_confirm:
            message = _('Are you sure you want to permanently delete '
                        'these %(item_cnt)d items?') % {
                'item_cnt': len(sources_dests)}
            message += '\n\n' + '\n'.join([f' * {x}' for x in sources_dests])
            if not ask_confirm(parent, message, _('Delete Multiple Items')):
                return {}
        for to_delete in sources_dests:
            if not to_delete.exists(): continue
            # Check if we can even do this (send2trash may not be installed)
            if allow_undo and send2trash:
                try:
                    send2trash(to_delete.s)
                    continue
                except TrashPermissionError:
                    # This happens if we have permission to delete the file,
                    # but do not have permission to create a trash directory
                    # for it on the device it's on - fall back to regular
                    # deletion there
                    deprint(f'Permission to create trash directory denied, '
                            f'permanently deleting the file ({to_delete}) '
                            f'instead', traceback=True)
            if to_delete.is_dir() and not os.path.islink(to_delete):
                # python would attempt to call rmtree on symlinks to dirs, and
                # raise
                to_delete.rmtree(to_delete.stail)
            else:
                to_delete.remove()
        return {}
    if operation is FileOperationType.RENAME:
        # We use move for renames, so convert the new name to a full path
        srcs_dsts = {src_path: src_path.head.join(target) for src_path, target
                     in sources_dests.items()}
    else:
        srcs_dsts = {src_path: gpath_abs(target) if isinstance(target, (
            str, os.PathLike)) else {*map(gpath_abs, target)} for
                     src_path, target in sources_dests.items()}
    return __copy_or_move(srcs_dsts, rename_on_collision, ask_confirm, parent,
                          move=(operation is FileOperationType.MOVE),
                          done=done)

def is_case_sensitive(test_path):
    """Check if the specified path is case-sensitive. This creates a folder
    in test_path, so it raises if we can't write there."""
    # Not a TempDir: on Windows, before Python 3.13.13/3.14.4 mkdtemp retries
    # a PermissionError os.TMP_MAX (INT_MAX) times - hangs (CPython gh-66305).
    # Keep the names short, as the probe paths must fit in MAX_PATH: these
    # leave Data as many characters as TempDir did
    ci_test_path = PPath(test_path, f'.wbci{uuid.uuid4().hex[:5]}')
    ci_test_path.mkdir()
    try:
        (ci_test_path / 'ci').touch()
        (ci_test_path / 'CI').touch()
        return len(list(ci_test_path.iterdir())) == 2
    finally:
        try:
            shutil.rmtree(ci_test_path)
        except OSError:
            deprint(f'Failed to remove {ci_test_path}', traceback=True)

# App launchers ---------------------------------------------------------------
def set_cwd(func):
    """Function decorator to switch current working dir - to the launcher's
    start_in, else to the folder of the launched file."""
    @functools.wraps(func)
    def _switch_dir(self, exe_path: _Path, *args):
        cwd = os.getcwd()
        os.chdir((self.start_in or exe_path.head).s)
        try:
            return func(self, exe_path, *args)
        finally:
            os.chdir(cwd)
    return _switch_dir

class _AppLauncher:
    """Info on launching an App - currently windows/linux only."""
    # the initial path to the app launcher (checked for existence on
    # initialization)
    app_path: _Path
    exe_args: tuple # cli for the application
    _display_launcher: bool # whether to display the launcher
    start_in: _Path | None = None # the working dir the user picked, if any

    def __init__(self, launcher_path: _Path, cli_args=(),
                 display_launcher=True, *args):
        super().__init__(*args)
        self.app_path = launcher_path
        self._display_launcher = display_launcher
        self.exe_args = cli_args

    def allow_create(self): # if self.app_path doesn't exist this must be False
        return self._display_launcher

    @classmethod
    def find_launcher(cls, app_exe, *, root_dirs: tuple | str = tuple(
            map(_GPath, (r'C:\Program Files', r'C:\Program Files (x86)'))),
            subfolders=()):
        """Check a list of paths to locate the app launcher - syscalls, so
        avoid.
        :param app_exe: the (currently exe) app launcher
        :param root_dirs: the root directories of the exe path
        :param subfolders: subdirs of root_dirs where app is located
        :return: a path to the exe and whether it exists."""
        if app_exe is None:
            return undefinedPath, False
        if isinstance(root_dirs, str):
            # a key to bass dirs done this way to be able to define launchers
            # before bass.dirs is initialized
            root_dirs = [bass.dirs[root_dirs]]
        elif isinstance(root_dirs, _Path):
            root_dirs = [root_dirs]
        if isinstance(subfolders, str):
            subfolders = [(subfolders,)]
        elif isinstance(subfolders, tuple):
            subfolders = [subfolders]
        launcher = _GPath(app_exe)
        for rt in root_dirs:
            for subs in subfolders:
                if (launcher := rt.join(*subs, app_exe)).exists():
                    return launcher, True
        # the last one tested, should not matter because it does not exist
        return launcher, False

    def launch_app(self, exe_path, exe_args):
        raise NotImplementedError

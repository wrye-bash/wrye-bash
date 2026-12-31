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
"""Encapsulates Windows-specific classes and methods."""

from __future__ import annotations

import ctypes
import datetime
import functools
import json
import os
import shlex
import shutil
import stat
import sys
import webbrowser
import winreg
from collections.abc import Iterable
from contextlib import suppress
from ctypes import byref, c_ulong, windll
from itertools import chain
from subprocess import CREATE_DEFAULT_ERROR_MODE, Popen, list2cmdline

try:
    from lxml import etree # lxml is optional
except ImportError:
    from xml.etree import ElementTree as etree

import win32api
import win32com.client as win32client
import win32gui
from win32com.shell import shell, shellcon
from win32con import FILE_ATTRIBUTE_HIDDEN

from .common import _find_legendary_games, _get_language_paths, \
    _LegacyWinAppInfo, _LegacyWinAppVersionInfo, _parse_steam_manifests, \
    _AppLauncher, set_cwd, _parse_version_string
from .common import file_operation as _default_file_operation
from ._known_folders import _FOLDERID, _get_known_path
try: # re-exported - None if there is no TaskDialogIndirect (before Vista)
    from ._task_dialog import TaskDialog
except AttributeError:
    TaskDialog = None
# some hiding as pycharm is confused in __init__.py by the import *
from ..bolt import top_level_files
from ..paths import GPath as _GPath, GPath_no_norm as _GPath_no_norm, \
    Path as _Path, undefinedPath
from ..bolt import deprint as _deprint
from ..bolt import unpack_int as _unpack_int
from ..exception import CancelError, SkipError

# File operations -------------------------------------------------------------
try:
    # Need to guard this import, since we get imported *before* the startup
    # code check for required dependencies, and we want the nice error messages
    # to be shown instead of an ImportError
    import ifileoperation
    from ifileoperation import FileOperationFlags, FileOperator
except ImportError: # We'll raise an error in bash.py
    ifileoperation = FileOperator = FileOperationFlags = None
from .common import FileOperationType, _StrPath

# The sink gets a success code for an item that went through and the new
# item: COPYENGINE_S_DONT_PROCESS_CHILDREN if the engine did it in one go.
# A folder it goes into item by item it reports before the items
_IN_ONE_GO = 0x00270008 # COPYENGINE_S_DONT_PROCESS_CHILDREN
# COPYENGINE_S_USER_IGNORED (Skip), COPYENGINE_S_PENDING
_NOT_DONE = {0x00270005, 0x0027000B}
_FAILED = 0x80000000 # the severity bit of an HRESULT, signed or not

def _record_done(fo, done):
    """Add the items that went through to done, as fo's progress sink is told
    - ifileoperation's own sink ignores the result of each item, and only
    hands its map over when the whole operation succeeds. Return the folders
    moved item by item: they went through if their source is gone after."""
    by_item = {}
    def wrap(post, moved):
        def post_item(flags, source, dest_dir, new_name, result):
            post(flags, source, dest_dir, new_name, result)
            if not new_name or result & _FAILED or result in _NOT_DONE:
                return
            if result == _IN_ONE_GO or not os.path.isdir(new_name):
                done[_GPath(source)] = _GPath(new_name)
            elif moved: # a folder copied item by item never counts
                by_item[_GPath(source)] = _GPath(new_name)
        return post_item
    fo.sink.post_move_item = wrap(fo.sink.post_move_item, True)
    fo.sink.post_copy_item = wrap(fo.sink.post_copy_item, False)
    return by_item

def file_operation(operation: FileOperationType,
        sources_dests: dict[_StrPath, _StrPath | Iterable[_StrPath]],
        allow_undo=True, ask_confirm=None, rename_on_collision=False,
        silent=False, parent=None, done=None) -> dict[str, str]:
    """file_operation API. Performs a filesystem operation on the specified
    files using the Windows API.

    :param operation: One of the FileOperationType enum values, corresponding
        to a move, copy, rename, or delete operation.
    :param sources_dests: A mapping of source paths to destinations. The format
        of destinations depends on the operation:
        - For FileOperationTYpe.DELETE: destinations are ignored, they may be
          anything.
        - For FileOperationType.COPY, MOVE: destinations should be the path
          to the full destination name (not the destination containing
          directory). The destination may be an iterable, in which case the
          file is copied to multiple targets (with the last copy being a move,
          for MOVE).
        - For FileOperationType.RENAME: destinations should be file names only,
          without directories.
        Destinations may be anythin supporting the os.PathLike interface: str,
        paths.Path, pathlib.Path, etc).
    :param allow_undo: If possible, preserve undo information so the operation
        can be undone. Deletions recycle; the OS may ask about what can't be.
    :param ask_confirm: If False, responds to any OS dialog boxes with "Yes to
        All". Was always True (or askYes) so made it dumb till we decide what
        to do - note `silent` is unused in common.file_operation
    :param rename_on_collision: If True, automatically renames files on a move
        or copy when collisions occcur.
    :param silent: If True, do not display progress dialogs.
    :param parent: The parent of the question whether to delete. Windows shows
        its other dialogs (file in use, access denied, replace) without one.
    :param done: For a copy or move, a dict the pairs that went through are
        added to as they do - all the caller gets if we raise.

    :return: A mapping of source file paths to their final new path.  For a
        deletion operation, the final path will be None."""
    # Options for the file operation
    op_flgs = FileOperationFlags.NO_CONFIRM_MKDIR
    if allow_undo: # ifileoperation's WANTNUKEWARNING is FOF_NORECURSION
        op_flgs |= FileOperator.UNDO_FLAGS | shellcon.FOF_WANTNUKEWARNING
    if silent: op_flgs |= FileOperator.FULL_SILENT_FLAGS # sets NO_CONFIMATION
    elif not ask_confirm: op_flgs |= FileOperationFlags.NO_CONFIMATION
    if rename_on_collision: op_flgs |= FileOperationFlags.RENAMEONCOLLISION
    if on_wine(): # it only implements the move, and creates no folders there
        if operation is FileOperationType.DELETE and allow_undo:
            # WINE's SHFileOperation recycles to its trash (send2trash
            # uses IFileOperation) but stops at a missing file - the FOF_
            # flags are the low word of ours
            if srcs := [*filter(os.path.exists, sources_dests)]:
                hwnd = 0 if parent is None else parent.GetHandle()
                res, aborted = shell.SHFileOperation((hwnd, shellcon.FO_DELETE,
                    '\0'.join(map(os.fspath, srcs)), None, op_flgs & 0xFFFF))
                if aborted: raise SkipError()
                if res: raise ctypes.WinError(res)
            return {}
        return _default_file_operation(operation, sources_dests, allow_undo,
            ask_confirm, rename_on_collision, silent, parent, done)
    # Only this question needs the parent, else Windows just activates it
    asks_to_delete = ask_confirm and operation is FileOperationType.DELETE
    try:
        with FileOperator(parent if asks_to_delete else None, op_flgs) as fo:
            by_item = {} if done is None else _record_done(fo, done)
            # Queue the operations
            if operation == FileOperationType.DELETE:
                for source in sources_dests:
                    try:
                        fo.delete_file(source)
                    except FileNotFoundError:
                        pass
            elif operation in (FileOperationType.MOVE, FileOperationType.COPY):
                is_move = operation is FileOperationType.MOVE
                wanted_op = fo.move_file if is_move else fo.copy_file
                for source, targets in sources_dests.items():
                    if isinstance(targets, (str, os.PathLike)):
                        targets = [targets]
                    for i, target in enumerate(targets):
                        queue_it = wanted_op
                        if is_move and i + 1 < len(targets):
                            # If we're moving, all but the last operation needs
                            # to be a copy
                            queue_it = fo.copy_file
                        # Need to get destination directory, name for these
                        # operations
                        target_dir, target_name = os.path.split(target)
                        queue_it(source, target_dir, target_name)
            elif operation == FileOperationType.RENAME:
                for source, target in sources_dests.items():
                    fo.rename_file(source, os.fspath(target))
            # Do the operations - the dialogs without a parent leave our
            # windows usable, so disable them. But not if a dialog may close
            # meanwhile, as that gives the focus to another program: the
            # question whether to delete, or what the last operation showed,
            # that stays active for up to a second after it returned
            were_enabled = []
            if not asks_to_delete and win32gui.GetActiveWindow():
                win32gui.EnumThreadWindows(win32api.GetCurrentThreadId(),
                    lambda hwnd, _l: win32gui.EnableWindow(hwnd, False) or
                                     were_enabled.append(hwnd), None)
            try: fo.commit()
            finally:
                for hwnd in were_enabled: win32gui.EnableWindow(hwnd, True)
                for src, dst in by_item.items():
                    if not os.path.lexists(src): done[src] = dst
        if fo.aborted:
            raise SkipError()
    except ifileoperation.errors.UserCancelledError as e:
        # Convert to our own exception type
        raise CancelError() from e
    # Filter out deletions:
    return {
        source: target
        for source, target in fo.results.items()
        if target not in ('DELETED', 'RECYCLED')
    }

# API - Constants =============================================================
# Button constants from TaskDialog - happen to mirror wxPython's
BTN_OK                          = 5100
BTN_CANCEL                      = 5101
BTN_YES                         = 5103
BTN_NO                          = 5104
GOOD_EXITS                      = (BTN_OK, BTN_YES)

# Internals ===================================================================
def _get_default_app_icon(idex, target):
    """Return the icon Explorer shows for the type of target - the one of the
    program the user chose to open it with - as (path, index)."""
    icon_loc = ctypes.create_unicode_buffer(1024)
    if windll.shlwapi.AssocQueryStringW(0, 15, # ASSOCSTR_DEFAULTICON
            'Folder' if target.is_dir() else target.cext, None, icon_loc,
            byref(c_ulong(len(icon_loc)))):
        _deprint(f'No icon for the file type of {target}')
        return undefinedPath, idex
    icon_path, sep, icon_dex = icon_loc.value.rpartition(',')
    if not (sep and (icon_dex := icon_dex.strip()).removeprefix(
            '-').isdecimal()): # not 'path,index'
        icon_path, icon_dex = icon_loc.value, idex
    # maybe quoted or with %VARS% - '%1' is the file's own icon, none here
    icon_path = win32api.ExpandEnvironmentStrings(icon_path.strip('"'))
    if not os.path.isabs(icon_path): # a dll on the PATH, like shell32.dll
        for dir_ in os.environ['PATH'].split(';'):
            if os.path.isfile(test := os.path.join(dir_, icon_path)):
                return _GPath(test), icon_dex
    return _GPath(icon_path), icon_dex

def _query_string_field_version(file_name, version_prefix):
    """
    Retrieves the version with the specified prefix from the specified file via
    its string fields.

    :param file_name: The file from which the version should be read.
    :param version_prefix: The prefix to use. Can be either FileVersion or
    ProductVersion.
    :return: A 4-tuple of integers containing the version of the file.
    """
    # We need to ask for language and copepage first, before we can
    # query the actual version.
    l_query = u'\\VarFileInfo\\Translation'
    try:
        lang, codepage = win32api.GetFileVersionInfo(file_name, l_query)[0]
    except win32api.error:
        # File does not have a string field section
        return 0, 0, 0, 0
    ver_query = f'\\StringFileInfo\\{lang:04X}{codepage:04X}\\{version_prefix}'
    full_ver = win32api.GetFileVersionInfo(file_name, ver_query)
    return _parse_version_string(full_ver)

def _query_fixed_field_version(file_name, version_prefix):
    """
    Retrieves the version with the specified prefix from the specified file via
    its fixed fields. This is faster than using the string fields, but not all
    EXEs set them (e.g. SkyrimSE.exe).

    :param file_name: The file from which the version should be read.
    :param version_prefix: The prefix to use. Can be either FileVersion or
    ProductVersion.
    :return: A 4-tuple of integers containing the version of the file.
    """
    try:
        info = win32api.GetFileVersionInfo(file_name, u'\\')
    except win32api.error:
        # File does not have a fixed field section
        return 0, 0, 0, 0
    ms = info[f'{version_prefix}MS']
    ls = info[f'{version_prefix}LS']
    return win32api.HIWORD(ms), win32api.LOWORD(ms), win32api.HIWORD(ls), \
           win32api.LOWORD(ls)

def _datetime_from_windows_filetime(filetime):
    """Convert a Windows 64-bit FileTime to a Python datetime object."""
    ## Maybe belongs in bolt?
    # Starting time for Windows FileTime is Jan 1, 1601, midnight
    time_zero = datetime.datetime(1601, 1, 1, 0, 0, 0)
    # FileTime is stored as 100's of nanoseconds
    delta = datetime.timedelta(microseconds=filetime / 10)
    try:
        return time_zero + delta
    except OverflowError:
        # Can occur if delta is very large
        return time_zero

class _LegacyWindowsStoreFinder(object):
    _developer_ids = {
        'Bethesda': '3275kfvn8vcwc'
    }

    def __init__(self):
        self.info_cache = {} # package_name -> _LegacyWinAppInfo

    @staticmethod
    def _read_registry_string(reg_key, string_name):
        string_value, string_type = winreg.QueryValueEx(reg_key, string_name)
        if string_type == winreg.REG_SZ:
            return string_value
        else:
            return None

    @staticmethod
    def _read_registry_filetime(reg_key, filetime_name):
        filetime, value_type = winreg.QueryValueEx(reg_key, filetime_name)
        if value_type == winreg.REG_QWORD:
            return _datetime_from_windows_filetime(filetime)
        return datetime.datetime.fromtimestamp(0)

    @classmethod
    def _get_package_locations(cls, package_index):
        """Get all applicable information we wish to cache about a package."""
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                    r'SOFTWARE\Microsoft\Windows\CurrentVersion\AppModel'
                    r'\StateRepository\Cache\Package\Data') as pfn_key:
                with winreg.OpenKey(pfn_key, package_index) as index_key:
                    install_location = cls._read_registry_string(index_key,
                        u'InstalledLocation')
                    mutable_location = cls._read_registry_string(index_key,
                        u'MutableLocation')
                    return install_location, mutable_location
        except WindowsError:
            # Either on a windows version without windows apps, or the
            # specific app is not installed
            return None, None

    @staticmethod
    def _get_package_index(package_full_name):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                r'SOFTWARE\Microsoft\Windows\CurrentVersion\AppModel'
                r'\StateRepository\Cache\Package\Index'
                r'\PackageFullName') as pfn_key:
                with winreg.OpenKey(pfn_key, package_full_name) as index_key:
                    return winreg.EnumKey(index_key, 0)
        except WindowsError:
            # Windows version without apps, or not installed
            return None

    @staticmethod
    def _get_package_full_names(package_name):
        """Get all `package_full_name`s for this app."""
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,
                r'Local Settings\Software\Microsoft\Windows\CurrentVersion'
                r'\AppModel\Repository\Families') as families_key:
                with winreg.OpenKey(families_key, package_name) as family_key:
                    num_families = winreg.QueryInfoKey(family_key)[0]
                    return [winreg.EnumKey(family_key, i)
                            for i in range(num_families)]
        except WindowsError:
            # Windows version without apps, or not installed
            return []

    @classmethod
    def _get_package_install_time(cls, package_name, full_name):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,
                r'Local Settings\Software\Microsoft\Windows\CurrentVersion'
                r'\AppModel\Repository\Families') as families_key:
                with winreg.OpenKey(families_key, package_name) as p_key:
                    with winreg.OpenKey(p_key, full_name) as pfn_key:
                        return cls._read_registry_filetime(pfn_key,
                                                           u'InstallTime')
        except (WindowsError, ValueError):
            # Windows version without the app store, or not installed
            # or InstallTime value wasn't of the right type
            pass
        return datetime.datetime.fromtimestamp(0)

    @staticmethod
    def _get_package_version_from_full_name(package_full_name):
        parts = package_full_name.split(u'_')
        # Expected format is {package_name}_{version}_{platform}__{publisher_id}
        if len(parts) != 5:
            return u'0.0.0.0'
        return parts[1]

    @staticmethod
    def _get_manifest_info(mutable_location, appname):
        version = None
        entry_point = u''
        try:
            manifest = mutable_location.join(u'appxmanifest.xml')
            tree = etree.parse(manifest.s)
            root = tree.getroot()
            # AppxManifest.xml uses XML namespaces, don't try too hard to
            # extract the applicable namespace
            namespace = root.tag.split(u'}')[0].strip(u'{')
            version_template = u"{%s}Identity[@Version][@Name='%s']"
            entry_template = u'./{%s}Applications/{%s}Application[@Id]' \
                             u'[@EntryPoint][@Executable]'
            # First get the version
            identity = root.find(version_template % (namespace, appname))
            if identity is not None:
                # NOTE: `if identity` throws a FutureWarning
                version = identity.get(u'Version')
            # Next get the entry point
            entry = root.find(entry_template % (namespace, namespace))
            if entry is not None:
                entry_point = entry.get(u'Id')
        except (etree.ParseError, OSError):
            # Parsing error, or the file doesn't exist
            pass
        return version, entry_point

    def get_app_info(self, appname, publisher_name=None):
        """Public interface: returns a _LegacyWinAppInfo object with all applicable
        information about the application."""
        publisher_id = self._developer_ids.get(publisher_name)
        package_name = f'{appname}_{publisher_id}'
        try:
            return self.info_cache[package_name]
        except KeyError:
            # Not cached, look everything up
            pass
        app_info = _LegacyWinAppInfo(publisher_name, publisher_id, package_name)
        # Gather all versions of the app
        package_full_names = self._get_package_full_names(package_name)
        for full_name in package_full_names:
            package_index = self._get_package_index(full_name)
            if package_index is None:
                continue # Installation is not using the legacy method
            install_location, mutable_location = map(_GPath,
                self._get_package_locations(package_index))
            if install_location is None or mutable_location is None:
                continue # Installation is not using the legacy method
            install_time = self._get_package_install_time(package_name,
                                                          full_name)
            version, entry_point = self._get_manifest_info(mutable_location,
                                                           appname)
            if not version:
                version = self._get_package_version_from_full_name(full_name)
            version = _parse_version_string(version)
            version_info = _LegacyWinAppVersionInfo(
                full_name, install_location, mutable_location, version,
                install_time, entry_point)
            app_info.versions[full_name] = version_info
        self.info_cache[package_name] = app_info
        return app_info

_legacy_win_store_finder = _LegacyWindowsStoreFinder()

# GamingRoot-based Windows Store games
_gr_magic = b'XBGR' # [XB]ox [G]aming [R]oot

def _parse_gamingroot(gamingroot_path: str) -> str | None:
    """Parses a .GamingRoot file. The format is: magic (FourCC), version
    (uint32), library path (string, encoded as UTF-16LE, ends with a null byte
    after decoding)."""
    try:
        with open(gamingroot_path, 'rb') as ins:
            actual_magic = ins.read(4)[::-1]
            if actual_magic != _gr_magic:
                _deprint(f'Failed to parse {gamingroot_path}: Magic wrong - '
                         f'expected {_gr_magic}, but got {actual_magic}')
                return None
            gr_version = _unpack_int(ins)
            if gr_version != 1:
                _deprint(f'Unknown .GamingRoot version {gr_version}, only'
                         f'version 1 is supported')
                return None
            # Do *not* strip the null byte before decoding, that will cause
            # UTF-16LE to fail
            return ins.read().decode('utf-16le').rstrip('\x00')
    except FileNotFoundError:
        return None # No .GamingRoot -> no games installed here
    except OSError:
        return None # Happens when we access a disk drive - just skip

def _get_msgame_name(game_content_path: _Path) -> str | None:
    """Given a game's content path, parses the MicrosoftGame.Config file to
    determine the game's internal name on the Windows Store."""
    try:
        xml_conf = etree.parse(game_content_path.join('MicrosoftGame.Config'))
    except (etree.ParseError, OSError):
        _deprint('Failed to parse MicrosoftGame.Config file', traceback=True)
        return None # Doesn't exist or the XML is invalid
    try:
        return xml_conf.getroot().find('Identity').get('Name')
    except AttributeError:
        _deprint('MicrosoftGame.Config file has unknown or invalid syntax',
            traceback=True)
        return None

@functools.cache
def _find_ws_games() -> dict[str, _Path]:
    """Scans all drives for .GamingRoot files, reads those and looks for
    installed games in the resulting 'Xbox' game libraries."""
    # First, look for the libraries
    found_libraries = []
    # Couldn't just return a list of strings of course - thanks pywin32
    # PY3.12: Use os.listdrives()
    all_drives = win32api.GetLogicalDriveStrings().rstrip('\x00').split('\x00')
    for curr_drive in all_drives:
        library_path = _parse_gamingroot(curr_drive + '.GamingRoot')
        if library_path is None:
            continue # No .GamingRoot or failed to parse - either way, skip
        full_library_path = _GPath(curr_drive + library_path)
        if full_library_path.is_dir():
            found_libraries.append(full_library_path)
    # Then, collect all installed games
    found_ws_games = {}
    for ws_library in found_libraries:
        for ws_game_fname in ws_library.ilist():
            # Every WS game installed this way has a 'Content' subfolder that
            # contains the actual game - e.g. Morrowind could be at
            # E:\XboxGames\The Elder Scrolls III- Morrowind (PC)\Content
            ws_content_path = ws_library.join(ws_game_fname, 'Content')
            if ws_content_path.is_dir():
                msgame_name = _get_msgame_name(ws_content_path)
                if msgame_name is None:
                    # File is missing or failed to parse - may just be a random
                    # game with a 'Content' folder - in any case, skip
                    continue
                found_ws_games[msgame_name] = ws_content_path
    return found_ws_games

@functools.cache
def _get_steam_path() -> _Path | None:
    """Retrieve the path used by Steam."""
    return get_registry_path(r'Valve\Steam', 'InstallPath',
        lambda p: p.join('steam.exe').is_file())

def _find_registry_games(submod, reg_keys):
    """Helper for finding games via registry keys."""
    if not reg_keys:
        return [] # Game is not detectable via registry
    for subkey, entry in reg_keys:
        reg_path = get_registry_path(subkey, entry, submod.test_game_path)
        if reg_path:
            return [reg_path]
    return []

# API - Functions =============================================================
def drive_exists(dir_path):
    """Check if the drive the dir is on exists."""
    return dir_path.s.startswith('\\') or dir_path.drive().exists()

@functools.cache
def find_egs_games():
    """Reads the manifests from the EGS launcher (and the third-party Legendary
    launcher) to find all games installed via the Epic Games Store."""
    egs_path_app_data = get_registry_path(r'Epic Games\EpicGamesLauncher',
        'AppDataPath', lambda p: p.join('Manifests').is_dir())
    if not egs_path_app_data:
        # EGS is not installed, just use the Legendary games
        return _find_legendary_games()
    found_egs_games = {}
    egs_path_manifests = egs_path_app_data.join('Manifests')
    # Start by reading the regular EGS manifests
    for egs_manifest in egs_path_manifests.ilist():
        if egs_manifest.fn_ext == '.item':
            try:
                with open(egs_path_manifests.join(egs_manifest), 'r',
                        encoding='utf-8') as ins:
                    egs_manifest_data = json.load(ins)
                # The InstallLocation sometimes has mixed path separators, so
                # make sure to normalize them!
                found_egs_games[egs_manifest_data['AppName']] = _GPath(
                    egs_manifest_data['InstallLocation'])
            except (json.JSONDecodeError, KeyError):
                # Log, but move on to the other manifests
                _deprint('Failed to parse Epic Games Store manifest file',
                    traceback=True)
    # Add in the ones from the third-party Legendary launcher, overriding EGS
    # entries in case of conflict (since people using Legendary will probably
    # prefer it over EGS)
    found_egs_games.update(_find_legendary_games())
    return found_egs_games

def get_registry_path(subkey, entry, test_path_callback):
    """Check registry for a path to a program."""
    for hkey in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for wow6432 in (u'', u'Wow6432Node\\'):
            try:
                reg_key = winreg.OpenKey(
                    hkey, fr'Software\{wow6432}{subkey}', 0,
                    winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
                reg_val = winreg.QueryValueEx(reg_key, entry)
            except OSError:
                continue
            if reg_val[1] != winreg.REG_SZ: continue
            installPath = _GPath(reg_val[0])
            if not installPath.exists(): continue
            if not test_path_callback(installPath): continue
            return installPath
    return None

def get_gog_game_paths(submod, **_kwargs):
    """Check registry for games with GOG keys."""
    return _find_registry_games(submod, submod.gog_registry_keys)

def get_disc_game_paths(submod, *, game_stores, __keys=(
        ' 1. Steam:', ' 2. GOG (via Windows Registry):'), **_kwargs):
    """Check registry for the disc versions of older games."""
    disc_paths = _find_registry_games(submod, submod.disc_registry_keys)
    # The Steam and GOG versions set the same registry key as the disc version,
    # so avoid showing it twice
    found_paths = chain(*(game_stores[k].values() for k in __keys))
    found_paths = set(chain(*found_paths))
    return [p for p in disc_paths if p not in found_paths]

def get_legacy_ws_game_info(submod):
    """Get all information about a legacy Windows Store application."""
    publisher_name = submod.Ws.legacy_publisher_name
    ws_app_name = submod.Ws.win_store_name
    return _legacy_win_store_finder.get_app_info(ws_app_name, publisher_name)

def get_ws_game_paths(submod, **_kwargs):
    """Check the .GamingRoot files on each drive to find if the specified game
    is installed via the Windows Store and return its install path."""
    if ws_app_name := submod.Ws.win_store_name:
        all_ws_games = _find_ws_games()
        if ws_app_name in all_ws_games:
            return _get_language_paths(submod.Ws.ws_language_dirs,
                all_ws_games[ws_app_name])
    return []

def get_steam_game_paths(submod, **_kwargs):
    """Read Steam config information to determine which Steam games are
    installed and return their install paths."""
    return [*map(_GPath_no_norm, _parse_steam_manifests(
        submod, _get_steam_path()))]

def get_personal_path(_submod):
    return (_GPath(_get_known_path(_FOLDERID.Documents)),
            _(u'Folder path retrieved via SHGetKnownFolderPath'))

def get_local_app_data_path(_submod):
    return (_GPath(_get_known_path(_FOLDERID.LocalAppData)),
            _(u'Folder path retrieved via SHGetKnownFolderPath'))

def get_app_icon(target: _Path, idex=0) -> _Path | None:
    """Return the location of the icon Windows displays for target, as an
    'icon file;index' Path that wx loads as an .ico (see _BmpFromIcoPath), or
    None if there is no such file - for files holding icons, like exes, dlls
    or icls, the idex-th icon."""
    if win32gui and target.is_file() and idex < win32gui.ExtractIconEx(
            target.s, -1): # -1 queries the number of icons in the file
        icon_path = target
    elif target.cext == '.exe': # generic exe icon, hardcoded and good to go
        icon_path, idex = _GPath(os.path.expandvars(
            r'%SystemRoot%\System32\shell32.dll')), '2'
    else: # the icon of the file type, or of folders
        icon_path, idex = _get_default_app_icon(idex, target)
    return _GPath(f'{icon_path.s};{idex}') if icon_path.exists() else None

def init_app_links(apps_dir) -> list[tuple[_Path, _Path, str, str, str]]:
    """Read the shortcuts (.lnk files) in the Mopy/Apps folder - Windows only!
    #734:570 Only used to import them as custom launchers once, see
    InitStatusBar.

    :param apps_dir: the absolute Path to Mopy/Apps folder
    :return: a list of (shortcut, target, arguments, working dir, icon)
        tuples, missing targets included - msi shortcuts target the shortcut
        itself."""
    shortcuts = []
    try:
        sh = win32client.Dispatch('WScript.Shell')
        for lnk in top_level_files(apps_dir):
            if lnk.fn_ext != '.lnk': continue
            lnk = apps_dir.join(lnk)
            shortcut = sh.CreateShortCut(lnk.s)
            target = shortcut.TargetPath
            # the shell expands them, Popen and os.startfile won't
            lnk_args = win32api.ExpandEnvironmentStrings(shortcut.Arguments)
            # the shell expands and unquotes it, os.chdir won't (set_cwd)
            start_in = win32api.ExpandEnvironmentStrings(
                shortcut.WorkingDirectory).strip('"')
            if not os.path.isdir(start_in): start_in = ''
            if target.lower().find(r'installer\{') != -1: # msi: dc0c8de
                target, lnk_args, start_in = lnk, '', ''
            elif not (target := _GPath(target)): # a shell item, or broken
                continue
            # 'path,index' - skip the first icon of the target, displayed
            # anyway
            icon = win32api.ExpandEnvironmentStrings(shortcut.IconLocation)
            icon_path, _sep, icon_dex = icon.rpartition(',')
            if (png := apps_dir.join(f'{lnk.sbody}32.png')).exists():
                icon = png.s # the undocumented custom icons of the Apps folder
            elif not icon_path or (_GPath(icon_path) == target and
                                   icon_dex in ('', '0')):
                icon = ''
            shortcuts.append((lnk, target, lnk_args, start_in, icon))
    except Exception:
        _deprint('Error reading the Apps folder shortcuts:', traceback=True)
    return shortcuts

@functools.cache
def get_file_version(filename, *, __ignored=((1, 0, 0, 0), (0, 0, 0, 0))):
    """Return the version of a dll/exe, using the native win32 functions
    if available and otherwise a pure python implementation that works
    on Linux.

    :param filename: The file from which the version should be read.
    :param __ignored: versions in __ignored wil be ignored
    :return A 4-int tuple, for example (1, 9, 32, 0)."""
    # If it's a symbolic link (i.e. a user-added app), resolve it first
    if filename.lower().endswith('.lnk'):
        sh = win32client.Dispatch(u'WScript.Shell')
        shortcut = sh.CreateShortCut(filename)
        filename = shortcut.TargetPath
    # These are ordered to maximize performance: fixed field with
    # FileVersion is almost always enough, so that's first. SSE needs the
    # string fields with ProductVersion, so that's the second one. After
    # that, we prefer the fixed one since it's faster.
    curr_ver = _query_fixed_field_version(filename, u'FileVersion')
    if not curr_ver in __ignored:
        return curr_ver
    curr_ver = _query_string_field_version(filename, u'ProductVersion')
    if not curr_ver in __ignored:
        return curr_ver
    curr_ver = _query_fixed_field_version(filename, u'ProductVersion')
    if not curr_ver in __ignored:
        return curr_ver
    return _query_string_field_version(filename, u'FileVersion')

@functools.cache
def getJava():
    """Locate javaw.exe to launch jars from Bash."""
    try:
        java_home = _GPath(os.environ[u'JAVA_HOME'])
        java_bin_path = java_home.join(u'bin', u'javaw.exe')
        if java_bin_path.is_file(): return java_bin_path
    except KeyError: # no JAVA_HOME
        pass
    # where Java installers put it - System32 is on the PATH too
    if java_on_path := shutil.which('javaw'):
        return _GPath(java_on_path)
    # a 32-bit Java on 64-bit Windows may have put it in SysWOW64
    return _GPath(os.environ['SYSTEMROOT']).join('syswow64', 'javaw.exe')

def fixup_taskbar_icon():
    """On Windows 7+, if taskbar settings for taskbar buttons is set to 'Always
    combine, hide labels', then the taskbar icon will be grouped as a
    python.exe/pythonw.exe instance and will use that icon. We can tell Windows
    to not consider ourselves part of that group, and so use our own icon. See:
    https://stackoverflow.com/questions/1551605/how-to-set-applications-taskbar-icon-in-windows-7/1552105#1552105

    Note: this should be called before showing any top level windows."""
    windll.shell32.SetCurrentProcessExplicitAppUserModelID('Wrye Bash')

def mark_high_dpi_aware():
    """Marks the current process as High DPI-aware."""
    try:
        windll.shcore.SetProcessDpiAwareness(True)
    except (AttributeError, WindowsError):
        pass  # We are on an unsupported Windows version

def _real_sys_prefix():
    """Small helper that returns the real prefix when running in a virtual
    environment."""
    if hasattr(sys, 'real_prefix'):  # running in virtualenv
        return sys.real_prefix
    elif hasattr(sys, 'base_prefix'):  # running in venv
        return sys.base_prefix
    else:
        return sys.prefix

def convert_separators(p):
    """Converts other OS's path separators to separators for this OS."""
    return p.replace('/', '\\')

def canonize_ci_path(ci_path: _Path | str) -> _Path | None:
    """Alter the case of a case-insensitive path to match directories and files
    actually present in the filesystem, if any. This is basically identical to
    what Wine does when emulating case insensitivity. If this returns None, the
    path does not exist. However, if this does not return None then there is no
    guarantee that the path exists, so check using exists()/is_file()/etc."""
    # Windows is case-insensitive, nothing to do here - ci_path could either be
    # a str or a Path, but _GPath_no_norm wants a string, so check first
    return (ci_path if isinstance(ci_path, _Path) else
            _GPath_no_norm(ci_path))

def set_file_hidden(file_to_hide: str | os.PathLike, is_hidden=True):
    """Mark the file with the specified path as hidden or unhidden, based on
    the value of is_hidden (True == hidden, False == unhidden)."""
    path_to_hide = os.fspath(file_to_hide)
    curr_attr_flags = win32api.GetFileAttributes(path_to_hide)
    if is_hidden:
        new_attr_flags = curr_attr_flags | FILE_ATTRIBUTE_HIDDEN
    else:
        new_attr_flags = curr_attr_flags & ~FILE_ATTRIBUTE_HIDDEN
    win32api.SetFileAttributes(path_to_hide, new_attr_flags)

def clear_read_only(path: str | os.PathLike) -> bool:
    """Clear the read-only attribute of path - and of a folder's contents -
    so that what failed on it can be retried: False if it does not exist."""
    try:
        os.chmod(path, stat.S_IWUSR | stat.S_IWOTH)
    except FileNotFoundError:
        return False
    if os.path.isdir(path):
        clear_read_only_tree(path)
    return True

def clear_read_only_tree(dir_path: str | os.PathLike):
    """Recursively clear the read-only attribute of the contents of dir_path
    - folders included, and hidden or system files, which attrib -R skips -
    passing over what is gone or not ours: what needs it will fail."""
    with suppress(OSError), os.scandir(dir_path) as entries:
        for entry in entries: # has the attributes - no system call per file
            ent_stat = entry.stat(follow_symlinks=False)
            if ent_stat.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
                with suppress(OSError):
                    os.chmod(entry.path, stat.S_IWUSR | stat.S_IWOTH)
            if entry.is_dir(follow_symlinks=False) and ent_stat.st_reparse_tag\
                    != stat.IO_REPARSE_TAG_MOUNT_POINT: # not into junctions
                clear_read_only_tree(entry.path)

def _remove_with(path: _Path, rm_func):
    """Override Path._remove_with: Windows won't delete what is read-only -
    clear that, for a folder's contents too, and retry."""
    try:
        rm_func(path.s)
    except PermissionError:
        if not clear_read_only(path): raise
        rm_func(path.s)
_Path._remove_with = _remove_with

def get_case_sensitivity_advice():
    """Retrieve information on how to make the Data folder case-insensitive."""
    return _("On Windows, you can use fsutil.exe to mark the Data folder as "
             "case-insensitive again. See Microsoft's 'Adjust case "
             "sensitivity' page (https://learn.microsoft.com/en-us/windows/wsl/case-sensitivity) "
             "for more information.")

# API - Classes ===============================================================

class _RawArgs(str):
    """Command line arguments as the user typed them - each Windows program
    parses its own command line, so splitting and requoting them would mangle
    some, eg xEdit's -D:"C:\\Some Folder\\"."""

def split_launcher_args(launcher_args: str) -> list[str]:
    """Return the command line arguments of a launcher, to pass on as they
    are - raises a ValueError on an unclosed quote."""
    shlex.split(launcher_args, posix=False) # check the quotes
    return [_RawArgs(launcher_args)] if launcher_args.strip() else []

def join_launcher_args(launcher_args) -> str:
    """Return the command line of launcher_args - quoting them as Popen would,
    but the ones split_launcher_args returned."""
    return ' '.join(a if isinstance(a, _RawArgs) else list2cmdline([a])
                    for a in launcher_args)

class AppLauncher(_AppLauncher):

    @set_cwd
    def launch_app(self, exe_path, exe_args):
        args = join_launcher_args(exe_args)
        try:
            os.startfile(exe_path.s, arguments=args)
        except WindowsError as e:
            if e.winerror != 740: raise
            # Requires elevated permissions
            os.startfile(exe_path.s, 'runas', args)
        except NotImplementedError:
            webbrowser.open(exe_path.s)

# Exe launchers ---------------------------------------------------------------
class ExeLauncher(AppLauncher):

    @set_cwd
    def launch_app(self, exe_path: _Path, exe_args):
        try:
            self._run_exe(exe_path, exe_args)
        except WindowsError as werr:
            if werr.winerror != 740: raise
            os.startfile(exe_path.s, 'runas', join_launcher_args(exe_args),
                         os.getcwd(), 1) # elevated, it won't inherit our cwd

    def _run_exe(self, exe_path: _Path, exe_args) -> Popen:
        # in our error mode a program missing a dll quits without a word
        return Popen(join_launcher_args([exe_path.s, *exe_args]),
                     close_fds=True, creationflags=CREATE_DEFAULT_ERROR_MODE)

@functools.cache
def in_mo2_vfs() -> bool:
    """Test if Wrye Bash appears be running with MO2's virtual filesystem
    hooked in."""
    return any(ctypes.windll.kernel32.GetModuleHandleW( # dll handle
        dll) for dll in ('hook.dll', 'usvfs_x64.dll'))

@functools.cache
def on_wine() -> bool:
    """Test if Wrye Bash is running on Wine - Proton included. wine-staging
    can hide wine_get_version, so also look for the value that has it do so -
    for all programs or ours. The key alone may be WineD3D's, on Windows."""
    if hasattr(windll.ntdll, 'wine_get_version'): return True
    for sub_key in ('', rf'\AppDefaults\{os.path.basename(sys.executable)}'):
        with suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                rf'Software\Wine{sub_key}') as wine_key:
            winreg.QueryValueEx(wine_key, 'HideWineExports')
            return True
    return False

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
"""BAIN backbone classes."""
from __future__ import annotations

import copy
import io
import os
import re
import shutil
import sys
import time
from collections import defaultdict
from collections.abc import Iterable
from functools import wraps
from itertools import chain, groupby
from operator import attrgetter, itemgetter
from zlib import crc32

from . import DataStore, ModInfos, common_image_exts, best_ini_files, \
    data_tracking_stores
from .converters import InstallerConverter
from .. import archives, bass, bolt, bush, env
from ..archives import compress7z, defaultExt, extract7z, list_archive, \
    readExts
from ..bolt import AFile, AFileInfo, CIstr, DefaultFNDict, FNDict, \
    ListInfo, RefrData, RefrIn, SubProgress, deprint, dict_sort, \
    forward_compat_path_to_fn, forward_compat_path_to_fn_list, round_size
from ..exception import ArgumentError, BSAError, CancelError, \
    InstallerArchiveError, SkipError, StateError
from ..ini_files import OBSEIniFile
from ..paths import FName, GPath_no_norm, Path
from ..wbtemp import TempFile, cleanup_temp_dir, new_temp_dir

os_sep = os.path.sep ##: track
_out_of_data = f'{os.pardir}{os_sep}' # the start of the paths that leave Data
_bain_image_exts = {*common_image_exts, '.webp'}

_fnames = Iterable[FName] | None

# Walk Data and project dir helpers - we don't want to refactor the common walk
# logic and pass a function to be called for each file - lots of overhead
def _remove_empty_dirs(root_dir):
    """Remove subdirs of root_dir that contain no files in any subfolder."""
    root_dir, folders, files = next(os.walk(root_dir))
    if not files and not folders:
        return True # empty
    empty_dirs = []
    if folders:
        # root_dir should be an absolute path
        root_gpath = GPath_no_norm(root_dir)
        for fol in folders:
            if _remove_empty_dirs(fol_abs := root_gpath.join(fol)):
                empty_dirs.append(fol_abs)
            else: files = True
    for empty in empty_dirs:
        empty.removedirs()
    return not files

def _scandir_walk(apath, *, __root_len=None, __folders_times=None):
    """Recursively walk the project dir - only used in InstallerProject."""
    size_apath_date = bolt.LowerDict()
    if __root_len is None:
        __root_len = len(apath) + 1
    __folders_times = [apath.mtime] if __folders_times is None else \
        __folders_times
    for dirent in os.scandir(apath):
        if dirent.is_dir():
            __folders_times.append(dirent.stat().st_mtime)
            dir_walk, _ = _scandir_walk(dirent.path, __root_len=__root_len,
                                        __folders_times=__folders_times)
            size_apath_date.update(dir_walk)
        else:
            size_apath_date[dirent.path[__root_len:]] = (
                (st := dirent.stat()).st_size, dirent.path, st.st_mtime)
    return size_apath_date, __folders_times

def _walk_data_dirs(apath, siz_apath_mtime, new_sizeCrcDate, root_len,
                    oldGet, remove_empty):
    """Recursively walk the top directories of the Data/ dir. See
    _scandir_walk for a similar pattern -  note complications like
    empty dirs handling."""
    ##: add Subprogress for super accurate and slow progress bars
    nodes = [*os.scandir(apath)]
    if not nodes:
        return 0, 0
    has_files = 0
    possible_empty = []
    for dirent in nodes:
        if dirent.is_dir():
            subdir_files = _walk_data_dirs(dirent.path, siz_apath_mtime,
                new_sizeCrcDate, root_len, oldGet, remove_empty)
            if subdir_files:
                has_files = True
            elif remove_empty:
                possible_empty.append(dirent.path)
        else:
            # we don't delete folders that contain files (even 0-size ones)
            has_files = True
            rpFile = dirent.path[root_len:]
            oSize, oCrc, oDate = oldGet(rpFile) or (0, 0, 0.0)
            lstat_size, date = (st := dirent.stat()).st_size, st.st_mtime
            if lstat_size != oSize or date != oDate:
                siz_apath_mtime[rpFile] = (lstat_size,  dirent.path, date)
            else:
                new_sizeCrcDate[rpFile] = (oSize, oCrc, oDate)
    if possible_empty and has_files:
        for empty in possible_empty:
            GPath_no_norm(empty).removedirs(raise_error=False)
    # else let calling scope decide if we need to be removed
    return has_files

class Installer(ListInfo):
    """Object representing an installer archive, its user configuration, and
    its installation state."""
    #--Member data
    persistent = ('fn_key', 'order', 'group', 'ftime', 'fsize', 'crc',
        'fileSizeCrcs', 'bain_type', 'is_active', 'sub_active',
        'dirty_sizeCrc', 'comments', 'extras_dict', 'packageDoc', 'packagePic',
        'src_sizeCrcDate', 'hasExtraData', 'skipVoices', 'espmNots', 'isSolid',
        'blockSize', 'overrideSkips', '_remaps', 'skipRefresh', 'fileRootIdex')
    volatile = ( # used when copying the installer do *not* add _file_key here
        'ci_dest_sizeCrc', 'skipExtFiles', 'skipDirFiles', 'status',
        'missingFiles', 'mismatchedFiles', 'project_refreshed', 'unSize',
        'espms', 'underrides', 'hasWizard', 'espmMap', 'hasReadme', 'hasBCF',
        'hasBethFiles', 'has_fomod_conf')

    #--Package analysis/porting.
    type_string = _('Unrecognized')
    screenshot_dirs = {'screenshots', 'screens', 'ss'}
    #--Will be skipped even if hasExtraData == True (bonus: skipped also on
    # scanning the game Data directory)
    dataDirsMinus = {'bash', '--'}
    docExts = {'.txt', '.rtf', '.htm', '.html', '.doc', '.docx', '.odt',
               '.mht', '.pdf', '.css', '.xls', '.xlsx', '.ods', '.odp',
               '.ppt', '.pptx', '.md', '.rst', '.url'}
    reReadMe = re.compile(
        f'^.*?([^{bolt.os_sep_re}]*)(read[ _]?me|lisez[ _]?moi)'
        f'([^{bolt.os_sep_re}]*)({"|".join(map(re.escape, docExts))})$', re.I)
    # Filename roots (i.e. filenames without extensions) that are common and
    # should be renamed by BAIN to avoid conflicts if they are used as doc
    # files (e.g. 'credits' means 'Credits.txt' etc. would be caught). May be
    # regexes too (which will be run on the filename root).
    _common_doc_roots = {'change[ _]?log', 'changes', 'credits', 'licen[cs]e',
                         'version[ _]?history'}
    re_common_docs = re.compile(f'^(.*)(?:{"|".join(_common_doc_roots)})(.*)$',
                                re.I)
    skipExts = frozenset([*readExts, '.py', '.pyc', '.db', '.ace', '.tgz',
        '.tar', '.gz', '.bz2', '.omod', '.fomod', '.tb2', '.lzma', '.manifest',
        '.ckm', '.vortex_backup', '.ghost'])
    commonlyEditedExts = {'.cfg', '.ini', '.modgroups', '.toml', '.txt',
                          '.xml'}
    #--Regular game directories - needs update after bush.game has been set
    dataDirsPlus = {*screenshot_dirs, *bush.game.Bain.wrye_bash_data_dirs,
                    'docs'}
    # Files that may be installed in top Data/ directory - note that all
    # top-level file extensions commonly found in the wild need to go here,
    # even ones we'll end up skipping, since this is for the detection of
    # archive 'types' - not actually deciding which get installed
    _top_files_extensions = ('.bsl', '.ckm', '.csv', '.ini', '.modgroups',
        bush.game.Bsa.bsa_extension, *bush.game.espm_extensions)
    # Extensions of strings files - automatically built from game constants
    _strings_extensions = {os.path.splitext(x[1])[1].lower()
                           for x in bush.game.Esp.stringsFiles}
    # InstallersData singleton - consider this tmp
    instData = None # type: InstallersData
    is_archive = is_project = is_marker = False ##: replace with inheritance if possible

    def info_status(self, *, idata):
        #--Icon
        if self.is_corrupt_package:
            iconkey = 'corrupt'
        else: # status must be set by now to an int value (not None)
            iconkey = 'on' if self.is_active else 'off'
            iconkey += f'.{idata.status_color[self.status]}'
            if bass.settings['bash.installers.wizardOverlay'] and self.hasWizard:
                iconkey += '.wiz'
        return iconkey

    @classmethod
    def _store(cls): return cls.instData

    @staticmethod
    def init_bain_dirs():
        """Initialize BAIN data directories on a per game basis."""
        Installer.dataDirsPlus |= bush.game.Bain.data_dirs
        InstallersData.installers_dir_skips.update(
            {bass.dirs[u'converters'].stail.lower(), u'bash'})
        user_skipped = bass.inisettings['SkippedBashInstallersDirs'].split('|')
        InstallersData.installers_dir_skips.update(
            skipped.lower() for skipped in user_skipped if skipped)

    #--Class Methods ----------------------------------------------------------
    @staticmethod
    def getGhosted():
        """Returns map of real to ghosted files in mods directory."""
        dataDir = bass.dirs[u'mods']
        inodes = {*dataDir.ilist()}
        ghosts = {unghosted for x in inodes if x != (unghosted := x.unghost())}
        limbo = ghosts & inodes  # they exist in both states
        return bolt.LowerDict((x, x + '.ghost') for x in ghosts - limbo)

    @staticmethod
    def calc_crcs(to_calc, rootName, new_sizeCrcDate, progress):
        if not to_calc: return
        progress_msg = f'{rootName}\n' + _('Calculating CRCs…') + '\n'
        progress(0, progress_msg)
        progress.setFull(len(to_calc))
        for i, (rpFile, (siz, asFile, date)) in enumerate(dict_sort(to_calc)):
            progress(i, progress_msg + rpFile)
            final_crc = 0
            try:
                with open(asFile, u'rb') as ins:
                    while block := ins.read(2097152): # 2MB at a time
                        final_crc = crc32(block, final_crc)
            except OSError:
                deprint(
                    f'Failed to calculate crc for {asFile} - please report '
                    f'this, and the following traceback:', traceback=True)
            new_sizeCrcDate[rpFile] = (siz, final_crc, date) # crc = 0 on error

    #--Initialization, etc ----------------------------------------------------
    def __init__(self, fn_key, **kwargs):
        self._set_defaults()
        ListInfo.__init__(self, f'{fn_key}')

    def _set_defaults(self):
        """Initialize everything to default values."""
        self.fn_key = FName('')
        #--Persistent: set by _fs_refresh called by _reset_cache
        self.ftime = 0 #--Modified date
        self.fsize = -1 #--size of archive file
        self.crc = 0 #--crc of archive
        self.isSolid = False #--archives only - solid 7z archive
        self.blockSize = None #--archives only - set here and there
        self.fileSizeCrcs = [] #--list of tuples for _all_ files in installer
        #--For InstallerProject's, cache if refresh projects is skipped
        self.src_sizeCrcDate = bolt.LowerDict() # also used to cache crc's.
        #--Set by _reset_cache
        self.fileRootIdex = 0 # len of the root path including the final separator
        # Package type: -1 -> corrupt; 0 -> unset/unrecognized; 1 -> simple;
        # 2 -> complex; 3 -> scattered
        self.bain_type = 0
        # Sorted sub-packages -> are they active - empty if not complex
        self.sub_active: FNDict[FName, bool] = FNDict()
        self.extras_dict = {} # hack to add more persistent attributes
        #--Set by refreshDataSizeCrc
        self.dirty_sizeCrc = bolt.LowerDict()
        self.packageDoc = self.packagePic = None
        #--User Only
        self.skipVoices = False
        self.hasExtraData = False
        self.overrideSkips = False
        self.skipRefresh = False    # Projects only
        self.comments = u''
        self.group = u'' #--Default from abstract. Else set by user.
        self.order = -1 #--Set by user/interface.
        self.is_active = False
        self.espmNots: set[FName] = set() #--Plugin FNames that user has decided not to install.
        self._remaps = bolt.FNDict() # Pickles to dict, equivalent to previous
        #--Volatiles (not pickled values)
        #--Volatiles: directory specific
        self.project_refreshed = False
        #--Volatile: set by refreshDataSizeCrc
        # LowerDict mapping destinations (relative to Data/ directory) of files
        # in this installer to their size and crc - built in refreshDataSizeCrc
        self.ci_dest_sizeCrc = bolt.LowerDict()
        self.has_fomod_conf = False
        self.hasWizard = False
        self.hasBCF = False
        self.espmMap: DefaultFNDict[FName, list[FName]] = DefaultFNDict(list)
        self.hasReadme = False
        self.hasBethFiles = False
        self.skipExtFiles = set()
        self.skipDirFiles = set()
        self.espms = set()
        self.unSize = 0
        #--Volatile: set by refreshStatus
        self.status = None
        self.underrides = set()
        self.missingFiles = set()
        self.mismatchedFiles = set()

    @property
    def num_of_files(self): return len(self.fileSizeCrcs)

    @staticmethod
    def number_string(number, marker_string=u''):
        return str(number)

    def size_string(self): return round_size(self.fsize)

    def size_info_str(self):
        return _('Size: %(package_size)s') % {
            'package_size': self.size_string()}

    # Accessors for encapsulating the semantic meaning of bain_type
    @property
    def has_recognized_structure(self):
        """Return True if this package has a recognized BAIN type (i.e. is not
        a corrupt or unrecognized package)."""
        return self.bain_type not in (-1, 0)

    @property
    def is_corrupt_package(self):
        """Return True if this package is corrupt, i.e. its data failed to
        load."""
        return self.bain_type == -1

    @property
    def is_simple_package(self):
        """Return True if this package is simple, i.e. it only contains some
        files and/or folders that should get directly placed into the Data
        folder."""
        return self.bain_type == 1

    @property
    def is_complex_package(self):
        """Return True if this package is complex, i.e. it contains a number of
        sub-packages that each behave like a simple package."""
        return self.bain_type == 2

    @property
    def is_scattered_package(self):
        """Return True if this package is scattered, i.e. it has no
        recognizable structure, but does include some kind of information to
        make sense of the chaos."""
        return self.bain_type == 3

    def structure_string(self):
        if self.is_simple_package:
            return _(u'Structure: Simple')
        elif self.is_complex_package:
            if len(self.sub_active) == 1:
                return _(u'Structure: Complex/Simple')
            else:
                return _(u'Structure: Complex')
        elif self.is_scattered_package:
            # Currently the only type of scattered package we support
            return _('Structure: Scattered (FOMOD)')
        elif self.is_corrupt_package:
            return _(u'Structure: Corrupt/Incomplete')
        else:
            return _(u'Structure: Unrecognized')

    def log_package(self, log, showInactive):
        prefix = f'{self.order:03d}'
        package = self.fn_key
        if self.is_active:
            log(f'++ {prefix} - {package} ({self.crc:08X}) (Installed)')
        elif showInactive:
            log(f'-- {prefix} - {package} ({self.crc:08X}) (Not Installed)')

    def resetEspmName(self,currentName):
        oldName = self.getEspmName(currentName)
        del self._remaps[oldName]
        if currentName in self.espmNots:
            self.espmNots.discard(currentName)
            self.espmNots.add(FName(oldName))

    def resetAllEspmNames(self):
        for remapped in list(self._remaps.values()):
            # Need to use list(), since 'resetEspmName' will use
            # del self._remaps[oldName], changing the dictionary size.
            self.resetEspmName(remapped)

    def getEspmName(self,currentName):
        for old, renamed in self._remaps.items():
            if renamed == currentName:
                return old
        return currentName

    def setEspmName(self, currentName: FName, newName: FName):
        oldName = self.getEspmName(currentName)
        self._remaps[oldName] = newName
        if currentName in self.espmNots:
            self.espmNots.discard(currentName)
            self.espmNots.add(newName)
        else:
            self.espmNots.discard(newName)

    def isEspmRenamed(self,currentName):
        return self.getEspmName(currentName) != currentName

    def __reduce__(self):
        """Used by pickler to save object state."""
        return type(self), (self.fn_key,), (f'{self.fn_key}',
            *chain.from_iterable(self.sub_lists() if a == 'sub_active' else [
                getattr(self, a)] for a in self.persistent[1:]))

    def sub_lists(self): #734:632 older versions and BCFs need those
        """Return sub_active as two parallel lists, the names and if they are
        active - they start with an active sub-package that has no name."""
        return ([], []) if not (subs := self.sub_active) else (
            ['', *map(str, subs)], [True, *subs.values()])

    def __setstate__(self,values):
        """Used by unpickler to recreate object."""
        try:
            self.__setstate(values)
            return
        except FileNotFoundError as e:
            deprint(f'Pickled installer {values[0]} not found: {e}')
        except:
            deprint(f'Failed loading {values[0]}', traceback=True)
        self.fn_key = '' # reset self.fn_key to '' to remove self in _load_dat

    def __setstate(self,values):
        dex = self.persistent.index('sub_active') #734:632 see sub_lists
        subs = FNDict()
        for sub, act in zip(*(v[1:] for v in values[dex:dex + 2])):
            subs[sub] = act or subs.get(sub, False) # 314 told case apart
        for a, v in zip(self.persistent, (*values[:dex], subs,
                                          *values[dex + 2:]), strict=True):
            setattr(self, a, v)
        rescan = len(subs) < len(values[dex]) - 1
        ##:(734) This is a whole load of backwards compat code - should be
        # dropped at some point in the (more or less far, depending on when
        # the code was added) future - keep the lowerdict conversion!
        if not isinstance(self.extras_dict, dict):
            self.extras_dict = {}
            if self.fileRootIdex: # need to add 'root_path' key to extras_dict
                rescan = True
        if old_fm_dict := self.extras_dict.pop('fomod_dict', None):
            # Convert older version of the FOMOD handling dict, which did not
            # support multiple destinations for a single source file
            self.extras_dict['fomod_dict_v2'] = bolt.LowerDict(
                {k: {v} for k, v in old_fm_dict.items()})
        #734:632 the sub-packages used to be unchecked while the FOMOD was on
        prev_actives = self.extras_dict.pop('fomod_prev_sub_actives', ())
        if self.extras_dict.get('fomod_active') and len(
                prev_actives) == len(self.sub_active) + 1:
            self.sub_active = FNDict(zip(self.sub_active, prev_actives[1:]))
        if isinstance(self.fn_key, bytes):
            deprint(f'{repr(self.fn_key)} in Installers.dat')
            self.fn_key = self.fn_key.decode('utf-8')
        if not isinstance(self.fn_key, FName):
            self.fn_key = FName(f'{self.fn_key}')
        if self.espmNots:
            self.espmNots = forward_compat_path_to_fn_list(self.espmNots,
                                                           ret_type=set)
        self._remaps = forward_compat_path_to_fn(self._remaps,
                                                 fn_value=True) # Path -> FName
        if isinstance(self, _InstallerPackage):
            self._file_key = bass.dirs['installers'].join(self.fn_key)
            if not isinstance(self.src_sizeCrcDate, bolt.LowerDict):
                self.src_sizeCrcDate = bolt.LowerDict(
                    (f'{x}', y) for x, y in self.src_sizeCrcDate.items())
            if not isinstance(self.dirty_sizeCrc, bolt.LowerDict):
                self.dirty_sizeCrc = bolt.LowerDict(
                    (f'{x}', y) for x, y in self.dirty_sizeCrc.items())
            # on error __setstate__ resets fn_key -> entry dropped in _load_dat
            stat_tuple = self._stat_tuple()
            # refresh projects once on booting even if skipRefresh flag is
            # on but refresh archives only if changed
            rescan |= self.is_project or self._file_changed(stat_tuple)
            dest_scr = self._reset_cache(stat_tuple) if rescan else \
                self.refreshDataSizeCrc()
            if self.overrideSkips:
                InstallersData.overridden_skips.update(dest_scr)
            # the Data scan won't find what we are yet to remove out of Data
            InstallersData.overridden_skips.update(CIstr(d) for d in
                self.dirty_sizeCrc if d.startswith(_out_of_data))

    #--refreshDataSizeCrc, err, framework -------------------------------------
    # Those files/folders will be always skipped by refreshDataSizeCrc()
    _silentSkipsStart = (
        '--', f'omod conversion data{os_sep}', f'wizard images{os_sep}')
    _silentSkipsEnd = (u'thumbs.db', u'desktop.ini', u'meta.ini',
                       u'__folder_managed_by_vortex')

    # global skips that can be overridden en masse by the installer
    _global_skips = []
    _global_start_skips = []
    _global_skip_extensions = set()
    # executables - global but if not skipped the user must allow each one
    _executables_ext = {'.dll', '.dlx', '.asi', '.jar', '.exe'}
    _executables_process = {}
    # while checking for skips process some installer attributes
    _attributes_process = {}

    @staticmethod
    def init_global_skips(ask_yes):
        """Update _global_skips with functions deciding if 'fileLower' (docs !)
        must be skipped, based on global settings. Should be updated on boot
        and on flipping skip settings - and nowhere else, hopefully."""
        del Installer._global_skips[:]
        del Installer._global_start_skips[:]
        Installer._global_skip_extensions.clear()
        if bass.settings[u'bash.installers.skipTESVBsl']:
            Installer._global_skip_extensions.add(u'.bsl')
        if bass.settings[u'bash.installers.skipScriptSources']:
            Installer._global_skip_extensions.update(
                bush.game.Psc.source_extensions)
        if bass.settings['bash.installers.skipPDBs']:
            Installer._global_skip_extensions.add('.pdb')
        # skips files starting with...
        if bass.settings[u'bash.installers.skipDistantLOD']:
            Installer._global_start_skips.append(u'distantlod')
        gbain = bush.game.Bain
        if gbain.lod_meshes_dir and bass.settings[
                'bash.installers.skipLandscapeLODMeshes']:
            Installer._global_start_skips.append(gbain.lod_meshes_dir)
        if bass.settings[u'bash.installers.skipScreenshots']:
            Installer._global_start_skips.extend(Installer.screenshot_dirs)
        # LOD textures
        skipLODTextures = (gbain.lod_textures_dir and
                bass.settings['bash.installers.skipLandscapeLODTextures']
        )
        skipLODNormals = (gbain.lod_textures_normals_suffix and
                bass.settings['bash.installers.skipLandscapeLODNormals']
        )
        if skipLODTextures or skipLODNormals:
            if skipLODTextures and skipLODNormals: # skip all textures
                Installer._global_start_skips.append(gbain.lod_textures_dir)
            else:
                Installer._global_skips.append(
                    gbain.mk_lod_tex_func(skipLODNormals, os_sep))
        # Skipped extensions
        skipObse = not bass.settings[u'bash.installers.allowOBSEPlugins']
        if skipObse:
            Installer._global_start_skips.append(
                bush.game.Se.plugin_dir.lower())
            Installer._global_skip_extensions |= Installer._executables_ext
        Installer._init_executables_skips(ask_yes)

    @staticmethod
    def init_attributes_process():
        """Populate _attributes_process with functions which decide if the
        file is to be skipped while at the same time update self hasReadme,
        hasWizard, hasBCF attributes. The functions return None to indicate
        that the file should be skipped, else the destination of the file
        relative to the Data/ dir. This invariably is the relative path of
        the file relative to the root of the package except for espms which
        support renaming (beta) and docs (also beta)."""
        reReadMeMatch = Installer.reReadMe.match
        re_common_docs_match = Installer.re_common_docs.match
        docs_ = u'Docs' + os_sep
        ignore_doclike = {'masterlist.txt', 'dlclist.txt'}
        def _split_fr(file_relative):
            """Small helper for splitting up file_relative into parent
            directory and file name."""
            fr_split = file_relative.rsplit(os_sep, 1)
            return ('', fr_split[0]) if len(fr_split) == 1 else fr_split
        def _process_docs(self, fileLower, full, fileExt, file_relative, sub):
            maReadMe = reReadMeMatch(fileLower)
            if maReadMe and not self.hasReadme:
                self.hasReadme = full
            ##: Linux: test fileLower, full are os agnostic
            parent_dir, split_fn = _split_fr(file_relative)
            lower_parent = parent_dir.lower()
            lower_root = split_fn.lower()[:-len(fileExt)]
            pack_root = self.fn_key.fn_body if self.file_exts else self.fn_key
            if lower_root in pack_root.lower() and not self.hasReadme:
                # This is named similarly to the package (with a doc ext), so
                # probably a readme
                self.hasReadme = full
            gbain = bush.game.Bain
            if (not self.overrideSkips
                    and bass.settings['bash.installers.skipDocs']
                    and fileLower not in gbain.no_skip
                    and fileExt not in gbain.no_skip_dirs.get(lower_parent, [])
                    and not any(nsr.match(fileLower) for nsr in
                                gbain.no_skip_regexes)):
                return None # skip
            dest = file_relative
            if bass.settings['bash.installers.rename_docs']:
                dest_start = (parent_dir + os_sep) if parent_dir else ''
                # Rename docs with common names that will otherwise easily
                # conflict to more unique names (by including the package
                # name's root)
                if not parent_dir or lower_parent == 'docs':
                    ma_cd = re_common_docs_match(lower_root)
                    if ma_cd and not (ma_cd.group(1) or ma_cd.group(2)):
                        dest = f'{dest_start}{pack_root} {split_fn}'
                    elif maReadMe and not (maReadMe.group(1) or
                                           maReadMe.group(3)):
                        dest = f'{dest_start}{pack_root}{fileExt}'
            if not parent_dir:
                if fileLower == 'package.txt':
                    dest = f'{docs_}{pack_root}.package.txt'
                    self.packageDoc = dest
                elif fileLower in ignore_doclike:
                    self.skipDirFiles.add(full)
                    return None # we don't want to install those files
                elif bass.settings['bash.installers.redirect_docs']:
                    if (fileLower not in gbain.no_skip
                            and not any(nsr.match(fileLower) for nsr in
                                        gbain.no_skip_regexes)):
                        # Move top-level docs to the Docs folder
                        dest = docs_ + dest
            return dest
        def _process_imgs(self, fileLower, full, fileExt, file_relative, sub):
            gbain = bush.game.Bain
            if (not self.overrideSkips
                    and bass.settings['bash.installers.skipImages']
                    and fileLower not in gbain.no_skip
                    and fileExt not in gbain.no_skip_dirs.get(
                        _split_fr(file_relative)[0].lower(), [])):
                return None # skip
            return file_relative
        attr_process = Installer._attributes_process
        for ext in Installer.docExts:
            attr_process[ext] = _process_docs
        for ext in _bain_image_exts:
            attr_process[ext] = _process_imgs
        def _process_BCF(self, fileLower, full, fileExt, file_relative, sub):
            if fileLower[-7:-3] == u'-bcf' or u'-bcf-' in fileLower: ##: DOCS!
                self.hasBCF = full
                return None # skip
            return file_relative
        attr_process[defaultExt] = _process_BCF # .7z
        def _process_txt(self, fileLower, full, fileExt, file_relative, sub):
            if fileLower == u'wizard.txt': # first check if it's the wizard.txt
                self.hasWizard = full
                return None # skip
            return _process_docs(self, fileLower, full, fileExt, file_relative,
                                 sub)
        attr_process['.txt'] = _process_txt
        def _process_csv(self, fileLower, full, fileExt, file_relative, sub):
            parent_dir, split_fn = _split_fr(file_relative)
            if (not parent_dir and
                    bass.settings['bash.installers.redirect_csvs']):
                return f'Bash Patches{os_sep}{split_fn}'
            return file_relative
        attr_process['.csv'] = _process_csv
        def _remap_espms(self, fileLower, full, fileExt, file_relative, sub):
            rootLower = file_relative.split(os_sep, 1)
            if len(rootLower) > 1:
                self.skipDirFiles.add(full)
                return None # we dont want to install those files
            if fileLower in bush.game.bethDataFiles:
                self.hasBethFiles = True
                if not self.overrideSkips and not bass.settings[
                    u'bash.installers.autoRefreshBethsoft']:
                    self.skipDirFiles.add(_('[Vanilla Content]') + f' {full}')
                    return None # FIXME - after renames ?
            fn_mod = FName(file_relative)
            fn_mod = self._remaps.get(fn_mod, fn_mod)
            if fn_mod not in self.espmMap[sub]: ##: why this check/ - renames?
                self.espmMap[sub].append(fn_mod)
            self.espms.add(fn_mod)
            if fn_mod in self.espmNots: return None # skip
            return str(fn_mod) # will end up in a LowerDict - so str
        for extension in bush.game.espm_extensions:
            attr_process[extension] = _remap_espms

    def _init_skips(self):
        voice_dir = os_sep.join(('sound', 'voice'))
        start = [voice_dir] if self.skipVoices else []
        skips, skip_ext = [], set()
        if not self.overrideSkips:
            skips = list(Installer._global_skips)
            start.extend(Installer._global_start_skips)
            skip_ext = Installer._global_skip_extensions
        if start:
            # Calculate these ahead of time
            start_tup = tuple(x + os_sep for x in start)
            skips.append(lambda f: f.startswith(start_tup))
        if not self.skipVoices and self.espmNots:
            def _skip_espm_voices(fileLower):
                farPos = fileLower.startswith( # 'sound\\voice\\', 12 chars
                    voice_dir) and fileLower.find(os_sep, 12)
                return farPos > 12 and fileLower[12:farPos] in self.espmNots
            skips.append(_skip_espm_voices)
        return skips, skip_ext

    @staticmethod
    def _init_executables_skips(ask_yes):
        def __skipExecutable(checkOBSE, fileLower, full, archiveRoot, dll_size,
                             crc):
            badDlls = bass.settings['bash.installers.badDlls']
            goodDlls = bass.settings['bash.installers.goodDlls']
            dll_version = [archiveRoot, dll_size, crc]
            if dll_version in badDlls.get(fileLower, ()): return True
            if not checkOBSE or dll_version in goodDlls.get(fileLower, ()):
                return False
            message = Installer._dllMsg(fileLower, full, archiveRoot,
                                        badDlls, goodDlls)
            ##: was balt.Link.Frame <=> None?
            if not ask_yes(None, message, _('Executable Binary Warning')):
                badDlls.setdefault(fileLower, []).append(dll_version)
                return True
            goodDlls.setdefault(fileLower, []).append(dll_version)
            return False
        Installer._executables_process.update(dict.fromkeys(
            Installer._executables_ext, __skipExecutable))

    @staticmethod
    def _dllMsg(fileLower, full, archiveRoot, badDlls, goodDlls):
        message = [_('This package (%(source_package)s) contains an '
                     'executable binary file (%(executable_name)s). Such '
                     'files can be malicious and hence you should be very '
                     'sure you know what this file is and that it is '
                     'legitimate. Are you sure you want to install this?') % {
            'source_package': archiveRoot, 'executable_name': full}]
        if fileLower in goodDlls:
            message.append(_('You have previously chosen to install an '
                             'executable binary with the same name, but with '
                             'a different size, CRC and/or source package '
                             'name.'))
        elif fileLower in badDlls:
            message.append(_('You have previously chosen NOT to install an '
                             'executable binary with the same name, but with '
                             'a different size, CRC and/or source archive '
                             'name.'))
            message.append(_('Make EXTRA sure you want to install this one '
                             'before saying yes.'))
        return '\n\n'.join(message)

    def refreshDataSizeCrc(self, checkOBSE=False, *, splitExt=os.path.splitext,
                           __skip_exts: frozenset[str] = skipExts):
        """Update self.ci_dest_sizeCrc and related variables and return
        dest_src map for install operation. ci_dest_sizeCrc is a dict that maps
        CIstr paths _relative to the Data dir_ (the locations the files will
        end up to if installed) to (size, crc) tuples.

        WIP rewrite
        Used:
         - in __setstate__ to construct the installers from Installers.dat,
         used once (and in full refresh ?)
         - in _reset_cache, after refreshing persistent attributes - track
         call graph from here should be the path that needs optimization (
         irefresh, ShowPanel ?)
         - in InstallersPanel.refreshCurrent()
         - in 2 subclasses' install() and InstallerProject.sync_from_data()
         - in _Installers_Skip._do_installers_refresh()
         - in _RefreshingLink (override skips, HasExtraData, skip voices)
         - in Installer_CopyConflicts
        """
        # Init to empty - this has to reset everything that this method might
        # touch so that the early return from bad archives works correctly
        self.has_fomod_conf = self.hasBethFiles = False
        self.hasWizard = self.hasBCF = self.hasReadme = False
        self.packageDoc = self.packagePic = None
        self.unSize = 0
        for inst_attr in {'skipExtFiles', 'skipDirFiles', 'espms'}:
            ##: is the object. necessary?
            object.__getattribute__(self, inst_attr).clear()
        dest_src = bolt.LowerDict()
        if not self.has_recognized_structure:
            # If an archive became unrecognized, mark everything that was in it
            # as dirty and clear the destination dict
            if self.is_active:
                dirty_sizeCrc = self.dirty_sizeCrc
                for filename, sizeCrc in self.ci_dest_sizeCrc.items():
                    if filename not in dirty_sizeCrc:
                        dirty_sizeCrc[filename] = sizeCrc
            self.ci_dest_sizeCrc.clear()
            return dest_src
        archiveRoot = self.fn_key.fn_body if self.file_exts else self.fn_key
        docExts = self.docExts
        dataDirsPlus = {*self.dataDirsPlus, os.pardir} # '..': out of Data
        dataDirsMinus = self.dataDirsMinus
        unSize = 0
        bethFiles = bush.game.bethDataFiles
        skips, global_skip_ext = self._init_skips()
        language_lower = '' # don't renameStrings if overrideSkips is on ##:?
        if self.overrideSkips:
            ##: We should split this - Override Skips & Override Redirects
            bethFilesSkip = False
            redirect_scripts = False
        else:
            if bush.game.Esp.stringsFiles and bass.settings[
                'bash.installers.renameStrings']:
                from . import oblivionIni
                language_lower = oblivionIni.get_ini_language(bush.game).lower()
            bethFilesSkip = not bass.settings[
                u'bash.installers.autoRefreshBethsoft']
            # No need to redirect if these get skipped anyways
            redirect_scripts = (
                    bush.game.Psc.source_redirects
                    and not bass.settings[u'bash.installers.skipScriptSources']
                    and bass.settings[u'bash.installers.redirect_scripts'])
        hasExtraData = self.hasExtraData
        data_sizeCrc = bolt.LowerDict()
        skipDirFiles = self.skipDirFiles
        skipDirFilesAdd = skipDirFiles.add
        skipDirFilesDiscard = skipDirFiles.discard
        skipExtFilesAdd = self.skipExtFiles.add
        commonlyEditedExts = Installer.commonlyEditedExts
        espmMap = self.espmMap = bolt.DefaultFNDict(list)
        plugin_extensions = bush.game.espm_extensions
        # FIXME DROP: reReadMeMatch = Installer.reReadMe.match
        #--Scan over fileSizeCrcs
        root_path = self.extras_dict.get(u'root_path', u'')
        rootIdex = len(root_path)
        fm_active = self.extras_dict.get(u'fomod_active', False)
        fm_dict = self.extras_dict.get('fomod_dict_v2', {})
        module_config = os.path.join(u'fomod', u'moduleconfig.xml')
        complex_subs = self.is_complex_package and not fm_active
        # A package laid out as the game folder: what is in its Data folder
        # goes to Data, the rest leaves it - '..\d3d11.dll' - still keyed
        # by its path relative to Data, as all BAIN knows about files is.
        # Same for the destinations of its FOMOD. If there is no Data folder in
        # those the folders and plugins we know from there still go to Data
        data_start = game_dir = mods_dir = same_drive = ''
        data_dirs, data_exts = (f'fomod{os_sep}',), () # fomod is for us
        if self.extras_dict.get('game_dir_layout'):
            data_start = os.path.join(*bush.game.mods_dir_path, '').lower()
            game_dir = os.path.join(bass.dirs['app'].s, '')
            mods_dir = bass.dirs['mods'].s
            same_drive = bass.dirs['app'].drive() == bass.dirs['mods'].drive()
            rel_files = (f[rootIdex:].lower() for f, *_ in self.fileSizeCrcs)
            if fm_active:
                rel_files = (d.lower() for d in chain(*fm_dict.values()))
            elif complex_subs: # exclude the sub-package directory
                rel_files = (f.split(os_sep, 1)[-1] for f in rel_files)
            if not any(f.startswith(data_start) for f in rel_files):
                data_dirs += tuple(d + os_sep for d in self.dataDirsPlus)
                data_exts = (bush.game.Bsa.bsa_extension, *plugin_extensions)
        iprocess = Installer._attributes_process
        for full, cached_size, crc in self.fileSizeCrcs:
            if rootIdex: # exclude all files that are not under root_dir
                if not full.startswith(root_path): continue
            full_rel = full[rootIdex:]
            full_rel_lower = full_rel.lower()
            if (full_rel_lower.startswith(Installer._silentSkipsStart) or
                    full_rel_lower.endswith(Installer._silentSkipsEnd)):
                # Skip top level '--', etc.
                continue
            elif full_rel_lower == module_config:
                self.has_fomod_conf = full
                skipDirFilesDiscard(full_rel)
                continue
            fm_present = full in fm_dict
            if fm_active and fm_present:
                # Remap selected FOMOD files to usable paths - note fm_dict may
                # map to >1 output file
                files_to_process = fm_dict[full]
            else:
                files_to_process = [full_rel]
            for file_relative in files_to_process:
                fileLower = file_relative.lower()
                sub = ''
                in_game_dir = False
                # Complex archive; skip the logic if FOMOD mode is active
                # (since sub-package selection doesn't (currently) work in
                # FOMOD mode anyways)
                if complex_subs:
                    split = file_relative.split(os_sep, 1)
                    if len(split) > 1:
                        # redefine file, excluding the sub-package directory
                        sub,file_relative = split
                        fileLower = file_relative.lower()
                        if fileLower.startswith(Installer._silentSkipsStart):
                            continue # skip sub-package level '--', etc
                if fileLower.startswith(data_start): # '' if laid out for Data
                    file_relative = file_relative[len(data_start):]
                    fileLower = fileLower[len(data_start):]
                    if data_start and fileLower.startswith(
                            Installer._silentSkipsStart):
                        continue # skip Data folder level '--', etc
                elif not (fileLower.startswith(data_dirs) or fileLower in
                          ('wizard.txt', 'package.txt', 'package.jpg') or
                          os_sep not in fileLower and fileLower.endswith(
                              data_exts)): # those are not for the game dir
                    # relpath, as the game folder may be many folders up and
                    # the key must be the one the path of the file gives back
                    # - there is none if Data is on another drive
                    dest = os.path.normpath(os.path.join(game_dir,
                                                         file_relative))
                    in_game_dir = same_drive and dest.startswith(game_dir)
                    file_relative = os.path.relpath(dest, mods_dir) if \
                        in_game_dir else os.curdir
                    if file_relative == os.curdir: # or named as Data itself
                        skipDirFilesAdd(full)
                        continue
                    fileLower = file_relative.lower()
                if complex_subs: # nested to keep the diff small
                    if not self.sub_active.get(sub):
                        if sub == '':
                            skipDirFilesAdd(file_relative)
                        elif data_start and sub not in self.sub_active:
                            skipDirFilesAdd(full) # no sub-package, tell so
                        # Run a modified version of the normal checks, just
                        # looking for esp's for the wizard espmMap, wizard.txt
                        # and readme's
                        rootLower,fileExt = splitExt(fileLower)
                        rootLower = rootLower.split(os_sep, 1)
                        if len(rootLower) == 1: rootLower = ''
                        else: rootLower = rootLower[0]
                        skip = True
                        sub_esps = espmMap[sub] # add sub key to the espmMap
                        if fileLower == 'wizard.txt':
                            self.hasWizard = full
                            skipDirFilesDiscard(file_relative)
                            continue
                        elif fileExt == defaultExt and (
                                fileLower[-7:-3] == '-bcf' or
                                '-bcf-' in fileLower):
                            self.hasBCF = full
                            skipDirFilesDiscard(file_relative)
                            continue
                        elif fileExt in docExts and sub == '':
                            skipDirFilesDiscard(file_relative)
                            skip = False
                        elif fileLower in bethFiles:
                            self.hasBethFiles = True
                            skipDirFilesDiscard(file_relative)
                            skipDirFilesAdd(_('[Vanilla Content]') + ' ' +
                                            file_relative)
                            continue
                        elif not rootLower and fileExt in plugin_extensions:
                            #--Remap plugins as defined by the user
                            if file_relative in self._remaps:
                                file_relative = self._remaps[file_relative]
                                # No need to update fileLower, will skip
                            else:
                                file_relative = FName(file_relative)
                            ##: do we need this test? see also _remap_espms
                            if file_relative not in sub_esps:
                                sub_esps.append(file_relative)
                            ##: _remap_espms adds also to self.espms - should we do this here too?
                        if skip:
                            continue
                # Add sub key to the espmMap, needed in belt
                espmMap.setdefault(sub, [])
                rootLower,fileExt = splitExt(fileLower)
                rootLower = rootLower.split(os_sep, 1)
                if len(rootLower) == 1:
                    rootLower = ''
                else:
                    rootLower = rootLower[0]
                #--Skips
                for lam in skips:
                    if lam(fileLower):
                        _out = True
                        break
                else:
                    _out = False
                if _out:
                    continue
                dest = None # destination of the file relative to the Data/ dir
                # process attributes and define destination for docs and images
                # (if not skipped globally)
                if fileExt in iprocess:
                    # we don't use EAFP in case a KeyError is raised in callee
                    dest = iprocess[fileExt](
                        self, fileLower, full, fileExt, file_relative, sub)
                    if dest is None:
                        continue
                if fm_active and not fm_present:
                    # Pretend all unselected FOMOD files don't exist, but only
                    # after giving them a chance to process up above - that way
                    # packages that include both a wizard and an FOMOD
                    # installer will work (as well as BCFs)
                    continue
                if fileExt in global_skip_ext: # docs/imgs treated above
                    continue
                #--Noisy skips
                if fileLower in bethFiles:
                    self.hasBethFiles = True
                    if bethFilesSkip:
                        skipDirFilesAdd(_('[Vanilla Content]') + ' ' + full)
                        continue
                elif (not hasExtraData and rootLower and
                      rootLower not in dataDirsPlus):
                    skipDirFilesAdd(full)
                    continue
                elif hasExtraData and rootLower and rootLower in dataDirsMinus:
                    skipDirFilesAdd(full)
                    continue
                elif fileExt in __skip_exts:
                    skipExtFilesAdd(full)
                    continue
                # handle execs last - we only ask about those we would install
                if fileExt in Installer._executables_process and \
                        Installer._executables_process[fileExt](checkOBSE,
                            fileLower, full, archiveRoot, cached_size, crc):
                    continue
                #--Remap docs, strings
                if dest is None: dest = file_relative
                dest = self._remap_files(dest, fileLower, rootLower, fileExt,
                    file_relative, data_sizeCrc, archiveRoot, language_lower,
                    redirect_scripts)
                if in_game_dir: # the Data scan won't find those
                    InstallersData.overridden_skips.add(CIstr(dest))
                # On a drive, rooted or with a '..' - it would leave Data
                elif (os.path.splitdrive(dest)[0] or dest.startswith(os_sep) or
                        os.pardir in dest.split(os_sep)):
                    skipDirFilesAdd(full)
                    continue
                if fileExt in commonlyEditedExts:
                    ##: will track all the txt files in Docs/
                    InstallersData.track(bass.dirs['mods'].join(dest))
                #--Save
                data_sizeCrc[dest] = (cached_size, crc)
                dest_src[dest] = full
                unSize += cached_size
        self.unSize = unSize
        (self.ci_dest_sizeCrc, old_sizeCrc) = (data_sizeCrc, self.ci_dest_sizeCrc)
        #--Update dirty?
        if self.is_active and data_sizeCrc != old_sizeCrc:
            dirty_sizeCrc = self.dirty_sizeCrc
            for filename,sizeCrc in old_sizeCrc.items():
                if filename not in dirty_sizeCrc and sizeCrc != data_sizeCrc.get(filename):
                    dirty_sizeCrc[filename] = sizeCrc
        #--Done (return dest_src for install operation)
        return dest_src

    def _detect_structure(self, _os_sep=os_sep, skips_start=_silentSkipsStart):
        """Find the root path of the package, its BAIN type and sub-packages.
        hasExtraData is *not* taken into account."""
        # Sort file names as (dir_path, filename) pairs
        self.fileSizeCrcs.sort(key=lambda x: x[0].lower().rpartition(_os_sep))
        data_dirs, top_exts = self.dataDirsPlus, self._top_files_extensions
        if game_dir_layout := self.extras_dict.get('game_dir_layout'):
            data_dirs = {*data_dirs, *bush.game.Bain.game_dir_dirs,
                         bush.game.mods_dir_path[0].lower()}
            top_exts = (*top_exts, *self._executables_ext)
        #--The root path is the folders that all files are in, up to the first
        # one we know: a Data sub-folder, fomod (this is a scattered package)
        # or the Data folder itself, except if it is the outermost one
        root_path = '' # keeps case
        for full, _size, _crc in self.fileSizeCrcs:
            if full.lower().startswith(skips_start): continue
            root_path = root_path or full[:full.rfind(_os_sep) + 1]
            while not full.startswith(root_path): # drop its last folder
                root_path = root_path[:root_path.rfind(_os_sep, 0, -1) + 1]
            if not root_path: break # at once for top files - they sort first
        root_dirs = root_path.split(_os_sep)
        for dex, root_dir in enumerate(map(str.lower, root_dirs)):
            if root_dir in data_dirs or root_dir == 'fomod' or (
                    dex and root_dir == bush.game.mods_dir_path[-1].lower()):
                root_path = _os_sep.join((*root_dirs[:dex], ''))
                break
        self.extras_dict['root_path'] = root_path
        self.fileRootIdex = len(root_path)
        #--The type and the sub-packages
        def _is_data(parts, valid_exts):
            """Check if a file with those path parts belongs in Data."""
            return parts[0] in data_dirs if parts[1:] else parts[0].endswith(
                valid_exts)
        # We want to allow top-level docs files in sub-packages, but we don't
        # want them to invalidate a type 2 package
        sub_exts = (*top_exts, *self.docExts)
        module_config = os.path.join('fomod', 'moduleconfig.xml')
        has_module_config, subs = False, {}
        for full, _size, _crc in self.fileSizeCrcs:
            if not full.startswith(root_path): continue
            full = full[len(root_path):]
            if (full_lower := full.lower()).startswith(skips_start): continue
            has_module_config |= full_lower.endswith(module_config)
            top_dir, *sub_parts = frags_lower = full_lower.split(_os_sep)
            if _is_data(frags_lower, top_exts):
                # Data files/dirs are not allowed next to sub-packages
                self.bain_type, subs = 1, {}
                break
            if top_dir and top_dir not in subs and sub_parts and _is_data(
                    sub_parts, sub_exts):
                subs[top_dir] = FName(full.split(_os_sep, 1)[0])
        else: # scattered, if we've got an FOMOD to guide us
            self.bain_type = 2 if subs else 3 if has_module_config else (
                1 if game_dir_layout else 0) # installs as it is laid out
        # The check marks go by name, else (renamed? BCF?) by position. A
        # single sub-package is always active - a complex/simple package
        subs = sorted(subs.values())
        by_position = dict(zip(subs, self.sub_active.values())) if len(
            subs) == len(self.sub_active) else {}
        self.sub_active = FNDict((sub, len(subs) == 1 or self.sub_active.get(
            sub, by_position.get(sub, False))) for sub in subs)

    def _remap_files(self, dest, fileLower, rootLower, fileExt, file_relative,
            data_sizeCrc, archiveRoot, language_lower, redirect_scripts):
        """Renames and redirects files to other destinations in the Data
        folder."""
        # Redirect docs to the Docs folder
        if rootLower in self.screenshot_dirs:
            dest = os_sep.join((u'Docs', file_relative[len(rootLower) + 1:]))
        # Rename strings files if the option is set
        elif (language_lower and fileExt in self._strings_extensions
              and fileLower.startswith(u'strings' + os_sep)):
            langSep = fileLower.rfind(u'_')
            extSep = fileLower.rfind(u'.')
            lang = fileLower[langSep + 1:extSep]
            if lang != language_lower:
                dest = ''.join((file_relative[:langSep], '_', lang,
                                file_relative[extSep:]))
                # Check to ensure not overriding an already provided language
                # file for that language
                if dest in data_sizeCrc:
                    dest = file_relative
        # Redirect script files that are in the wrong place
        elif redirect_scripts and fileExt in bush.game.Psc.source_extensions:
            for old_dir, new_dir in bush.game.Psc.source_redirects.items():
                if fileLower.startswith(old_dir + os_sep):
                    # Note us keeping the path separator in via slicing
                    dest = new_dir + fileLower[len(old_dir):]
                    break
        elif rootLower in self.dataDirsPlus: ##: needed?
            pass
        elif not rootLower:
            if fileLower == u'package.jpg':
                dest = self.packagePic = u''.join(
                    (u'Docs' + os_sep, archiveRoot, u'.package.jpg'))
            elif fileExt in _bain_image_exts:
                dest = os_sep.join(('Docs', file_relative))
        return dest

    def refreshStatus(self, installersData):
        """Updates missingFiles, mismatchedFiles and status.
        Status:
        30: installed (green)
        20: mismatches (yellow)
        10: mismatches (orange)
        0: unconfigured (white)
        -10: missing files (red)
        -20: bad type (grey)
        """
        data_sizeCrc = self.ci_dest_sizeCrc
        get_cached = installersData.data_sizeCrcDate.get
        missing = self.missingFiles
        mismatched = self.mismatchedFiles
        underrides = set()
        inst_status = 0
        missing.clear()
        mismatched.clear()
        if not self.has_recognized_structure: # markers also (bain_type = 0)
            inst_status = -20
        elif data_sizeCrc:
            ci_underrides_sizeCrc = installersData.ci_underrides_sizeCrc
            for filename,sizeCrc in data_sizeCrc.items():
                sizeCrcDate = get_cached(filename)
                if not sizeCrcDate:
                    missing.add(filename)
                elif sizeCrc[0] != sizeCrcDate[0] or sizeCrc[1] != sizeCrcDate[
                    1]: mismatched.add(filename)
                if sizeCrc == ci_underrides_sizeCrc.get(filename):
                    underrides.add(filename)
            if missing: inst_status = -10
            elif any(ModInfos.check_filename(str(f)) for f in mismatched):
                inst_status = 10
            elif mismatched: inst_status = 20
            else: inst_status = 30
        #--Clean Dirty
        dirty_sizeCrc = self.dirty_sizeCrc
        for filename, sizeCrc in list(dirty_sizeCrc.items()):
            sizeCrcDate = get_cached(filename)
            if (not sizeCrcDate or sizeCrc != sizeCrcDate[:2] or
                sizeCrc == data_sizeCrc.get(filename)
                ):
                del dirty_sizeCrc[filename]
        #--Done
        changed = self.status != inst_status or self.underrides != underrides
        self.status, self.underrides = inst_status, underrides
        return changed

    def format_item(self, idata, item_format): ##: add more mouse texts
        #--Text
        item_format.text_key = ('default.text' if self.has_recognized_structure
                                else 'installers.text.invalid')
        if self.is_complex_package and len(self.sub_active) != 1:
            # 1 sub-package would be a Complex/Simple package
            item_format.text_key = 'installers.text.complex'
        #--Background
        mouse_text = ''
        if self.skipDirFiles:
            item_format.back_key = 'installers.bkgd.skipped'
            mouse_text = _('Some files present in the package will not be '
                           'installed. This can sometimes be fixed with Has '
                           'Extra Directories.')
        if self.dirty_sizeCrc:
            item_format.back_key = 'installers.bkgd.dirty'
            mouse_text = _('Needs Annealing due to a change in configuration.')
        elif self.underrides:
            item_format.back_key = 'installers.bkgd.outOfOrder'
            mouse_text = _('Needs Annealing due to a change in Install Order.')
        idata.mouseTexts[self.fn_key] = mouse_text

    #--Utility methods --------------------------------------------------------
    def packToArchive(self, project, fn_archive, isSolid, blockSize,
                      progress=None, release=False):
        """Packs project to build directory. Release filters out development
        material from the archive. Needed for projects and to repack archives
        when syncing from Data."""
        if not self.num_of_files: return
        outDir = bass.dirs['installers']
        #--Dump file list
        with TempFile(temp_prefix='temp_list', temp_suffix='.txt') as tl:
            with open(tl, 'w', encoding='utf-8') as out:
                if release:
                    out.write('*thumbs.db\n')
                    out.write('*desktop.ini\n')
                    out.write('*meta.ini\n')
                    out.write('--*\\')
            compress7z(outDir.join(fn_archive), outDir.join(project), progress,
                       is_solid=isSolid, temp_list=tl, blockSize=blockSize)

    def get_conflict_report(self, list_overrides, act_bsas):
        """Return report of overrides for display on conflicts tab.

        :param list_overrides: only list underrides if False.
        :param act_bsas: active bsa load order or None - see __find_conflicts
        :return: A string containing the printable report of all conflicts."""
        return '' # nothing to report for markers

class _InstallerPackage(Installer, AFileInfo):
    """Installer that corresponds to a file system node (archive or folder)."""

    def __init__(self, fn_key, *, load_cache=False, par_dir=None,
                 copy_from=None, **kwargs):
        super().__init__(fn_key) # will call Installer -> ListInfo __init__
        self._file_key = (par_dir or bass.dirs['installers']).join(self.fn_key)
        if load_cache: # load from disc, useful when adding a new installer
            AFile.__init__(self, self._file_key, **kwargs)
        if copy_from:
            atts = Installer.persistent[1:] # drop fn_key
            for att in *atts, *Installer.volatile:
                setattr(self, att, copy.copy(getattr(copy_from, att)))

    def _reset_cache(self, stat_tuple=None, **kwargs):
        """Extract file/size/crc and BAIN structure info from installer."""
        try:
            self._fs_refresh(kwargs.pop('progress', bolt.Progress()),
                             stat_tuple or self._stat_tuple(), **kwargs)
        except InstallerArchiveError:
            # size, modified and some of fileSizeCrcs may be set
            self.bain_type = -1
            return bolt.LowerDict()
        self._detect_structure()
        return self.refreshDataSizeCrc()

    def _fs_refresh(self, progress, stat_tuple, **kwargs):
        """Refresh fileSizeCrcs, fsize, and ftime from source
        archive/directory. Only called in _reset_cache. kwargs:
            - recalculate_project_crc: only used in InstallerProject override
        """
        raise NotImplementedError

    #--ABSTRACT ---------------------------------------------------------------
    def install(self, destFiles: set[CIstr], progress, *, rui_data,
                uninstalled=(), **kwargs):
        """Install specified files to Data directory."""
        dest_src = self.refreshDataSizeCrc(True)
        dest_src = {k: v for k, v in dest_src.items() if k in destFiles}
        if not dest_src:
            return
        progress = progress if progress else bolt.Progress()
        srcDirJoin, subprogressPlus, unpackDir = self._install_source_args(
            dest_src, progress)
        # Filesystem install, unpackDir is not None only for archives
        data_sizeCrcDate_update = bolt.LowerDict()
        data_sizeCrc = self.ci_dest_sizeCrc
        stores = data_tracking_stores()
        idata = self.instData
        sources_dests = defaultdict(set)
        join_data_dir = bass.dirs[u'mods'].join
        dest_to_store = {}
        for dest, src in dest_src.items():
            dest_size, crc = data_sizeCrc[dest]
            # Work with ghosts lopped off internally and check the destination,
            # since plugins may have been renamed
            for store in stores:
                if path_fn := store.data_path_to_info(dest, get_dest_paths=True):
                    dest_path, fname_key = path_fn
                    dest_to_store[dest] = store, fname_key
                    break
            else:
                dest_path = join_data_dir(dest)
                # Keep what we overwrite in the game folder, for uninstall to
                # put it back - unless a package put it there (also us, if our
                # last uninstall was cut short). The first copy stays while a
                # package is installed over it and the next ones (edited?) go
                # next to it, with their crc in the name. Except for
                # executables: a game update replaced those
                if dest.startswith(_out_of_data) and dest_path.is_file():
                    bak = idata.game_dir_backup(dest_path)
                    kept = bak.exists() and (bak.psize, bak.crc)
                    installed = [pkg.ci_dest_sizeCrc.get(dest) for pkg in idata
                        .values() if pkg.is_active or pkg in uninstalled]
                    edited = any(installed) and kept and (
                        dest_path.cext not in self._executables_ext)
                    if idata.data_sizeCrcDate.get(dest, ())[:2] not in (kept,
                          kept and (dest_size, crc), *installed, *(
                          p.dirty_sizeCrc.get(dest) for p in idata.values())):
                        if edited:
                            bak = f'{bak.sroot} {dest_path.crc:08X}{bak.ext}'
                        elif kept: # may be the original, set it aside
                            env.move_to(bak,
                                f'{bak.sroot} {kept[1]:08X}{bak.ext}')
                        env.copy_to(dest_path, bak)
            data_sizeCrcDate_update[dest] = [dest_size, crc, dest_path]
            sources_dests[srcDirJoin(src)].add(dest_path)
            subprogressPlus()
        #--Now Move
        try:
            if data_sizeCrcDate_update:
                fs_operation = env.shellMove if unpackDir else env.shellCopy
                fs_operation(sources_dests, progress.getParent())
        except: # skipped, canceled or failed - some of the files are there
            idata.update_data_SizeCrcDate(data_sizeCrcDate_update)
            # If inactive, the next install takes our files for the user's
            self.is_active |= any(d.startswith(_out_of_data) and
                idata.data_sizeCrcDate.get(d, ())[:2] == data_sizeCrc[d]
                for d in data_sizeCrcDate_update)
            raise
        finally: # clean up unpack dir if we're an archive
            if unpackDir:
                cleanup_temp_dir(unpackDir)
        #--Update Installers data
        idata_data_scd = idata.data_sizeCrcDate
        from ..bosh import modInfos
        for dest, (s, c, dest_path) in data_sizeCrcDate_update.items():
            d = dest_path.mtime # update mtime after copy/move ##:(241) needed or use cached value?
            if st_fn := dest_to_store.get(dest):
                rin: dict = {'extra_attrs': {st_fn[1]: (
                    at := {'installer': str(self.fn_key)})}}
                if (st := st_fn[0]) is modInfos:
                    rin['ghosts'] = True
                    at.update({'crc': c, 'crc_mtime': d, 'crc_size': s,
                               'mergeInfo': None})
                rui_data[st] |= RefrIn.from_tabled_infos(st, **rin)
            idata_data_scd[dest] = (s, c, d)

    def _install_source_args(self, dest_src, progress):
        raise NotImplementedError

    def list_package(self, log):
        raise NotImplementedError

    def sync_from_data(self, delta_files: set[CIstr], progress, archive_name):
        """Updates this installer according to the specified files in the Data
        directory.

        :param delta_files: The missing or mismatched files to sync.
        :param progress: A progress dialog to use when syncing.
        :param archive_name: only for rar archives, the 7z output filename."""
        raise NotImplementedError

    def _do_sync_data(self, proj_dir, delta_files: set[CIstr], progress):
        """Performs a Sync From Data on the specified project directory with
        the specified missing or mismatched files."""
        data_dir_join = bass.dirs[u'mods'].join
        norm_ghost_get = Installer.getGhosted().get
        upt_numb = del_numb = 0
        proj_dir_join = proj_dir.join
        progress.setFull(len(delta_files))
        for rel_src, rel_dest in self.refreshDataSizeCrc().items():
            if rel_src not in delta_files: continue
            progress(del_numb + upt_numb,
                     _('Syncing from %(data_folder)s folder…') % {
                         'data_folder': bush.game.mods_dir_name} + f'\n{rel_src}')
            full_src = data_dir_join(norm_ghost_get(rel_src, rel_src))
            full_dest = proj_dir_join(rel_dest)
            if not full_src.exists():
                full_dest.remove()
                del_numb += 1
            else:
                env.copy_to(full_src, full_dest)
                upt_numb += 1
        if upt_numb or del_numb:
            # Remove empty directories from project directory
            _remove_empty_dirs(proj_dir)
        return upt_numb, del_numb

    def _open_txt_file(self, rel_path): raise NotImplementedError
    def open_readme(self): self._open_txt_file(self.hasReadme)
    def open_wizard(self): self._open_txt_file(self.hasWizard)
    def open_fomod_conf(self): self._open_txt_file(self.has_fomod_conf)

    def _make_wizard_file_dir(self, wizard_file_name, progress):
        """Abstract method that should return a directory containing the
        specified wizard file and all files needed to run it.
        :param progress: only used for archives where we unpack to dir."""
        raise NotImplementedError

    def get_wizard_file_dir(self, progress):
        """Return a path to a directory containing all files needed for a
        BAIN wizard to run."""
        return self._make_wizard_file_dir(self.hasWizard, progress)

    def get_fomod_file_dir(self, progress):
        """Return a path to a directory containing all files needed for an
        FOMOD to run."""
        return self._make_wizard_file_dir(self.has_fomod_conf, progress)

    def writable_archive_name(self): return self.fn_key

    def get_conflict_report(self, list_overrides, act_bsas):
        if not any(confs := self.__find_conflicts(list_overrides, act_bsas)):
            return ''
        lower_loose, higher_loose, lower_bsa, higher_bsa = confs
        # Generate report
        buff = io.StringIO()
        # Print BSA conflicts
        if act_bsas is not None:
            buff.write(f'= {_("Active BSA Conflicts")} {"=" * 40}\n\n')
            # Print partitions - bsa loading order NOT installer order
            c_t = ((c, t) for c, t in ((lower_bsa, _('Lower Loading BSAs')),
                    (higher_bsa, _('Higher Loading BSAs'))) if c)
            for conflicts, title in c_t:
                buff.write(f'= {title} {"=" * 40}\n')
                for b_inf, inst, confls in conflicts:
                    buff.write(f'{b_inf.load_str(inst)}\n')
                    buff.write('\n'.join(bolt.sortFiles(confls)) + '\n\n')
            buff.write(f'= {_("Loose File Conflicts")} {"=" * 36}\n\n')
        # Print loose file conflicts
        for conflicts, title in (t for t in ((lower_loose, _('Lower')),
                                 (higher_loose, _('Higher'))) if t[0]):
            buff.write(f'= {title} {"=" * 40}\n')
            for inst_, confls in conflicts:
                buff.write(f'=={inst_.order:d}== {inst_}\n')
                for src_file in bolt.sortFiles(confls):
                    oldName = inst_.getEspmName(src_file)
                    buff.write(oldName)
                    if oldName != src_file:
                        buff.write(' -> ')
                        buff.write(src_file)
                    buff.write('\n')
                buff.write('\n')
        return buff.getvalue()

    def __find_conflicts(self, list_overrides, active_bsas):
        """Return all conflicts filtering them by BSA (if enabled by the
        user) or loose file and whether they load lower or higher than us.

        :param list_overrides: Whether to also list overrides (True) or only
            underrides (False).
        :param active_bsas: active bsas load order dict, sorted by load order
        :return: Four lists corresponding to the lower loose, higher loose,
            lower BSA and higher BSA conflicts. If BSA conflicts are not
            enabled, the last two will be empty."""
        src_sizeCrc = self.ci_dest_sizeCrc
        mismatched = src_sizeCrc if list_overrides else {x: src_sizeCrc[x]
            for x in self.underrides}  # ci_dest_sizeCrc >= underrides
        # empty sizeCrc means no conflicts - else see if we need to check bsas
        if not mismatched and (list_overrides or not active_bsas):
            return [], [], [], []
        out = [lower_loose := [], higher_loose := [], lower_bsa := [],
               higher_bsa := []]
        srcOrder = self.order
        li_pairs = [*self.instData.sorted_values()] # index == installer order
        low, hi = ([(dsc, v) for v in li if (dsc := v.ci_dest_sizeCrc)] for li
                   in (li_pairs[:srcOrder], li_pairs[srcOrder + 1:]))
        # note include_lower is used for bsa load order in bsa conflicts not
        # installer order!
        include_inactive, include_lower = (list_overrides and
            bass.settings[f'bash.installers.conflictsReport.{sett}']
            for sett in ('showInactive', 'showLower'))
        # Calculate loose conflicts
        conflicts = low if include_lower else [], hi
        if not include_inactive:
            conflicts = ((p for p in li if p[1].is_active) for li in conflicts)
        for li, conflict_type in zip(conflicts, (lower_loose, higher_loose)):
            for inst_sc, inst in li:
                if confls := {x for x, y in mismatched.items() if
                              inst_sc.get(x, y) != y}:
                    conflict_type.append((inst, confls))
        if not active_bsas: ##: Add support for showing inactive BSA conflicts
            return out
        # Heuristics to assign owner installer to the bsas. First check
        # installer attribute - note we'll filter out source installer bsas
        bsa_owner = {b: self.instData.get(b.get_table_prop(
            'installer', ''), '') for b in active_bsas} # copy active bsas
        # Map src active BSAs' assets to the load order of the (highest
        # loading) BSA that contains the asset. There's generally only one for
        # Skyrim and older, one or two for SSE and any number of BSAs for FO4
        src_asset_to_bsa_ord = {}
        for b in reversed(self.__filter_installer_bsas(bsa_owner)):
            del bsa_owner[b]
            try:
                b_assets = b.assets - src_asset_to_bsa_ord.keys()
            except BSAError:
                _parse_error(b, self)
                continue
            for b_asset in b_assets:
                src_asset_to_bsa_ord[b_asset] = active_bsas[b]
        if not src_asset_to_bsa_ord: # no active BSAs in src_installer
            return out
        # then try to assign the highest loading active installer for the
        # remaining bsas - we should rather be using crc/size as in
        # inst.ci_dest_sizeCrc[binf.fn_key] == (binf.fsize, binf.crc)
        remaining = {b for b, own in bsa_owner.items() if not own}
        for _inst_sc, inst in chain(*map(reversed, (hi, low))):
            for binf in inst.__filter_installer_bsas(remaining):
                # tentatively assign the highest loading inactive installer
                if not inst.is_active:
                    bsa_owner.setdefault(binf, inst)
                    continue # keep looking for an active one
                remaining.remove(binf)
                bsa_owner[binf] = inst
        if not include_inactive: # drop bsas assigned an inactive installer
            bsa_owner = {b: inst for b, inst in bsa_owner.items() if
                         not inst or inst.is_active}
        # Calculate all conflicts and save them in lower_bsa and higher_bsa
        for b_inf, inst in bsa_owner.items(): # ordered in acscending b_ord
            b_ord = active_bsas[b_inf]
            try: # conflicting assets from this installer active bsas
                confls = b_inf.assets & src_asset_to_bsa_ord.keys()
                confls = {c: o for c in confls if
                          (o := src_asset_to_bsa_ord[c]) != b_ord}
            except BSAError:
                _parse_error(b_inf)
                continue
            if confls:
                if higher_result := {c for c, src_ord in confls.items() if
                                     b_ord > src_ord}:
                    higher_bsa.append((b_inf, inst, higher_result))
                if include_lower:
                    if lower_result := confls.keys() - higher_result:
                        lower_bsa.append((b_inf, inst, lower_result))
        return out

    def __filter_installer_bsas(self, active_bsas):
        return [k for k in active_bsas if k.fn_key in self.ci_dest_sizeCrc]

#------------------------------------------------------------------------------
class InstallerMarker(Installer):
    """Represents a marker installer entry."""
    type_string = _('Marker')
    _is_filename = False
    is_marker = True

    @staticmethod
    def _new_name(base_name, count):
        return FName( f'=={base_name.strip("=")}{f" ({count})"}==')

    def named_as(self, new_name):
        return f'{new_name}' == f'{self.fn_key}' # allow change of case

    @classmethod
    def rename_area_idxs(cls, text_str, start=0, stop=None):
        """Markers, change the selection to not include the '=='."""
        if text_str[:2] == text_str[-2:] == u'==':
            return 2, len(text_str) - 2
        return 0, len(text_str)

    def _set_defaults(self):
        super()._set_defaults()
        self.ftime = time.time()

    @property
    def num_of_files(self): return -1

    @staticmethod
    def number_string(number, marker_string=u''): return marker_string

    def size_string(self): return u''

    def size_info_str(self): return _('Size: N/A')

    def structure_string(self): return _('Structure: N/A')

    def log_package(self, log, showInactive):
        log(f'{f"{self.order:03d}"} - {self.fn_key}')

    def format_item(self, idata, item_format):
        item_format.text_key = 'installers.text.marker'
        idata.mouseTexts[self.fn_key] = _('Marker Package. Use for grouping '
                                          'installers together')

#------------------------------------------------------------------------------
class InstallerArchive(_InstallerPackage):
    """Represents an archive installer entry."""
    type_string = _('Archive')
    is_archive = True
    file_exts = readExts

    def size_info_str(self):
        if self.isSolid:
            if self.blockSize:
                sSolid = _('Solid, Block Size: %(block_size)s') % {
                    'block_size': f'{self.blockSize}MB'}
            elif self.blockSize is None:
                sSolid = _('Solid, Block Size: Unknown')
            else:
                sSolid = _('Solid, Block Size: 7z Default')
        else:
            sSolid = _('Non-solid')
        return _('Size: %(package_size)s (%(package_solid)s)') % {
            'package_size': self.size_string(), 'package_solid': sSolid}

    #--File Operations --------------------------------------------------------
    def _fs_refresh(self, progress, stat_tuple, **kwargs):
        """Refresh fileSizeCrcs, fsize, ftime, crc, isSolid from archive."""
        #--Basic file info
        super(Installer, self)._reset_cache(stat_tuple)
        #--Get fileSizeCrcs
        fileSizeCrcs = self.fileSizeCrcs = []
        self.isSolid = False
        filepath = listed_size = listed_crc = isdir_ = cumCRC = 0
        def _parse_archive_line(key, value):
            nonlocal filepath, listed_size, listed_crc, isdir_, cumCRC
            if   key == u'Solid': self.isSolid = (value[0] == u'+')
            elif key == u'Path': filepath = value
            elif key == u'Size': listed_size = int(value)
            elif key == u'Attributes': isdir_ = value and (u'D' in value)
            elif key == u'CRC' and value: listed_crc = int(value,16)
            elif key == u'Method':
                if filepath and not isdir_ and filepath != \
                        self.abs_path.s:
                    fileSizeCrcs.append((filepath, listed_size, listed_crc))
                    cumCRC += listed_crc
                filepath = listed_size = listed_crc = isdir_ = 0
        try:
            list_archive(self.abs_path, _parse_archive_line)
            self.crc = cumCRC & 0xFFFFFFFF
        except:
            archive_msg = f"Unable to read archive '{self.abs_path}'."
            deprint(archive_msg, traceback=True)
            raise InstallerArchiveError(archive_msg)

    def unpackToTemp(self, fileNames, progress=None, recurse=False):
        """Extract specified files from archive to a temporary directory.
        progress will be zeroed so pass a SubProgress in. Returns the path of
        the temporary directory the files were extracted to, the caller is
        responsible for cleaning it up.

        :param fileNames: File names (not paths)."""
        if not fileNames:
            raise ArgumentError(f'No files to extract for {self}.')
        if progress:
            progress.state = 0
            progress.setFull(len(fileNames))
        with TempFile(temp_prefix='temp_list', temp_suffix='.txt') as tl:
            with open(tl, 'w', encoding='utf8') as out:
                out.write('\n'.join(fileNames))
            unpack_dir = new_temp_dir(bolt_path=True)
            extract7z(self.abs_path, unpack_dir, progress,
                recursive=recurse, filelist_to_extract=tl)
        return unpack_dir

    def _install_source_args(self, dest_src, progress):
        #--Extract
        progress(0, ('%s\n' % self) + _('Extracting files…'))
        unpackDir = self.unpackToTemp(list(dest_src.values()),
                                      SubProgress(progress, 0, 0.9))
        #--Rearrange files
        progress(0.9, ('%s\n' % self) + _('Organizing files…'))
        srcDirJoin = unpackDir.join
        subprogress = SubProgress(progress, 0.9, 1.0)
        subprogress.setFull(len(dest_src))
        subprogressPlus = subprogress.plus
        return srcDirJoin, subprogressPlus, unpackDir

    def unpackToProject(self, project, progress):
        """Unpacks archive to build directory."""
        files = bolt.sortFiles([x[0] for x in self.fileSizeCrcs])
        if not files: return 0
        #--Clear Project
        destDir = bass.dirs[u'installers'].join(project)
        destDir.rmtree(safety=u'Installers')
        #--Extract
        progress(0, f'{project}\n' + _('Extracting files…'))
        unpack_dir = self.unpackToTemp(files, SubProgress(progress, 0, 0.9))
        #--Move
        progress(0.9, f'{project}\n' + _('Moving files…'))
        count = 0
        tempDirJoin = unpack_dir.join
        destDirJoin = destDir.join
        for file_ in files:
            srcFull = tempDirJoin(file_)
            destFull = destDirJoin(file_)
            try:
                env.move_to(srcFull, destFull)
                count += 1
            except StateError: # Path does not exist
                pass
        cleanup_temp_dir(unpack_dir)
        return count

    def list_package(self, log):
        list_text = []
        filepath = u''
        def _parse_archive_line(key, value):
            nonlocal filepath
            if key == u'Path':
                filepath = value
            elif key == u'Attributes':
                list_text.append(  # attributes may be empty
                    (f'{filepath}', value and (u'D' in value)))
            elif key == u'Method':
                filepath = u''
        list_archive(self.abs_path, _parse_archive_line)
        list_text.sort()
        #--Output
        for node, isdir_ in list_text:
            log(u'  ' * node.count(os_sep) + os.path.split(node)[1] + (
                os_sep if isdir_ else u''))

    def _open_txt_file(self, rel_path):
        # Let the atexit handler clean up these temp files. Some editors do
        # not appreciate us pulling the file out from under them and we
        # can't exactly make WB wait for the editor to close
        try:
            unpack_dir = self.unpackToTemp([rel_path])
            unpack_dir.join(rel_path).start()
        except OSError:
            pass

    def _make_wizard_file_dir(self, wizard_file_name, progress):
        with progress(_('Extracting images…'), abort=True) as progress:
            # Extract the wizard, and any images as well
            files_to_extract = [wizard_file_name]
            image_exts = ('bmp', 'jpg', 'jpeg', 'png', 'gif', 'pcx', 'pnm',
                'tif', 'tiff', 'tga', 'iff', 'xpm', 'ico', 'cur', 'ani')
            files_to_extract.extend(x for (x, _s, _c) in self.fileSizeCrcs if
                                    x.lower().endswith(image_exts))
            unpack_dir = self.unpackToTemp(files_to_extract, progress,
                                           recurse=True)
        # Cleaned up by the wizard GUI clients
        return unpack_dir

    def sync_from_data(self, delta_files: set[CIstr], progress, archive_name):
        # Extract to a temp project, then perform the sync as if it were a
        # regular project and finally repack
        unpack_dir = self.unpackToTemp([x[0] for x in self.fileSizeCrcs],
            recurse=True, progress=SubProgress(progress, 0.1, 0.4))
        upt_numb, del_numb = self._do_sync_data(
            unpack_dir, delta_files, progress=SubProgress(progress, 0.4, 0.5))
        self.packToArchive(unpack_dir, archive_name,
                           isSolid=True, blockSize=None,
                           progress=SubProgress(progress, 0.5, 1.0))
        cleanup_temp_dir(unpack_dir)
        return upt_numb, del_numb

    def writable_archive_name(self):
        """Returns a version of the name of this archive with the file
        extension changed to be writable (i.e. zip or 7z), if it isn't
        already."""
        if self.fn_key.fn_ext in archives.writeExts:
            return self.fn_key
        return FName(self.fn_key.fn_body + archives.defaultExt)

#------------------------------------------------------------------------------
class InstallerProject(_InstallerPackage):
    """Represents a directory/build installer entry."""
    type_string = _('Project')
    is_project = True

    @staticmethod
    def _new_name(base_name, count):
        return FName(f'{base_name} ({count})')

    def info_status(self, *, idata):
        return f'{super().info_status(idata=idata)}.dir'

    # AFile API - InstallerProject is a folder not a file, special handling
    def do_update(self, *, force_update=False, **kwargs):
        # refresh projects once on boot, even if skipRefresh is on
        force_update |= not self.project_refreshed
        if not force_update and (self.skipRefresh or not bass.settings[
                'bash.installers.autoRefreshProjects']):
            return False
        kwargs['raise_os_error'] = True # don't call on deleted!
        return super().do_update(force_update=force_update, **kwargs)

    def fs_copy(self, dest_path, **kwargs):
        # does not preserve mtimes so next do_update will return True?
        shutil.copytree(self.abs_path.s, dest_path.s, ##: are .s needed?
                        copy_function=env.copy_or_reflink2)

    def _file_changed(self, stat_tuple):
        """Check if the total size and/or max mod time changed, then check
        the cached mod times/sizes of all files."""
        size_apath_date, proj_size, max_mtime = stat_tuple
        cached = self.src_sizeCrcDate
        return self.ftime != max_mtime or self.fsize != proj_size or \
            cached.keys() != size_apath_date.keys() or any( # keep := below!
                (sap := size_apath_date[k])[0] != s or sap[2] != d for
                k, (s, _c, d) in cached.items())

    @property
    def _null_stat(self): return bolt.LowerDict(), -1, 0.0

    def _stat_tuple(self, cached_stat=None):
        """Return the total project size, the max modification time of the
        files/folders and a dict that maps relative (to the project root) paths
        to size/apath/mtime. The latter should suffice to detect changes but
        max_time and total size are easier to check."""
        size_apath_date, folders_times = _scandir_walk(self.abs_path)
        try:
            max_node_mtime = max(
                chain(folders_times, (v[2] for v in size_apath_date.values())))
        except ValueError: # int(max([]))
            max_node_mtime = 0.0
        return size_apath_date, sum(
            v[0] for v in size_apath_date.values()), max_node_mtime

    def _fs_refresh(self, progress, stat_tuple, *,
                    recalculate_project_crc=False, **kwargs):
        """Refresh src_sizeCrcDate, fileSizeCrcs, fsize, ftime,
        crc from project directory, set project_refreshed to True."""
        #--Scan for changed files
        # populate the project's src_sizeCrcDate with _all_ files present in
        # the project dir. src_sizeCrcDate is then used to populate
        # fileSizeCrcs, used to populate ci_dest_sizeCrc in
        # refreshDataSizeCrc. Compare to InstallersData._refresh_from_data_dir.
        rootName = self.abs_path.stail
        progress = progress if progress else bolt.Progress()
        progress_msg = f"{rootName}\n{_('Scanning…')}\n"
        progress(0, progress_msg)
        progress.setFull(1)
        size_apath_date, proj_size, max_node_mtime = stat_tuple
        if recalculate_project_crc:
            to_calc = size_apath_date
        else:
            oldGet = self.src_sizeCrcDate.get
            to_calc = bolt.LowerDict()
            for k, ls in size_apath_date.items():
                cached_val = oldGet(k)
                if not cached_val or (
                        cached_val[0] != ls[0] or cached_val[2] != ls[2]):
                    to_calc[k] = ls
                else:
                    size_apath_date[k] = cached_val
        #--Update crcs?
        Installer.calc_crcs(to_calc, rootName, size_apath_date, progress)
        self.src_sizeCrcDate = size_apath_date
        #--Done
        self.ftime = max_node_mtime
        self.fileSizeCrcs = [(path, src_size, crc) for path, (src_size, crc,
            _date) in self.src_sizeCrcDate.items()]
        self.fsize = proj_size
        self.crc = sum(tup[2] for tup in self.fileSizeCrcs) & 0xFFFFFFFF
        self.project_refreshed = True

    # Installer API -----------------------------------------------------------
    def _install_source_args(self, dest_src, progress):
        progress.setFull(len(dest_src))
        progress(0, f'{self}\n' + _('Moving files…'))
        progressPlus = progress.plus
        #--Copy Files
        srcDirJoin = self.abs_path.join
        return srcDirJoin, progressPlus, None

    def sync_from_data(self, delta_files: set[CIstr], progress, archive_name):
        return self._do_sync_data(self.abs_path, delta_files, progress)

    def list_package(self, log):
        def walkPath(folder, depth):
            r, folders, files = next(os.walk(folder))
            indent = u' ' * depth
            for f in sorted(files):
                log(f'{indent}{f}')
            for d in sorted(folders):
                log(f'{indent}{d}\\')
                depth += 2
                walkPath(os.path.join(r, d), depth)
                depth -= 2
        walkPath(self.abs_path, 0)

    def _open_txt_file(self, rel_path): self.abs_path.join(rel_path).start()

    def _make_wizard_file_dir(self, wizard_file_name, progress):
        return self.abs_path # Wizard file already exists here

def _bain_op(func):
    """Common refresh logic of InstallerData methods that perform BAIN
    operations."""
    @wraps(func)
    def _modify_data_dir(self: InstallersData, *args, **kwargs):
        if args and args[0] is None:
            args = [self.filterInstallables(self)]
        rui_data = kwargs['rui_data']
        kwargs['cede_ownership'] = cede_ownership = defaultdict(set)
        kwargs['removed_tracked'] = removed_tracked = {s: set() for s in
                                                       data_tracking_stores()}
        kwargs['removed_untracked'] = removed_untracked = set()
        kwargs['spare_copies'] = spare_copies = {}
        # The Data scan won't see a game update - have a look at those files
        self.update_data_SizeCrcDate({ci for ci in (*self.data_sizeCrcDate,
            *self.overridden_skips) if ci.startswith(_out_of_data)})
        self.refresh_ns() # those that changed are not dirty anymore
        try:
            result = func(self, *args, **kwargs)
            ex = None # if an exception is raised we must again check removes
            try:
                # Delete files that no data store cares about
                if removed_untracked:
                    par = p.getParent() if isinstance(p := kwargs['progress'],
                                                      bolt.Progress) else None
                    env.shellDelete(self._determineEmptyDirs( # pass a copy in
                        {*removed_untracked}), parent=par)
                # Delegate deletion of files that data stores care about to
                # those data stores
                for store, removed_files in removed_tracked.items():
                    if removed_files:
                        rui_data[store].del_infos |= store.delete_op(
                            removed_files, recycle=False, do_refr=False)
                for bak, ci_dest in spare_copies.items(): # all went through
                    bak.remove()
                    for package in self.values():
                        package.dirty_sizeCrc.pop(ci_dest, None)
            except (CancelError, SkipError): ex = sys.exc_info()
            except:
                ex = sys.exc_info()
                raise
            finally:
                # _externally_deleted for tracked is updated in store.refresh
                self.notify_external(removed_untracked if not ex else {
                    v for v in removed_untracked if not v.exists()})
            # Update relevant data stores, adding new/refreshing modified files
            for store, refr_in in rui_data.items():
                rui_data[store] = store.refresh(refr_in, unlock_lo=True,
                                                force_update=True)
            self.refreshTracked() # after we notify BAIN in refresh
            # Set the 'installer' column for files that track their owner
            stores = [s for s in removed_tracked if s.tracks_ownership]
            rui_data.update( # cede_ownership might add new stores
                (st, RefrData()) for st in stores if st not in rui_data)
            for ikey, owned_files in cede_ownership.items():
                for owned_path in owned_files:
                    for store in stores:
                        if inf := store.data_path_to_info(owned_path,
                                                          with_corrupted=None):
                            inf.set_table_prop('installer', f'{ikey}')
                            rui_data[store].redraw.add(inf.fn_key)
                            # Each file may only belong to one data store
                            break
            return result
        finally:
            self.refresh_ns()
    return _modify_data_dir

#------------------------------------------------------------------------------
class InstallersData(DataStore):
    """Installers tank data. This is the data source for the InstallersList."""
    # track changes in installed mod inis etc _in the game Data/ dir_ and
    # deletions of mods/INI Tweaks. Keys are absolute paths (so we can track
    # ini deletions from Data/INI Tweaks as well as mods/xmls etc in Data/)
    _miscTrackedFiles = {}
    # we only scan Data dir on first refresh - therefore we need be informed
    # for updates/deletions that happen outside our control - mods/inis/bsas
    _externally_deleted: set[Path] = set()
    _externally_updated: set[Path] = set()
    # cache with paths in Data/ that would be skipped but are not, due to
    # an installer having the override skip etc flag on - when turning the skip
    # off leave the files here - will be cleaned on restart (files will show
    # as dirty till then, but to remove them we should examine all installers
    # that override skips - not worth the hassle)
    overridden_skips: set[CIstr] = set() # populate with CIstr !
    __clean_overridden_after_load = True
    installers_dir_skips = set()
    _file_exts = InstallerArchive.file_exts
    _dir_key = 'installers'
    _last_key = FName('==Last==')
    _files_str = _('Mod Archives')

    def __init__(self):
        super().__init__()
        self.bash_dir.makedirs()
        #--Persistent data
        self.dictFile = bolt.PickleDict(self.bash_dir.join(u'Installers.dat'))
        self.data_sizeCrcDate = bolt.LowerDict()
        from . import converters
        self.converters_data = converters.ConvertersData(bass.dirs['bainData'],
            bass.dirs[u'converters'], bass.dirs[u'dupeBCFs'],
            bass.dirs[u'corruptBCFs'], bass.dirs[u'installers'])
        #--Volatile
        self.ci_underrides_sizeCrc = bolt.LowerDict() # underridden files
        self.hasChanged = False
        self._inst_types = [InstallerArchive, InstallerProject,
                            InstallerMarker]

    @classmethod
    def check_filename(cls, fileName: FName | str, *, _inode=None,
                       with_omods=None, skipstat=None,
                       __skip_prefixes=('bash', '--'), **kwargs):
        sup = super().check_filename(fileName, _inode=_inode, **kwargs)
        if _inode is not None:
            low = fileName.lower()
            if low.startswith(__skip_prefixes):
                return None
            if sup: # a file with correct archive extension, sup is a dict
                next(iter(sup.values()))['is_proj'] = False
            elif sup is False: # not a file
                if _inode.is_dir() and not low in cls.installers_dir_skips:
                    sup = {FName(fileName): {'is_proj': True}}
            elif sup is None: # wrong extension - still check for omods
                if with_omods is not None and os.path.splitext(low)[
                            1] in archives.omod_exts:
                        with_omods.append(FName(fileName))
            if sup:
                st = None if low in skipstat else _inode.stat()
                next(iter(sup.values()))['cached_stat'] = st
        return sup

    def _get_delinfos(self, inodes):
        return {self[k] for k in set(self.ipackages(self)) - inodes.keys()}

    def new_info(self, fileName, progress=None, *, is_proj=True, is_mark=False,
                 install_order=None, do_refresh=True):
        """Create, add to self and return a new _InstallerPackage.
        :param fileName: the filename of the package to create
        :param is_proj: if True create a project, otherwise an archive
        :param is_mark: used to add a marker, progress arguments are ignored
        :param progress: to pass to _InstallerPackage._reset_cache
        :param install_order: if given move the package to this position
        :param do_refresh: if False client should refresh Norm and status
        """
        if is_mark:
            is_proj = 2
            if install_order is None:
                install_order = self.last_marker_order()
        info = self[fileName] = self.get_update_info(FName(fileName),
            is_proj=is_proj, progress=progress)
        if install_order is not None:
            self.moveArchives([fileName], install_order)
        if progress and not is_mark: progress(1.0, _('Done'))
        if do_refresh and not is_mark:
            self.refresh_ns()
        return info

    def factory(self, inst_path, *, is_proj=None, **kwargs):
        h, t = inst_path.headTail
        proj_dex = inst_path.is_dir() if is_proj is None else is_proj
        return self._inst_types[proj_dex](FName(t.s), par_dir=h, **kwargs)

    def refresh(self, *args, **kwargs):
        """Only used in delete/unhide - align with _AFileInfos one."""
        return self.irefresh(*args, **kwargs)

    def irefresh(self, refresh_in: RefrIn | RefrData | bool, *, what,
                 extract_omods=None, progress=None, fullRefresh=False,
                 **kwargs) -> RefrData:
        """Refresh context parameters are used for updating installers. Note
        that if any of those are not None "changed" will be always True,
        triggering the rest of the refreshes in irefresh."""
        from . import modInfos
        changes = not self.dat_loaded
        if fullRefresh: # BAIN uses modInfos crc cache
            sub = SubProgress(progress, 0.0, 0.05) if progress else progress
            modInfos.refresh_crcs(progress=sub)
        progress = progress or bolt.Progress()
        progress(0, _('Scanning Packages…'))
        # Refresh from the store dir (possibly loading Installers.dat). This
        # should not depend on IData caches
        refresh_info = super().refresh(refresh_in, progress=progress,
            extract_omods=extract_omods, # rest is kw_do_upd - see super()
            force_update=fullRefresh, recalculate_project_crc=fullRefresh)
        changes |= bool(refresh_info)
        # Refresh IData caches from the store dir - should not depend on infos
        if 'D' in what:
            changes |= self._refresh_from_data_dir(progress, fullRefresh)
        # Refresh order of installers - will create 'Last' marker if missing
        if 'O' in what or changes:
            order_changed = self.refreshOrder()
            refresh_info.redraw.update(order_changed)
            changes |= bool(order_changed)
        # Update volatile attributes of the loaded infos using data_sizeCrcDate
        # and ci_underrides_sizeCrc caches (calculated from ci_dest_sizeCrc)
        if 'N' in what or changes:
            #--dict mapping all should-be-installed files to their attributes
            norm_sizeCrc = bolt.LowerDict()
            for package in (x for x in self.sorted_values() if x.is_active):
                norm_sizeCrc.update(package.ci_dest_sizeCrc)
            # Populate self.ci_underrides_sizeCrc with all underridden files -
            # files installed in data dir, but from a lower loading installer
            # (or manually)
            ci_underrides_sizeCrc = bolt.LowerDict()
            for path, sizeCrc in norm_sizeCrc.items():
                try:
                    if sizeCrc != (data_sc := self.data_sizeCrcDate[path][:2]):
                        ci_underrides_sizeCrc[path] = data_sc
                except KeyError: pass # file is not installed in data dir
            changes |= self.ci_underrides_sizeCrc != ci_underrides_sizeCrc
            self.ci_underrides_sizeCrc = ci_underrides_sizeCrc
        if 'S' in what or changes: # on boot adds *all* Installers to rdata
            st_changed = {k for k, v in self.items() if v.refreshStatus(self)}
            refresh_info.redraw.update(st_changed)
            changes |= bool(st_changed)
        if 'C' in what or changes:
            self.converters_data.refreshConverters(progress, fullRefresh)
        #--Done
        if changes: self.hasChanged = True
        return refresh_info

    def refresh_ns(self, progress=None):
        self.hasChanged = True # we are called when something did
        self.irefresh(False, what='NS', progress=progress)

    def refresh_n(self):
        self.irefresh(False, what='N')

    def refresh_i(self, archives_list: list):
        # these are in self already, with the settings of their BCF
        self.irefresh(RefrIn.from_tabled_infos(self, {
            k: {} for k in archives_list}), what='I')

    def _load_dat(self, progress=None):
        progress = progress or bolt.Progress()
        progress(0, _('Loading Data…'))
        #734: that's what happens when you pickle non builtins :shrug:
        for clz in self._inst_types:
            setattr(sys.modules['bash.bosh'], clz.__name__, clz)
            clz.__module__ = 'bash.bosh'
        self.dictFile.load()
        pickl_data = self.dictFile.pickled_data
        pickl_data.pop('crc_installer', None) # remove unused dict
        self.converters_data.load()
        self._data = pickl_data.get(u'installers', {})
        if not isinstance(self._data, bolt.FNDict):
            self._data = forward_compat_path_to_fn(self._data)
        pickle = pickl_data.get(u'sizeCrcDate', {})
        self.data_sizeCrcDate = bolt.LowerDict(pickle) if not isinstance(
            pickle, bolt.LowerDict) else pickle
        for fn_inst, inst in list(self.items()):
            if inst.is_marker:
                # fixup: all markers had their fn_key attribute set to '===='
                inst.fn_key = fn_inst
            elif not inst.fn_key: # __setstate blew, probably installer deleted
                del self[fn_inst]
            elif inst.fn_key != fn_inst: # some rename bug - should be extinct
                deprint(f'{fn_inst} invalid idata key: {inst.fn_key}')
                inst.set_path_keys(fn_inst) # set paths, rest should be ok
        return set(self._data)

    def _merge_dat(self, refresh_in, table_dat):
        # on boot we just loaded/refreshed existing installers so drop those
        refresh_in.new_or_present = {k: v for k, v in
            refresh_in.new_or_present.items() if v[0] is None}

    def save_pickle(self):
        """Saves to pickle file."""
        if self.hasChanged and self.dat_loaded:
            self.dictFile.pickled_data[u'installers'] = self._data
            self.dictFile.pickled_data[u'sizeCrcDate'] = self.data_sizeCrcDate
            self.dictFile.vdata[u'version'] = 2
            self.dictFile.save()
            self.converters_data.save()
            self.hasChanged = False

    def rename_operation(self, info_new_name, *, store_refr=None, **kwargs):
        """Rename installer and update store_refr if owned files need be
        redrawn. name_new must be tested (via unique name) otherwise we will
        overwrite!"""
        rd_ren = super().rename_operation(info_new_name, **kwargs)
        # Update the ownership information for relevant data stores
        if not rd_ren.ren_paths or store_refr is None:
            return rd_ren
        stores = [s for s in data_tracking_stores() if s.tracks_ownership]
        for dex, (old_key, name_new) in enumerate(rd_ren.renames.items()):
            for store in stores: # str due to Paths
                owned = {k: v for k, v in store.items() if str(
                    v.get_table_prop('installer')) == old_key}
                if owned:
                    store_refr[store] |= RefrData(set(owned))
                for v in owned.values():
                    v.set_table_prop('installer', '%s' % name_new)
        return rd_ren

    def delete_op(self, info_keys, **kwargs):
        toDelete = []
        markers = {k for k, inst in self.filter_essential(info_keys).items() if
                   inst.is_marker or toDelete.append(inst)} # or None
        if rd_mark := RefrData(to_del=markers):
            for m in markers: del self[m]
            if not toDelete: # only markers - just refresh order
                self.refreshOrder() # refresh here if we only have markers
                return rd_mark
        rd_mark |= super().delete_op(toDelete, **kwargs, _filter=False)
        return rd_mark

    # Rest of DataStore overrides ---------------------------------------------
    @property
    def bash_dir(self): return bass.dirs['bainData']

    @property
    def hide_dir(self): return bass.dirs['modsBash'].join('Hidden')

    def filter_essential(self, fn_items: Iterable[FName]):
        # The ==Last== marker must always be present
        return {i: self[i] for i in fn_items if i != self._last_key}

    def filter_unopenable(self, fn_items: Iterable[FName]):
        # Can't open markers since they're virtual
        return {i: p for i in fn_items if
                isinstance(p := self[i], _InstallerPackage)}

    def reorder_packages(self, partial_order: list[FName]) -> str:
        """Changes the BAIN package order to match the specified partial order
        as much as possible. Heavily based on lo_reorder. Does not refresh, you
        will have to do that afterwards.

        :return: An error message to be shown to the user, or an empty string
            if nothing noteworthy happened."""
        present_packages = set(self)
        partial_packages = set(partial_order)
        # Packages in the partial order that are missing from the Bash
        # Installers folder
        excess_packages = partial_packages - present_packages
        filtered_order = [p for p in partial_order if p not in excess_packages]
        remaining_packages = present_packages - set(filtered_order)
        current_order = self.sorted_keys()
        collected_packages = []
        left_off = 0
        while remaining_packages:
            for i, curr_package in enumerate(current_order[left_off:]):
                # Look for continuous segments that are missing from the
                # filtered partial package order
                if curr_package in remaining_packages:
                    collected_packages.append(curr_package)
                    remaining_packages.remove(curr_package)
                elif collected_packages:
                    # We've hit a package that's common between current and
                    # filtered orders after a continuous segment, look up the
                    # shared package and insert the packages in the same order
                    # they have in the current order into the filtered order
                    index_in_filtered = filtered_order.index(curr_package)
                    for coll_package in reversed(collected_packages):
                        filtered_order.insert(index_in_filtered, coll_package)
                    left_off += i + 1
                    collected_packages = []
                    break # Restart the for loop
            else:
                # Exited the loop without breaking -> some extra plugins should
                # be appended at the end
                filtered_order.extend(collected_packages)
        for i, p in enumerate(filtered_order):
            self[p].order = i
        message = ''
        if excess_packages:
            message += _('Some packages could not be found and were '
                         'skipped:') + '\n* '
            message += '\n* '.join(excess_packages)
        return message

    # Getters
    def last_marker_order(self, *, _put_at=None):
        try:
            return self[self._last_key].order
        except KeyError:
            return self.new_info(self._last_key, is_mark=True,
                install_order=len(self) if _put_at is None else _put_at).order

    def sorted_pairs(self, package_keys: Iterable[FName] | None = None,
            reverse=False) -> Iterable[tuple[FName, Installer]]:
        """Return pairs of key, installer for package_keys in self, sorted by
        install order."""
        pairs = self if package_keys is None else {k: self[k] for k in
                                                   package_keys}
        return dict_sort(pairs, key_f=lambda k: pairs[k].order,
                         reverse=reverse)

    def sorted_keys(self, package_keys: Iterable[FName] | None = None,
            reverse=False) -> list[FName]:
        """Return FName keys for package_keys in self, sorted by install
        order."""
        p_keys = package_keys or self
        return sorted(p_keys, key=lambda k: self[k].order, reverse=reverse)

    def sorted_values(self, package_keys: Iterable[FName] | None = None,
            reverse=False) -> list[Installer]:
        """Return installers for package_keys in self, sorted by install
        order."""
        if package_keys is None: values = self.values()
        else: values = [self[k] for k in package_keys]
        return sorted(values, key=attrgetter('order'), reverse=reverse)

    #--Refresh Functions ------------------------------------------------------
    def applyEmbeddedBCFs(self, installers=None, destArchives=None,
                          progress=bolt.Progress()):
        if installers is None:
            installers = [x for x in self.values() if
                          x.is_archive and x.hasBCF]
        if not installers: return [], []
        if not destArchives:
            destArchives = [FName(f'[Auto-applied BCF] {x}') for x
                            in installers]
        progress.setFull(len(installers))
        dest_archives = []
        for i, (destArchive, installer) in enumerate(zip(destArchives,
                list(installers))): # we may modify installers below
            progress(i, installer.fn_key)
            #--Extract the embedded BCF and move it to the Converters folder
            unpack_dir = installer.unpackToTemp([installer.hasBCF],
                SubProgress(progress, i, i + 0.5))
            srcBcfFile = unpack_dir.join(installer.hasBCF)
            bcfFile = bass.dirs['converters'].join(f'temp-{srcBcfFile.stail}')
            env.move_to(srcBcfFile, bcfFile)
            cleanup_temp_dir(unpack_dir)
            #--Create the converter, apply it
            converter = InstallerConverter.from_path(bcfFile)
            try:
                msg = f'{destArchive}: ' + _(
                    u'An error occurred while applying an Embedded BCF.')
                self.apply_converter(converter, destArchive,
                                     SubProgress(progress, i + 0.5, i + 1.0),
                                     msg, installer, dest_archives,
                                     crc_installer={installer.crc: installer})
            except StateError:
                # maybe short circuit further attempts to extract
                # installer.hasBCF = False
                installers.remove(installer)
            finally: bcfFile.remove()
        self.refresh_i(dest_archives)
        return dest_archives, [x.fn_key for x in installers]

    def apply_converter(self, converter, destArchive, progress, msg,
                        installer=None, dest_archives=None, show_warning=None,
                        position=-1, crc_installer=None):
        try:
            converter.apply(destArchive, crc_installer, progress,
                            embedded=installer.crc if installer else 0)
            try:
                iArchive = self[destArchive]
                reorder = False
            except KeyError: #--Add the new archive to Bash
                iArchive = self[destArchive] = InstallerArchive(destArchive)
                reorder = True
            #--Apply settings from the BCF to the new InstallerArchive
            converter.applySettings(iArchive)
            if reorder and position >= 0:
                self.moveArchives([destArchive], position)
            elif reorder and installer: #embedded BCF, move after its installer
                self.moveArchives([destArchive], installer.order + 1)
            if dest_archives is not None: # caller must call irefresh on those!
                dest_archives.append(destArchive)
            else:
                self.refresh_i([destArchive])
                return iArchive
        except StateError as e:
            deprint(msg, traceback=True)
            if show_warning:
                show_warning(f'{msg}\n\n{e.message}')
            raise # UI expects that

    def refreshOrder(self):
        """Refresh installer status."""
        inOrder, ordering = [], []
        for iname, inst in dict_sort(self, key_f=lambda k: (self[k].order, k)):
            (inOrder if inst.order >= 0 else ordering).append((iname, inst))
        dex = self.last_marker_order(_put_at=len(inOrder))
        inOrder[dex:dex] = ordering
        change = set()
        for order, (iname, installer) in enumerate(inOrder):
            if installer.order != order:
                installer.order = order
                change.add(iname)
        return change

    def _refresh_from_data_dir(self, progress, recalculate_all_crcs):
        """Update self.data_sizeCrcDate, using current data_sizeCrcDate as a
        cache.

        Recalculates crcs for all plugins in Data/ directory and all other
        files whose cached date or size has changed. Will skip directories
        (but not files) specified in Installer global skips and remove empty
        dirs if the setting is on."""
        progress = progress if progress else bolt.Progress()
        data_dir_path = bass.dirs['mods']
        # Scan top level files and folders in the Data dir - for plugins use
        # modInfos cache, for other files (bsas etc.) use data_sizeCrcDate
        progress_msg = f'{(dirname := data_dir_path.stail)}: ' \
                       f"{_('Pre-Scanning…')}\n"
        progress.setFull(1)
        progress(0, progress_msg)
        data_dirs = {} # collect those and filter them after
        oldGet = self.data_sizeCrcDate.get
        siz_apath_mtime = bolt.LowerDict()
        new_sizeCrcDate = bolt.LowerDict()
        from . import modInfos # to get the crcs for plugins
        # these should be already updated (fullRefresh explicitly calls
        # modInfos.refresh and so does RefreshData when tabbing in)
        plugins_scd = bolt.LowerDict()
        non_ghosts = set()
        for dirent in os.scandir(data_dir_path):
            rpFile = dirent.name
            if dirent.is_dir():
                data_dirs[rpFile] = dirent.path
            else:
                if (low := rpFile[rpFile.rfind('.'):].lower()) == '.ghost':
                    rpFile = rpFile[:-6]
                    if rpFile.lower() in non_ghosts: # limbo ghosts skip them
                        continue
                    low = rpFile[rpFile.rfind('.'):].lower()
                if low in Installer.skipExts: continue
                try:
                    modInfo = modInfos[rpFile] # modInfos MUST BE UPDATED
                    non_ghosts.add(rpFile.lower())
                    plugins_scd[rpFile] = (modInfo.fsize,
                        modInfo.cached_mod_crc(), modInfo.ftime)
                    continue
                except KeyError:
                    pass # not a mod or corrupted (we still need the crc)
                oSize, oCrc, oDate = oldGet(rpFile) or (0, 0, 0.0)
                lstat_size, date = (st := dirent.stat()).st_size, st.st_mtime
                if recalculate_all_crcs or lstat_size != oSize or \
                        date != oDate: # use dirent.path, may be a ghost
                    siz_apath_mtime[rpFile] = (lstat_size,  dirent.path, date)
                else:
                    new_sizeCrcDate[rpFile] = (oSize, oCrc, oDate)
        dirs_paths = InstallersData._skips_in_data_dir(data_dirs)
        root_len = len(data_dir_path) + 1 # compute relative paths to the Data dir
        progress_msg = f"{dirname}: {_('Scanning…')}\n"
        progress.setFull(1 + len(dirs_paths))
        #--Remove empty dirs?
        remove_empty = bass.settings['bash.installers.removeEmptyDirs']
        for dex, (top_dir, dir_path) in enumerate(dict_sort(dirs_paths)):
            progress(dex, f'{progress_msg}{top_dir}')
            has_files = _walk_data_dirs(dir_path, siz_apath_mtime,
                new_sizeCrcDate, root_len, oldGet, remove_empty)
            if remove_empty and not has_files:
                GPath_no_norm(dir_path).removedirs(raise_error=False)
        #--Force update?
        # don't add this logic to _walk_data_dirs it would slow usual case down
        if recalculate_all_crcs:
            siz_apath_mtime.update(
                (k, (v[0], os.path.join(data_dir_path, k), v[2])) for k, v in
                new_sizeCrcDate.items())
            new_sizeCrcDate = plugins_scd # already calculated in fullRefresh +ghosts
        else:
            new_sizeCrcDate.update(plugins_scd)
        #--Update crcs?
        Installer.calc_crcs(siz_apath_mtime, dirname, new_sizeCrcDate,
                            progress)
        old_scd, self.data_sizeCrcDate = self.data_sizeCrcDate, new_sizeCrcDate
        # The walk left the overridden skips out, look their crcs up in old_scd
        self.update_for_overridden_skips(progress=progress,
            old_scd={} if recalculate_all_crcs else old_scd)
        return recalculate_all_crcs or self.data_sizeCrcDate != old_scd

    def reset_refresh_flag_on_projects(self):
        for installer in self.values():
            if installer.is_project:
                installer.project_refreshed = False

    @staticmethod
    def _skips_in_data_dir(sDirs: dict):
        """Skip some top level directories based on global settings - EVEN
        on a fullRefresh."""
        setSkipOBSE = not bass.settings[u'bash.installers.allowOBSEPlugins']
        setSkipDocs = bass.settings[u'bash.installers.skipDocs']
        setSkipImages = bass.settings[u'bash.installers.skipImages']
        newSDirs = (x for x in sDirs if
                    x.lower() not in Installer.dataDirsMinus)
        if bass.settings[u'bash.installers.skipDistantLOD']:
            newSDirs = (x for x in newSDirs if x.lower() != u'distantlod')
        if bass.settings[u'bash.installers.skipLandscapeLODMeshes']:
            newSDirs = (x for x in newSDirs if x.lower() != os.path.join(
                u'meshes', u'landscape', u'lod'))
        if bass.settings[u'bash.installers.skipScreenshots']:
            newSDirs = (x for x in newSDirs if x.lower()
                        not in Installer.screenshot_dirs)
        # LOD textures
        if bass.settings[u'bash.installers.skipLandscapeLODTextures'] and \
                bass.settings[u'bash.installers.skipLandscapeLODNormals']:
            newSDirs = (x for x in newSDirs if x.lower() != os.path.join(
                u'textures', u'landscapelod', u'generated'))
        if setSkipOBSE:
            newSDirs = (x for x in newSDirs if
                        x.lower() != bush.game.Se.plugin_dir.lower())
        if bush.game.Sd.sd_abbrev and setSkipOBSE:
            newSDirs = (x for x in newSDirs if
                        x.lower() != bush.game.Sd.install_dir.lower())
        if setSkipDocs and setSkipImages:
            newSDirs = (x for x in newSDirs if x.lower() != u'docs')
        newSDirs = (x for x in newSDirs if
                    x.lower() not in bush.game.Bain.skip_bain_refresh)
        return {x: sDirs[x] for x in newSDirs}

    def update_data_SizeCrcDate(self, dest_paths: set[str], progress=None,
                                old_scd=None):
        """Update data_SizeCrcDate with info on given paths - paths are given
        by refreshSizeCrcDate, so they should not end in ghost.
        :param progress: must be zeroed - message is used in _process_data_dir
        :param dest_paths: set of paths relative to Data/ - may not exist.
        :param old_scd: the crc cache, by default data_sizeCrcDate."""
        _pjoin = os.path.join
        inst_dir = bass.dirs['mods'].s # should be normalized
        root_files = []
        for data_dest in dest_paths:
            sp = data_dest.rsplit(os_sep, 1) # split into ['rel_path, 'file']
            root_files.append((inst_dir if len(sp) == 1  # top level file
                               else _pjoin(inst_dir, sp[0]), sp[-1]))
        root_files.sort(key=itemgetter(0)) # must sort on same key as groupby
        root_dirs_files = [(key, [j for i, j in val]) for key, val in
                           groupby(root_files, key=itemgetter(0))]
        progress = progress or bolt.Progress()
        from . import modInfos  # to get the crcs for plugins
        progress.setFull(1 + len(root_dirs_files))
        siz_apath_mtime = bolt.LowerDict()
        new_sizeCrcDate = bolt.LowerDict()
        oldGet = (self.data_sizeCrcDate if old_scd is None else old_scd).get
        relPos = len(inst_dir) + 1
        norm_ghost_get = Installer.getGhosted().get
        for index, (asDir, sFiles) in enumerate(root_dirs_files):
            progress(index)
            top_level = len(asDir) <= relPos  # < should be enough
            for sFile in sFiles:
                if top_level:
                    rpFile = sFile
                    try: # modInfos may be behind if an install was cut short
                        modInfo = modInfos[rpFile]
                        siz_tim = modInfo.fsize, modInfo.ftime
                        if siz_tim == modInfo.abs_path.size_mtime():
                            new_sizeCrcDate[rpFile] = (modInfo.fsize,
                                modInfo.cached_mod_crc(), modInfo.ftime)
                            continue
                    except (KeyError, OSError):
                        pass # not a mod/corrupted/missing, let os.lstat decide
                    asFile = _pjoin(asDir, norm_ghost_get(sFile, sFile))
                else:
                    asFile = _pjoin(asDir, sFile)
                    rpFile = asFile[relPos:]
                try:
                    lstat = os.lstat(asFile)
                except OSError: # also for a name Windows rejects ('a?.txt')
                    continue  # file does not exist
                oSize, oCrc, oDate = oldGet(rpFile) or (0, 0, 0.0)
                lstat_size, date = lstat.st_size, lstat.st_mtime
                if lstat_size != oSize or date != oDate:
                    siz_apath_mtime[rpFile] = (lstat_size, asFile, date)
                else:
                    new_sizeCrcDate[rpFile] = (oSize, oCrc, oDate)
        deleted_or_pending = set(dest_paths) - set(new_sizeCrcDate)
        for d in deleted_or_pending: self.data_sizeCrcDate.pop(d, None)
        Installer.calc_crcs(siz_apath_mtime, bass.dirs['mods'].stail,
            new_sizeCrcDate, progress)
        self.data_sizeCrcDate.update(new_sizeCrcDate)

    def update_for_overridden_skips(self, dont_skip=None, progress=None,
                                    old_scd=None):
        data_scd = self.data_sizeCrcDate
        if dont_skip is not None:
            dont_skip.difference_update(data_scd)
            self.overridden_skips |= dont_skip
        elif self.__clean_overridden_after_load: # needed on first load
            self.overridden_skips.difference_update(data_scd)
            self.__clean_overridden_after_load = False
        new_skips_overrides = self.overridden_skips - data_scd.keys()
        progress = progress or bolt.Progress()
        progress(0, _('%(data_folder)s: Skips overrides…') % {
            'data_folder': bush.game.mods_dir_name} + '\n')
        self.update_data_SizeCrcDate(new_skips_overrides, progress, old_scd)

    def data_dir_scd(self):
        """Return a copy of data_sizeCrcDate, less the files we know outside
        the Data folder - Clean Data must leave those where they are."""
        return {k: v for k, v in self.data_sizeCrcDate.items() if
                not k.startswith(_out_of_data)}

    @staticmethod
    def game_dir_backup(game_dir_path):
        """Return the path we keep the file a package overwrote at."""
        return bass.dirs['bainData'].join('Game Folder Backup',
            game_dir_path.relpath(bass.dirs['app']))

    @staticmethod
    def track(abspath):
        InstallersData._miscTrackedFiles[abspath] = AFile(abspath)

    @classmethod
    def notify_external(cls, del_set: set[Path],
                        altered: set[Path] = frozenset()):
        """Notifies BAIN of changes in the Data folder done by something other
        than BAIN.

        :param del_set: A set of file paths that have been deleted.
        :param altered: A set of file paths that have changed."""
        cls._externally_updated.update(altered)
        # a file might have been deleted and another file renamed back to it
        cls._externally_deleted -= altered
        cls._externally_deleted.update(del_set)
        # a file might have been renamed to a new name then deleted
        cls._externally_updated -= del_set

    def refreshTracked(self):
        del_paths = set(InstallersData._externally_deleted)
        altered = dict.fromkeys(InstallersData._externally_updated)
        InstallersData._externally_updated.clear()
        InstallersData._externally_deleted.clear()
        for apath, tracked in list(InstallersData._miscTrackedFiles.items()):
            try:
                if tracked.do_update(raise_os_error=True):
                    altered[apath] = tracked.fsize, tracked.ftime
                    # if we uninstalled then reinstalled without leaving Bash
                    del_paths.discard(apath)
            except OSError: # untrack - runs on first run !!
                InstallersData._miscTrackedFiles.pop(apath, None)
                del_paths.add(apath)
        do_refresh = bool(altered)
        def _path_key():
            # the Data dir - will give correct relative path for both
            # Ini tweaks and mods - those are keyed in data by rel path...
            relpath = apath.relpath(bass.dirs['mods'])
            # ghosts...
            return relpath.root.s if relpath.cs[-6:] == '.ghost' else relpath.s
        for apath in del_paths:
            do_refresh |= bool(self.data_sizeCrcDate.pop(_path_key(), None))
        for apath, siz_tim in altered.items():
            s, m = siz_tim or apath.size_mtime()
            self.data_sizeCrcDate[_path_key()] = (s, apath.crc, m)
        return do_refresh #Some tracked files changed, update installers status

    #--Operations -------------------------------------------------------------
    def moveArchives(self, moveList, new_p=None, ref_norm=False):
        """Move specified archives to specified position."""
        old_ordered = self.sorted_values(set(self) - set(moveList))
        new_ordered = self.sorted_values(moveList)
        for index, installer in enumerate(chain(old_ordered[:new_p],
                new_ordered, old_ordered[new_p:])):
            installer.order = index
        self.hasChanged = True
        if ref_norm:
            self.refresh_n()

    #--Install
    def _createTweaks(self, dest_files, installer, tweaksCreated):
        """Generate INI Tweaks when a CRC mismatch is detected while
        installing a mod INI (not ini tweak) in the Data/ directory.

        If the current CRC of the ini is different than the one BAIN is
        installing, a tweak file will be generated. Call me *before*
        installing the new inis then call _editTweaks() to populate the tweaks.
        """
        from . import iniInfos
        for relPath in dest_files:
            if not iniInfos.check_filename(relPath) or \
                    os.path.split(relPath)[0].lower() == 'ini tweaks':
                continue # don't create ini tweaks for overridden ini tweaks...
            try:
                if self.data_sizeCrcDate[relPath][1] == \
                        installer.ci_dest_sizeCrc[relPath][1]:
                    continue # newCrc == oldCrc
            except KeyError:
                continue
            iniAbsDataPath = bass.dirs[u'mods'].join(relPath)
            # Create a copy of the old one
            co_path = f'{iniAbsDataPath.sbody}, ~Old Settings ' \
                      f'[{installer.fn_key}]{iniAbsDataPath.cext}'
            baseName = bass.dirs[u'ini_tweaks'].join(co_path)
            tweakPath = self.__tweakPath(baseName)
            env.copy_to(iniAbsDataPath, tweakPath)
            tweaksCreated.add((tweakPath, iniAbsDataPath))

    @staticmethod
    def __tweakPath(baseName):
        oldIni, num = baseName, 1
        while oldIni.exists():
            suffix = u' - Copy' + (u'' if num == 1 else u' (%i)' % num)
            oldIni = baseName.head.join(baseName.sbody + suffix + baseName.ext)
            num += 1
        return oldIni

    @staticmethod
    def _editTweaks(tweaksCreated, *, rui_data, **kwargs):
        """Edit created ini tweaks with settings that differ and/or don't exist
        in the new ini."""
        removed, created = set(), []
        from . import iniInfos
        pseudosections = set(OBSEIniFile.ci_pseudosections.values())
        for (tweakPath, iniAbsDataPath) in tweaksCreated:
            # Pass in both INIs - they must have the same format, and at least
            # one of them is almost certainly not empty
            bif = best_ini_files([iniAbsDataPath, tweakPath])
            data_ini, tweak_ini = bif[iniAbsDataPath], bif[tweakPath]
            currSection = None
            lines = []
            for (line_text, section, setting, _val, status, _lineNo,
                 _isdel) in data_ini.analyse_tweak(tweak_ini):
                if not line_text.rstrip():
                    continue # possible empty lines at the start
                if status in (10, -10):
                    # A setting that exists in both INI's, but is different,
                    # or a setting that doesn't exist in the new INI.
                    if section in pseudosections:
                        lines.append(line_text + u'\n')
                    elif section != currSection:
                        currSection = section
                        if not section: continue
                        lines.append(u'\n[%s]\n' % section)
                        # a section line may have 0 status - may be a setting ?
                        if setting is not None:
                            lines.append(line_text + u'\n')
                    elif not section:
                        continue
                    else:
                        lines.append(line_text + u'\n')
            if not lines: # avoid creating empty tweaks
                removed.add((tweakPath, iniAbsDataPath))
                tweakPath.remove()
                continue
            # Re-write the tweak. Use UTF-8 so that we can localize the
            # comment at the top
            with tweakPath.open('w', encoding='utf-8') as ini_:
                msg = _('INI Tweak created by Wrye Bash %(wb_version)s, using '
                        'settings from old file.')
                ini_.write(f'; {msg}\n\n' % {'wb_version': bass.AppVersion})
                ini_.writelines(lines)
            created.append(FName(tweakPath.stail))
        rui_data[iniInfos] |= RefrIn.from_added(created)
        tweaksCreated -= removed

    @_bain_op
    def bain_install(self, to_install, *, last=False, override=True, **kwargs):
        """Install selected packages. If override is False install only
        missing files. Otherwise, all (unmasked) files."""
        if last:
            self.moveArchives([k.fn_key for k in to_install], len(self))
        return self._install_packages(to_install, override, **kwargs)

    def _install_packages(self, to_install, override=True, *, progress,
                          **kwargs):
        min_order = min(x.order for x in to_install)
        #--Install packages in turn
        progress.setFull(len(to_install))
        index = 0
        mask = set()
        tweaksCreated = set()
        for inst in self.sorted_values(reverse=True): # type: _InstallerPackage
            if inst in to_install:
                progress(index, inst.fn_key)
                destFiles = inst.ci_dest_sizeCrc.keys() - mask
                if not override: # the user may have added some meanwhile
                    self.update_data_SizeCrcDate(inst.missingFiles)
                    destFiles -= self.data_sizeCrcDate.keys()
                if destFiles:
                    self._createTweaks(destFiles, inst, tweaksCreated)
                    sub_progress = SubProgress(progress, index, index + 1)
                    inst.install(destFiles, sub_progress, **kwargs)
                index += 1 # increment after it's used in installer.install
                inst.is_active = True
                if inst.order == min_order:
                    break  # we are done
            #prevent lower packages from installing any files of this installer
            if inst.is_active: mask |= set(inst.ci_dest_sizeCrc)
        if tweaksCreated:
            self._editTweaks(tweaksCreated, **kwargs)
        return tweaksCreated

    #--Uninstall, Anneal, Clean
    @staticmethod
    def _determineEmptyDirs(allRemoves):
        # Determine which directories will be empty, replacing subsets of
        # allRemoves by their parent dir if the latter will be emptied
        emptyDirs = {p.head for p in allRemoves}
        # exclude those (Data won't likely be removed, Docs we want it around)
        excludir = {bass.dirs['mods'], bass.dirs['mods'].join('Docs'),
                    bass.dirs['app']}
        emptyDirs -= excludir
        while emptyDirs:
            testDirs: set[Path] = set(emptyDirs)
            emptyDirs.clear()
            # Sorting by length, descending, ensure we are always processing
            # the deepest directories first
            for folder in sorted(testDirs, key=len, reverse=True):
                files = {folder.join(x) for x in folder.ilist()}
                remaining = files - allRemoves
                if not remaining: # If all items in this directory will be
                    # removed, this directory is also safe to remove.
                    allRemoves -= files
                    allRemoves.add(folder)
                    emptyDirs.add(folder.head)
            emptyDirs -= excludir
        return allRemoves

    def __restore(self, installer, removes, restores, *, cede_ownership,
                  **kwargs):
        """Populate restores dict with files to be restored by this
        installer, removing those from removes. Used by 'bain_uninstall' and
        'bain_anneal'. In case a mod or ini belongs to another package,
        we must make sure we cede ownership, even if the mod or ini is not
        restored (restore takes care of that). Return *all* the files this
        installer would install."""
        # get all destination files for this installer
        dest_sc = installer.ci_dest_sizeCrc
        # keep those to be removed while not restored by a higher order package
        to_keep = (removes & dest_sc.keys()) - restores.keys()
        for ci_dest in to_keep:
            # We don't want to remove it right now, only if no higher package
            # has it either -> that's checked later
            removes.discard(ci_dest)
            try:
                version_in_data = self.data_sizeCrcDate[ci_dest]
            except KeyError:
                # The file isn't present in the Data folder at all -> missing
                # file, restore it from this package
                restores[ci_dest] = installer.fn_key
            else:
                if installer.ci_dest_sizeCrc[ci_dest] != version_in_data[:2]:
                    # This package has a different version than the one in the
                    # Data folder, restore that one
                    restores[ci_dest] = installer.fn_key
                else: # don't mind the FName(str()) below - done seldom
                    # This package has the same version as the one in the Data
                    # folder, so simply take ownership of the existing file
                    cede_ownership[installer.fn_key].add(FName(str(ci_dest)))
        return set(dest_sc)

    @_bain_op
    def bain_uninstall(self, unArchives, **kwargs):
        """Uninstall selected packages."""
        #--Determine files to remove and files to restore. Keep in mind that
        #  multiple input archives may be interspersed with other archives that
        #  may block (mask) them from deleting files and/or may provide files
        #  that should be restored to make up for previous files. However,
        #  restore can be skipped, if existing files matches the file being
        #  removed.
        masked = set()
        removes = set()
        #--March through packages in reverse order...
        restores = bolt.LowerDict()
        for installer in self.sorted_values(reverse=True):
            #--Uninstall archive?
            if installer in unArchives:
                installer.is_active = False
                for data_sizeCrc in (installer.ci_dest_sizeCrc,installer.dirty_sizeCrc):
                    for ci_file, sizeCrc in data_sizeCrc.items():
                        try:
                            if ci_file not in masked and self.data_sizeCrcDate[
                                    ci_file][:2] == sizeCrc:
                                removes.add(ci_file)
                        except KeyError:
                            pass
            #--Other active archive. May undo previous removes, or provide a restore file.
            #  And/or may block later uninstalls.
            elif installer.is_active:
                masked |= self.__restore(installer, removes, restores, **kwargs)
        anneal = bass.settings[u'bash.installers.autoAnneal']
        self._remove_restore(removes, restores, anneal, **kwargs,
                             uninstalled=unArchives)

    def _remove_restore(self, removes, restores, anneal=True, *, progress,
            removed_tracked, removed_untracked, spare_copies, **kwargs):
        # Keep the files the user changed since the last Data scan
        old_sc = {f: self.data_sizeCrcDate.get(f, ())[:2] for f in
                  (*removes, *restores)}
        self.update_data_SizeCrcDate(old_sc.keys())
        for ci_dest, size_crc in old_sc.items():
            if self.data_sizeCrcDate.get(ci_dest, size_crc)[:2] != size_crc:
                removes.discard(ci_dest)
                restores.pop(ci_dest, None)
        #--Construct list of files to delete
        if removes:
            mods_dir_join = bass.dirs['mods'].join
            kept = {} # what install kept of the game folder goes back
            for ci_rel_path in removes:
                for store, removed_files in removed_tracked.items():
                    if store_info := store.data_path_to_info(ci_rel_path):
                        removed_files.add(store_info.fn_key)
                        break
                else:
                    path = mods_dir_join(ci_rel_path)
                    if ci_rel_path.startswith(_out_of_data) and (
                            bak := self.game_dir_backup(path)).exists():
                        # If it was the same as ours leave it there. Its copy
                        # tells it from our files till we are done: the user
                        # may skip or cancel and uninstall us again
                        if (bak.psize, bak.crc) == old_sc[ci_rel_path]:
                            spare_copies[bak] = ci_rel_path
                        else: kept[ci_rel_path] = bak, path
                    elif path.exists():
                        removed_untracked.add(path)
            if kept:
                try: env.shellMove(dict(kept.values()), progress.getParent())
                except SkipError: spare_copies.clear() # go on, as for Data
                finally: # some may be back even if the user skipped others
                    self.update_data_SizeCrcDate({*kept})
        #--Restore files
        if anneal:
            restores = dict_sort(restores, by_value=True)
            fninst_dests = {fn_inst: {dest for dest, _fn_inst in group}
                for fn_inst, group in groupby(restores, key=itemgetter(1))}
            if fninst_dests:
                progress.setFull(len(fninst_dests))
                fninst_dests = dict_sort(fninst_dests,
                                         key_f=lambda k: self[k].order)
                for index, (fn_inst, destFiles) in enumerate(fninst_dests):
                    progress(index, fn_inst)
                    if destFiles:
                        subprogress = SubProgress(progress, index, index + 1)
                        self[fn_inst].install(destFiles, subprogress, **kwargs)

    @_bain_op
    def bain_anneal(self, to_anneal, **kwargs):
        """Anneal selected packages. If no packages are selected, anneal all.
        Anneal will:
        * Correct underrides in anPackages.
        * Install missing files from active anPackages."""
        self._anneal_packages(to_anneal, **kwargs)

    def _anneal_packages(self, to_anneal, **kwargs):
        #--Get remove/refresh files from annealed packages
        removes, dirty = set(), []
        for installer in to_anneal:
            dirty.extend((installer, f) for f in installer.dirty_sizeCrc)
            removes |= installer.underrides
            if installer.is_active:
                removes |= installer.missingFiles  # re-added in __restore
                removes |= set(installer.dirty_sizeCrc)
        #--March through packages in reverse order...
        restores = bolt.LowerDict()
        for installer in self.sorted_values(reverse=True):
            #--Other active package. May provide a restore file.
            #  And/or may block later uninstalls.
            if installer.is_active:
                self.__restore(installer, removes, restores, **kwargs)
        self._remove_restore(removes, restores, **kwargs)
        for installer, ci_dest in dirty: # install needed them, may add more
            if ci_dest not in removes: # else dirty till it's gone
                installer.dirty_sizeCrc.pop(ci_dest, None)

    @_bain_op
    def bain_wiz_install(self, packages, *, progress, **kwargs):
        to_an = []
        op_inst = { ##: first install then anneal - move this to the data model
            (_('Installing…'), self._install_packages): [p for p in packages if
                not p.is_active or to_an.append(p)],
            (_('Annealing…'), self._anneal_packages): to_an}
        for (title, op), insts in ((k, v) for k, v in op_inst.items() if v):
            with progress(title) as prog:
                kwargs['progress'] = prog
                op(insts, **kwargs)

    def get_clean_data_dir_list(self):
        ci_keep_files = set(chain.from_iterable(
            installer.ci_dest_sizeCrc for installer in # relative to Data/
            self.sorted_values(reverse=True) if installer.is_active))
        # Collect all files that we definitely want to keep
        bain = bush.game.Bain
        ci_keep_files.update(map(CIstr, chain(bush.game.vanilla_files,
            bush.game.bethDataFiles, bain.keep_data_files,
            bain.wrye_bash_data_files)))
        from . import modInfos
        for bpatch in modInfos.bashed_patches: # type: FName
            ci_keep_files.add(CIstr(bpatch))
            bp_doc = modInfos[bpatch].get_table_prop('doc')
            if bp_doc: # path is absolute, convert to relative to the Data/ dir
                try:
                    bp_doc = bp_doc.relpath(bass.dirs['mods'])
                except ValueError:
                    # https://github.com/python/cpython/issues/51444
                    # bp_doc on a different drive, will be skipped anyway
                    continue
                # Keep both versions of the BP doc (.txt and .html)
                ci_keep_files.add(CIstr(u'%s' % bp_doc))
                ci_keep_files.add(CIstr(bp_doc.root.s + (
                    u'.txt' if bp_doc.cext == u'.html' else u'.html')))
        ci_removes = self.data_dir_scd().keys() - ci_keep_files
        # Don't remove files in Wrye Bash-related directories or INI Tweaks
        skip_start = (*bain.keep_data_file_prefixes, *(f'{skipDir}{os_sep}' for
            skipDir in bain.wrye_bash_data_dirs | bain.keep_data_dirs))
        return [f for f in ci_removes if not f.lower().startswith(skip_start)]

    @_bain_op
    def bain_clean_data_dir(self, *, ci_removes, rui_data, removed_tracked,
                            **kwargs):
        destDir = bass.dirs['bainData'].join(
            f'{bush.game.mods_dir_name} Folder Contents ({bolt.timestamp()})')
        emptyDirs = set()
        stores = [*removed_tracked]
        store_del = defaultdict(set)
        for ci_rel_path in ci_removes:
            store_inf = None
            for store in stores:
                if store_inf := store.data_path_to_info(ci_rel_path):
                    full_path = store_inf.abs_path
                    break
            else:
                full_path = bass.dirs['mods'].join(ci_rel_path)
            try:
                env.move_to(full_path, destDir.join(ci_rel_path)) # unghosts
                if store_inf:
                    store_del[store].add(store_inf)
                self.data_sizeCrcDate.pop(ci_rel_path, None)
                emptyDirs.add(full_path.head)
            except (StateError, OSError):
                # It's not imperative that files get moved, so ignore errors
                deprint(f'Clean Data: moving {full_path} to {destDir} '
                        f'failed', traceback=True)
        for store, del_infs in store_del.items():
            rui_data[store].del_infos |= del_infs
        for emptyDir in emptyDirs: ##: use determineEmptyDirs?
            if emptyDir.is_dir() and not [*emptyDir.ilist()]:
                emptyDir.removedirs()

    #--Utils
    def filterInstallables(self, installerKeys: Iterable[FName]):
        """Return the set of installable packages/projects in installerKeys -
        installerKeys must be in data or a KeyError is raised."""
        return {inst for k in self.ipackages(installerKeys) if
                (inst := self[k]).has_recognized_structure}

    def ipackages(self, installerKeys: Iterable[FName]) -> Iterable[FName]:
        """Remove markers from installerKeys."""
        return (x for x in installerKeys if
                isinstance(self[x], _InstallerPackage))

    def createFromData(self, projectPath, ci_files: set[CIstr], progress,
                       modinfos):
        if not ci_files: return
        subprogress = SubProgress(progress, 0, 0.8, full=len(ci_files))
        srcJoin = bass.dirs[u'mods'].join
        dstJoin = self.store_dir.join(projectPath).join
        for i, ci_rel_path in enumerate(ci_files):
            subprogress(i, ci_rel_path)
            try:
                env.copy_to(srcJoin(ci_rel_path), dstJoin(ci_rel_path))
            except FileNotFoundError: # modInfos MUST BE UPDATED
                if minf := modinfos.get(str(ci_rel_path)): # try the ghost
                    minf.fs_copy(dstJoin(ci_rel_path))
                else: raise
        # Refresh, so we can manipulate the InstallerProject item
        return self.new_info(projectPath, progress,
                             install_order=len(self))  # install last

def _parse_error(bsa_inf, inst: str | _InstallerPackage = ''):
    ins = inst and f' from {inst} (install order {inst.order})'
    deprint(f'Error parsing {bsa_inf} ({bsa_inf.lo_src}){ins}', traceback=True)

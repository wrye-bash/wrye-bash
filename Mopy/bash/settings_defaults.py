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
"""Default settings shared by GUI and headless startup."""
from __future__ import annotations

import pickle

from . import bass, bolt, env, paths
from .bass import DEFAULT_POSITION, dirs
from .exception import BoltError
from .paths import GPath
# no other Bash imports!

DEFAULT_COLORS = {
    #--Common Colors
    'default.text':                 (0,   0,   0),   # 'BLACK'
    'default.bkgd':                 (255, 255, 255), # 'WHITE'
    'default.warn':                 (255, 0,   0),
    #--Mods Tab
    'mods.text.esm':                (0,   0,   255), # 'BLUE'
    'mods.text.mergeable':          (0,   153,   0),
    'mods.text.noMerge':            (150, 130,   0),
    'mods.bkgd.doubleTime.exists':  (255, 220, 220),
    'mods.bkgd.doubleTime.load':    (255, 149, 149),
    'mods.bkgd.ghosted':            (232, 232, 232),
    'mods.bkgd.size_mismatch':      (255, 238, 217),
    'mods.text.esl':                (226, 54,  197),
    'mods.text.eslm':               (123, 29,  223),
    'mods.text.eso':                (235, 119,  44),
    'mods.text.esom':               (234, 49,    9),
    'mods.text.esi':                (188, 133, 250),
    'mods.text.esim':               (255, 128, 128),
    'mods.text.esb':                (0,   128, 192),
    'mods.text.esbm':               (0,   128, 255),
    'mods.text.flags_conflict':     (255,   0,   0),
    'mods.text.bashedPatch':        (30,  157, 251),
    #--INI Edits Tab
    'ini.bkgd.invalid':             (223, 223, 223),
    'tweak.bkgd.invalid':           (255, 213, 170),
    'tweak.bkgd.mismatched':        (255, 255, 191),
    'tweak.bkgd.matched':           (193, 255, 193),
    #--Installers Tab
    'installers.text.complex':      (35,  35,  142), # 'NAVY'
    'installers.text.invalid':      (128, 128, 128), # 'GREY'
    'installers.text.marker':       (230, 97,  89),
    'installers.bkgd.skipped':      (224, 224, 224),
    'installers.bkgd.outOfOrder':   (255, 255, 0),
    'installers.bkgd.dirty':        (255, 187, 51),
    #--Screenshots Tab
    'screens.bkgd.image':           (100, 100, 100),
}
DEFAULT_GROUPS = ['Root', 'Library', 'Cosmetic', 'Clothing', 'Weapon', 'Tweak',
    'Overhaul', 'Misc.', 'Magic', 'NPC', 'Home', 'Place', 'Quest', 'Last']

def _get_default_settings(bush_game):
    def_setts = { # keep current naming format till refactored
        #--Basics
        'bash.version': 0,
        'bash.backupPath': None,
        'bash.frameMax': False, # True if maximized
        'bash.page': 1,
        'bash.global_menu': 0,
        'bash.pluginEncoding': 'cp1252',    # Western European
        'bash.restore_scroll_positions': True,
        'bash.show_internal_keys': False,
        'bash.temp_dir': '',
        'bash.window.sizes': {},
        #--Update Check on Boot
        'bash.update_check.enabled': True,
        'bash.update_check.cooldown': 1,
        'bash.update_check.last_checked': 0,
        #--Appearance
        'bash.useAltName': True,
        'bash.use_reverse_icons': False,
        #--Colors
        'bash.colors': dict(DEFAULT_COLORS),
        #--BSA Redirection
        'bash.bsaRedirection': True,
        # Wrye Bash: Localization
        'bash.l10n.editor.param_fmt': '%s',
        'bash.l10n.editor.path': '',
        # Wrye Bash: Load Order
        'bash.load_order.lock_active_plugins': True,
        #--Wrye Bash: StatusBar
        'bash.statusbar.iconSize': 16,
        'bash.statusbar.hide': set(),
        'bash.statusbar.order': [],
        'bash.statusbar.showversion': False,
        #--Wrye Bash: Group and Rating
        'bash.mods.groups': [*DEFAULT_GROUPS],
        'bash.mods.ratings': ['+', '1', '2', '3', '4', '5', '=', '~'],
        #--Wrye Bash: Col (Sort) Names
        'bash.colNames': {
            'Mod Status': _('Plugin Status'),
            'Author': _('Author'),
            'Cell': _('Location'),
            'CRC': _('CRC'),
            'Current Index': _('Current Index'),
            'Current Order': _('Current LO'),
            'File': _('File'),
            'Files': _('Files'),
            'Group': _('Group'),
            'Indices': _('Index'),
            'Installer': _('Source'),
            'Load Order': _('Load Order'),
            'Modified': _('Modified'),
            'Num': _('MI'),
            'Order': _('Order'),
            'Package': _('Package'),
            'PlayTime': _('Hours'),
            'Player': _('Player'),
            'Rating': _('Rating'),
            'Size': _('Size'),
            'Status': _('Status'),
        },
        #--Wrye Bash: Masters
        'bash.masters.cols': ['File', 'Num', 'Current Order'],
        'bash.masters.esmsFirst': False,
        'bash.masters.selectedFirst': False,
        'bash.masters.sort': 'Num',
        'bash.masters.colReverse': {},
        'bash.masters.colWidths': {
            'File': 80,
            'Num': 30,
            'Current Order': 60,
            'Indices': 50,
            'Current Index': 50,
        },
        #--Wrye Bash: Mod Docs
        'bash.modDocs.dir': None,
        #--Installers
        'bash.installers.cols': ['Package', 'Order', 'Modified', 'Size',
                                 'Files'],
        'bash.installers.colReverse': {},
        'bash.installers.sort': 'Order',
        'bash.installers.colWidths': {
            'Package': 230,
            'Order': 25,
            'Modified': 135,
            'Size': 75,
            'Files': 55,
        },
        'bash.installers.page': 0,
        'bash.installers.isFirstRun': True,
        'bash.installers.enabled': True,
        'bash.installers.autoAnneal': True,
        'bash.installers.autoWizard': True,
        'bash.installers.wizardOverlay': True,
        'bash.installers.fastStart': True,
        'bash.installers.autoRefreshBethsoft': False,
        'bash.installers.autoRefreshProjects': True,
        'bash.installers.ignore_fomods': False,
        'bash.installers.validate_fomods': True,
        'bash.installers.removeEmptyDirs': True,
        'bash.installers.skipScreenshots': False,
        'bash.installers.skipScriptSources': False,
        'bash.installers.skipImages': False,
        'bash.installers.skipDocs': False,
        'bash.installers.skipDistantLOD': False,
        'bash.installers.skipLandscapeLODMeshes': False,
        'bash.installers.skipLandscapeLODTextures': False,
        'bash.installers.skipLandscapeLODNormals': False,
        'bash.installers.skipTESVBsl': True,
        'bash.installers.skipPDBs': False,
        'bash.installers.allowOBSEPlugins': True,
        'bash.installers.rename_docs': True,
        'bash.installers.renameStrings': True,
        'bash.installers.redirect_csvs': True,
        'bash.installers.redirect_docs': True,
        'bash.installers.redirect_scripts': True,
        'bash.installers.sortProjects': False,
        'bash.installers.sortActive': False,
        'bash.installers.sortStructure': False,
        'bash.installers.conflictsReport.showLower': True,
        'bash.installers.conflictsReport.showInactive': False,
        'bash.installers.conflictsReport.showBSAConflicts': True,
        'bash.installers.goodDlls': {},
        'bash.installers.badDlls': {},
        'bash.installers.onDropFiles.action': None,
        'bash.installers.commentsSplitterSashPos': 0,
        'bash.installers.import_order.create_markers': True,
        'bash.installers.import_order.what': 'imp_all',
        #--Wrye Bash: Wizards
        'bash.fomod.size': (600, 500),
        'bash.fomod.pos': DEFAULT_POSITION,
        'bash.fomod.use_table': False,
        'bash.wizard.size': (600, 500),
        'bash.wizard.pos': DEFAULT_POSITION,
        #--Wrye Bash: INI Tweaks
        'bash.ini.cols': ['File', 'Installer'],
        'bash.ini.sort': 'File',
        'bash.ini.colReverse': {},
        'bash.ini.sortValid': True,
        'bash.ini.colWidths': {
            'File': 300,
            'Installer': 100,
        },
        'bash.ini.choices': {},
        'bash.ini.choice': 0,
        #--Wrye Bash: Mods
        'bash.mods.autoGhost': False,
        'bash.mods.auto_flag_esl': True,
        'bash.mods.cols': ['File', 'Load Order', 'Installer', 'Modified',
                           'Size', 'Author', 'CRC'],
        'bash.mods.esmsFirst': False,
        'bash.mods.selectedFirst': False,
        'bash.mods.sort': 'Load Order',
        'bash.mods.colReverse': {},
        'bash.mods.colWidths': {
            'Author': 100,
            'File': 200,
            'Group': 10,
            'Installer': 100,
            'Load Order': 25,
            'Indices': 50,
            'Modified': 135,
            'Rating': 10,
            'Size': 75,
            'CRC': 60,
            'Mod Status': 50,
        },
        'bash.mods.details.colWidths': {},
        'bash.mods.details.colReverse': {},
        'bash.mods.renames': {},
        'bash.mods.scanDirty': True,
        'bash.mods.ignore_dirty_vanilla_files': True,
        'bash.mods.export.skip': '',
        'bash.mods.export.deprefix': '',
        'bash.mods.export.skipcomments': False,
        #--Launchers - see launcher_settings in settings_dialog. This game's
        # custom ones:
        # {os_name: {uid: {'path'|'args'|'start_in'|'icon': value}}}
        'bash.launchers.custom': {},
        # the types of status bar buttons listed in the Status Bar page
        'bash.launchers.shown': {'predefined': True, 'custom': True,
            'other': True, 'hidden': True, 'not_found': False},
        #--Wrye Bash: Saves
        'bash.saves.cols': ['File', 'Modified', 'Size', 'PlayTime', 'Player',
                            'Cell'],
        'bash.saves.sort': 'Modified',
        'bash.saves.colReverse': {
            'Modified': True,
        },
        'bash.saves.colWidths': {
            'File': 375,
            'Modified': 135,
            'Size': 65,
            'PlayTime': 50,
            'Player': 70,
            'Cell': 80,
        },
        'bash.saves.details.colWidths': {},
        'bash.saves.details.colReverse': {},
        #--Wrye Bash: BSAs
        'bash.BSAs.cols': ['File', 'Modified', 'Size'],
        'bash.BSAs.sort': 'File',
        'bash.BSAs.colReverse': {
            'Modified': True,
        },
        'bash.BSAs.colWidths': {
            'File': 150,
            'Modified': 150,
            'Size': 75,
        },
        #--Wrye Bash: Screenshots
        'bash.screens.cols': ['File', 'Modified', 'Size'],
        'bash.screens.sort': 'File',
        'bash.screens.colReverse': {
            'Modified': True,
        },
        'bash.screens.colWidths': {
            'File': 100,
            'Modified': 150,
            'Size': 75,
        },
        'bash.screens.jpgQuality': 95,
        'bash.screens.jpgCustomQuality': 75,
        #--BOSS/LOOT:
        'BOSS.ClearLockTimes': True,
        'BOSS.UseGUI': False,
        'LOOT.AutoSort': False,
    }
    bush_game.update_settings(def_setts)
    return def_setts

def initSettings(bush_game, ask_yes=None, *, _dat='BashSettings.dat',
                 _bak='BashSettings.dat.bak'):
    """Init user settings from files and load the defaults."""
    def _load(dat_file=_dat):
    # bolt.PickleDict.load() handles EOFError, ValueError falling back to bak
        return bolt.Settings( # calls PickleDict.load() and copies loaded data
            bolt.PickleDict(dirs['saveBase'].join(dat_file)), def_settings)
    _dat = dirs['saveBase'].join(_dat)
    _bak = dirs['saveBase'].join(_bak)
    def _loadBakOrEmpty(delBackup=False, ignoreBackup=False):
        _dat.remove()
        if delBackup: _bak.remove()
        # bolt machinery will automatically load the backup - bypass it if
        # user did, by temporarily renaming the .bak file
        if ignoreBackup: env.move_to(_bak, f'{_bak}.ignore')
        # load the .bak file, or an empty settings dict saved to disc at exit
        loaded = _load()
        if ignoreBackup: env.move_to(GPath(f'{_bak}.ignore'), _bak)
        return loaded
    #--Set bass.settings ------------------------------------------------------
    def_settings = _get_default_settings(bush_game)
    try:
        bass.settings = _load()
    except pickle.UnpicklingError as err:
        msg = _("Error reading the Wrye Bash Settings database (the error is "
            "'%(settings_err)s'). This is probably not recoverable with the "
            "current file. Do you want to try the backup "
            "%(settings_file_name)s (it will have all your settings from the "
            "second to last time that you used Wrye Bash)?") % {
                'settings_err': repr(err),
                'settings_file_name': 'BashSettings.dat'}
        if ask_yes is None: # headless mode
            raise BoltError(msg)
        if ask_yes(None, msg, _('Settings Load Error')):
            try:
                bass.settings = _loadBakOrEmpty()
            except pickle.UnpicklingError as err:
                msg = _("Error reading the backup Wrye Bash Settings database "
                    "(the error is '%(settings_err)s'). This is probably not "
                    "recoverable with the current file. Do you want to delete "
                    "the corrupted settings and load Wrye Bash without your "
                    "saved settings (choosing 'No' will cause Wrye Bash to "
                    "exit)?") % {'settings_err': repr(err)}
                delete = ask_yes(None, msg, _('Settings Load Error'))
                if delete:
                    bass.settings = _loadBakOrEmpty(delBackup=True)
                else:
                    raise
        else:
            msg = _("Do you want to delete the corrupted settings and load "
                    "Wrye Bash without your saved settings (choosing 'No' "
                    "will cause Wrye Bash to exit)?")
            delete = ask_yes(None, msg, _('Settings Load Error'))
            if delete: # Ignore bak but don't delete, overwrite on exit instead
                bass.settings = _loadBakOrEmpty(ignoreBackup=True)
            else:
                raise
    paths.pluginEncoding = bass.settings['bash.pluginEncoding']

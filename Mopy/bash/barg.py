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
"""This module parses the command line that was used to start Wrye Bash."""

import argparse

def parse():
    """Helper function to define commandline arguments"""
    parser = argparse.ArgumentParser()

    #### Groups ####
    def arg(group, dashed, descr, dest, action='store', dflt=None):
        group.add_argument(dashed, descr, dest=dest, action=action,
                           default='' if dflt is None else dflt,
                           help=h) # so we can wrap help but not too much

    ### Path Group ###
    pathGroup = parser.add_argument_group('Path Arguments',
        'All path arguments must be absolute paths and use either forward '
        r'slashes (/) or two backward slashes (\\). All of these can also '
        'be set in the ini (where you can also use relative paths) and if '
        'set in both cmd line takes precedence.')
    # oblivionPath #
    h = ("Specifies the game directory (the one containing the game's exe). "
         'Use this argument if Wrye Bash is located outside of the game '
         'directory, and automatic detection failed to find it.')
    arg(pathGroup, '-o', '--oblivionPath', dest='oblivionPath')
    # oblivionMods #
    h = 'Specifies the Game Mods (Bash root) directory.'
    arg(pathGroup, '-m', '--oblivionMods', dest='oblivionMods')

    ### User Path Group ###
    userPathGroup = parser.add_argument_group('User Directory Arguments',
        'These arguments allow you to specify your user directories in '
        'several ways. These are only useful if the regular procedure for '
        'getting the user directory fails.')
    # personalPath #
    h = (r"Specify the user's personal directory. (Like \"C:\Documents and "
         r'Settings\Wrye\My Documents") If you need to set this then you '
         r'probably need to set -l too.')
    arg(userPathGroup, '-p', '--personalPath', dest='personalPath')
    # localAppDataPath #
    h = ("Specify the user's local application data directory. If you need "
         'to set this then you probably need to set -p too.')
    arg(userPathGroup, '-l', '--localAppDataPath', dest='localAppDataPath')

    ### Backup Group ###
    backupGroup = parser.add_argument_group('Backup and Restore Arguments',
        'These arguments allow you to do backup and restore settings '
        'operations.')
    # backup #
    h = ('Backup all Wrye Bash settings to an archive file before the app '
         'launches. You have to specify the filepath with the -f/--filename '
         'option. If also -r is specified Wrye Bash will not start.')
    arg(backupGroup, '-b', '--backup', dest='backup', action='store_true',
        dflt=False)
    # restore #
    h = ('Restore all Wrye Bash settings from an archive file before the app '
         'launches. You have to specify the filepath with the -f/--filename '
         'option. If also -b is specified Wrye Bash will not start.')
    arg(backupGroup, '-r', '--restore', dest='restore', action='store_true',
        dflt=False)
    # filename #
    h = (u"The file to use with the -r or -b options. For -r must be a '.7z' "
         'backup file or a dir where such a file was extracted. For -b must '
         u"be a valid path to a '.7z' file that will be overwritten if it "
         u"exists.")
    arg(backupGroup, '-f', '--filename', dest='filename')
    # quietquit #
    h = ('Close Wrye Bash after creating or restoring backup and do not '
         'display any prompts or message dialogs.')
    arg(backupGroup, '-q', '--quiet-quit', dest='quietquit',
        action='store_true', dflt=False)

    ### Bashed Patch Group ###
    patchGroup = parser.add_argument_group('Bashed Patch Arguments',
        'These arguments build a Bashed Patch without opening the '
        'main Wrye Bash window.')
    h = 'Build a Bashed Patch and exit without opening the main window.'
    patchGroup.add_argument('--build-bashed-patch', action='store_true',
                            dest='buildBashedPatch', default=False, help=h)
    h = ('Name of the Bashed Patch plugin to build. Defaults to '
         "'Bashed Patch, 0.esp'.")
    patchGroup.add_argument('--bashed-patch-name', action='store',
                            dest='bashedPatchName',
                            default='Bashed Patch, 0.esp', help=h)

    #### Individual Arguments ####
    parser.add_argument('-d', '--debug',
                        action='store_true',
                        dest='debug',
                        help='DEPRECATED. This does nothing anymore. Debug '
                             'printing is now always enabled.')
    parser.add_argument('--no-uac',
                        action='store_true',
                        dest='noUac',
                        help='DEPRECATED. This does nothing anymore. Wrye '
                             'Bash no longer offers to restart itself with '
                             'administrator privileges.')
    parser.add_argument('--uac',
                        action='store_true',
                        dest='uac',
                        help='DEPRECATED. This does nothing anymore. Wrye '
                             'Bash no longer offers to restart itself with '
                             'administrator privileges.')
    parser.add_argument('--genHtml', default=None, help=argparse.SUPPRESS)
    parser.add_argument('-L', '--Language',
                        action='store',
                        default=u'',
                        dest='language',
                        help='Specify the user language overriding the '
                             'system language settings.')
    parser.add_argument('-n', '--unsupported',
                        action='store_true',
                        help='Allow Wrye Bash to run on unsupported operating '
                             'systems [EXPERIMENTAL].')
    # Deprecated, ignored - only kept so old shortcuts still start Bash
    parser.add_argument('-u', '--userPath', dest='userPath',
                        help=argparse.SUPPRESS)
    # Deprecated alias for --unsupported
    parser.add_argument('--unix', action='store_true', dest='unsupported',
                        help=argparse.SUPPRESS)
    # parse and error check backup options
    args = parser.parse_args()
    if args.backup and args.restore:
        parser.error('You specified both backup and restore')
    elif (args.backup or args.restore) and not args.filename:
        parser.error('You must specify a filename for use with backup/restore')
    elif args.buildBashedPatch and (args.backup or args.restore):
        parser.error('Cannot build a Bashed Patch while backing up or '
                     'restoring settings')
    return args

_short_to_long = {
    '-b': '--backup',
    '-d': '--debug',
    '-f': '--filename',
    '-L': '--Language',
    '-l': '--localAppDataPath',
    '-m': '--oblivionMods',
    '-n': '--unsupported',
    '-o': '--oblivionPath',
    '-p': '--personalPath',
    '-q': '--quiet-quit',
    '-r': '--restore',
    '-u': '--userPath',
}

def convert_to_long_options(sysargv):
    sysargv = list(sysargv)
    for j, arg in enumerate(sysargv):
        if arg in _short_to_long:
            sysargv[j] = _short_to_long[arg]
    return sysargv

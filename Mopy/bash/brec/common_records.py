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
"""Builds on the rest of brec to provide full definitions and base classes for
some commonly needed records."""

from collections import defaultdict
from functools import cache
from itertools import chain
from operator import attrgetter, itemgetter

from . import utils_constants
from .advanced_elements import AttrValDecider, MelSimpleArray, MelSorted, \
    MelUnion
from .basic_elements import AttrsCompare, MelBase, MelFid, MelSimpleGroups, \
    MelFixedString, MelFloat, MelGroup, MelGroups, MelLString, MelNull, \
    MelSequential, MelSInt32, MelString, MelStruct, MelUInt8Bool, MelUInt32, \
    MelUInt32Flags, MelULong64, MelUInt32Bool
from .common_subrecords import MelBounds, MelColor, MelColorInterpolator, \
    MelDebrData, MelDescription, MelEdid, MelImpactDataset, \
    MelValueInterpolator
from .record_structs import MelRecord, MelSet
from .utils_constants import FID, FormId, gen_coed_key
from .. import bass, bolt, bush, paths
from ..bolt import Flags, ChardetStr, StripNewlines, flag, to_unix_newlines
from ..paths import FName, decoder, to_win_newlines

#------------------------------------------------------------------------------
# Mixins ----------------------------------------------------------------------
#------------------------------------------------------------------------------
class AMreWithItems(MelRecord):
    """Mixin class for record types that contain a list of items (see
    common_subrecords.AMelItems)."""
    def keep_fids(self, keep_plugins):
        super().keep_fids(keep_plugins)
        self.items = [i for i in self.items if i.item.mod_fn in keep_plugins]

#------------------------------------------------------------------------------
class AMreWithKeywords(MelRecord):
    """Mixin class for record types that contain a list of keywords (see
    common_subrecords.MelKeywords)."""
    def keep_fids(self, keep_plugins):
        super().keep_fids(keep_plugins)
        self.keywords = [k for k in self.keywords if k.mod_fn in keep_plugins]

#------------------------------------------------------------------------------
class AMreActor(AMreWithItems):
    """Mixin class for Creatures and NPCs."""
    def keep_fids(self, keep_plugins):
        super().keep_fids(keep_plugins)
        self.spells = [s for s in self.spells if s.mod_fn in keep_plugins]
        self.factions = [f for f in self.factions if
                         f.faction.mod_fn in keep_plugins]

# PluginStr overrides
class _CaseSensitiveStr(ChardetStr):
    _ci_comparison = False

    def _decode(self):
        # in addition to super normalize all newlines
        super()._decode()
        self._decoded_str = to_unix_newlines(self._decoded_str)

class _AuthorStr(_CaseSensitiveStr, StripNewlines):

    def _decode(self):
        # remove all newlines - bypass _CaseSensitiveStr._decode
        super(_CaseSensitiveStr, self)._decode()

class _DescrStr(_CaseSensitiveStr):

    def _decode(self):
        # in addition to super convert all newlines to CR-LF - description only
        super()._decode()
        self._decoded_str = to_win_newlines(self._decoded_str)

class MasterStr(ChardetStr):
    """The name of a master of a plugin or a save."""

    def _decode(self):
        if self._preferred_encoding: super()._decode() # we encoded it
        else: self._decoded_str = str(decode_master(self[:])) # drop our type

    @classmethod
    def from_unicode(cls, uni_str, force_encoding=None):
        return cls._encode_with(uni_str, force_encoding or
            paths.pluginEncoding or 'cp1252') # as in plugins.txt

class _AMelAppend(MelBase):
    """Mixin for elements that append what they load to a list attribute."""

    def getDefaulters(self, mel_set_instance):
        mel_set_instance.listers.add(self.attr)

    def load_mel(self, record, ins, sub_type, size_, *debug_strs):
        getattr(record, self.attr).append(
            self.load_bytes(ins, size_, *debug_strs))

class _MelMaster(_AMelAppend, MelString):
    _wrapper_bytes_type = MasterStr

class _MelMasterSize(_AMelAppend, MelULong64): pass

class _MelChardet(MelString):
    """Falls back to chardet to decode the string and compares case
    sensitive. **Only** use for MelAuth and MelDesc."""
    _wrapper_bytes_type = _CaseSensitiveStr

#------------------------------------------------------------------------------
# Base classes ----------------------------------------------------------------
#------------------------------------------------------------------------------
class AMreCell(MelRecord):
    """Base class for CELL records."""
    rec_sig = b'CELL'
    # All 'reference' types, i.e. record types that occur in CELL/WLRD groups
    # and place some sort of thing into the cell (e.g. ACHR, REFR, PMIS, etc.)
    ref_types = set()
    interior_temp_extra = set()

    class HeaderFlags(MelRecord.HeaderFlags):
        persistent: bool = flag(10)
        off_limits: bool = flag(17) # interior CELL
        cant_wait: bool = flag(19)

    def getBsb(self):
        """Returns tesfile block and sub-block indices for cells in this group.
        For interior cell, bsb is (blockNum,subBlockNum). For exterior cell,
        bsb is ((blockY,blockX),(subblockY,subblockX)). Needs short fids!"""
        #--Interior cell
        if self.flags.isInterior:
            baseFid = self.fid.object_dex
            return baseFid % 10, baseFid % 100 // 10
        #--Exterior cell
        else:
            x, y = self.posX or 0, self.posY or 0  # posXY can be None
            return (y // 32, x // 32), (y // 8, x // 8) # YX- ready for packing

    @classmethod
    def nested_records_sigs(cls):
        return {*cls.ref_types, *cls.interior_temp_extra}

#------------------------------------------------------------------------------
class AMreEyes(MelRecord):
    """Base class for EYES records."""
    rec_sig = b'EYES'

    class HeaderFlags(MelRecord.HeaderFlags):
        not_playable: bool = flag(2) # since Skyrim

#------------------------------------------------------------------------------
class AMreFlst(MelRecord):
    """Base class for FLST records."""
    rec_sig = b'FLST'
    __slots__ = ('mergeOverLast', 'mergeSources', 'items', 'de_records',
                 're_records')

    def __init__(self, header, ins=None, do_unpack=True):
        super().__init__(header, ins, do_unpack=do_unpack)
        self.mergeOverLast = False #--Merge overrides last mod merged
        self.mergeSources = None #--Set to list by other functions
        self.items = None #--Set of items included in list
        #--Set of items deleted by list (Deflst mods) unused for Skyrim
        self.de_records = None #--Set of items deleted by list (Deflst mods)
        self.re_records = None # unused, needed by patcher

    def keep_fids(self, keep_plugins):
        super().keep_fids(keep_plugins)
        self.formIDInList = [f for f in self.formIDInList if
                             f.mod_fn in keep_plugins]

    def merge_list(self, other, otherMod):
        """Merges newLevl settings and entries with self.
        Requires that: self.items, other.de_records be defined."""
        self_fids, other_fids = self.formIDInList, other.formIDInList
        #--Remove items based on other.removes
        if other.de_records:
            removeItems = self.items & other.de_records
            self_fids[:] = (fi for fi in self_fids if fi not in removeItems)
            self.items |= other.de_records
        #--Add new items from other
        newItems = {fi for fi in other_fids if fi not in self.items}
        if newItems:
            self_fids.extend(newItems)
            self.items |= newItems
        #--Is merged list different from other? (And thus written to patch.)
        self.mergeOverLast = len(self_fids) != len(other_fids) or any(
            s != o for s, o in zip(self_fids, other_fids))
        if self.mergeOverLast:
            self.mergeSources.append(otherMod)
        else:
            self.mergeSources = [otherMod]
        self.setChanged() ##: maybe only if mergeOverLast?

    def get_entries(self):
        return {*self.formIDInList}

#------------------------------------------------------------------------------
class AMreGlob(MelRecord):
    """Base class for GLOB records."""
    rec_sig = b'GLOB'

    melSet = MelSet(
        MelEdid(),
        MelFixedString(b'FNAM', 'global_format'),
        # Rather stupidly all values, despite their designation (short, long,
        # float, bool (FO4)), are stored as floats - which means that very
        # large integers lose precision
        MelFloat(b'FLTV', 'global_value'),
    )

#------------------------------------------------------------------------------
@cache # adding or removing the file must not change the name
def decode_master(master_bstr: bytes, *, __avoid=('utf8', 'utf-8')) -> FName:
    """Decode the name of a master of a plugin or a save as cp1252, as the
    names in plugins.txt. A plugin with some other name can't be active, but
    find it if we have it, else use the encoding in the settings."""
    if master_bstr.isascii(): return FName(master_bstr.decode('ascii'))
    for encoding in ('cp1252', paths.pluginEncoding, None): # None: detect it
        fn_master = FName(decoder(master_bstr, encoding, __avoid))
        mod_path = bass.dirs['mods'].join(fn_master)
        if mod_path.is_file() or mod_path.ghost.is_file():
            return fn_master
    return FName(decoder(master_bstr, paths.pluginEncoding or 'cp1252',
                         __avoid))

#------------------------------------------------------------------------------
class AMreHeader(MelRecord):
    """File header.  Base class for all 'TES4' like records."""
    # Set per game, the value that nextObject defaults to
    next_object_default = 0x800

    class HeaderFlags(MelRecord.HeaderFlags):
        esm_flag: bool = flag(0)
        optimized: bool = flag(4)

    class MelMasterNames(MelSequential):
        """Handles both MAST and DATA, but turns them into two separate lists.
        This is done to make updating the master list much easier. Starfield
        does not feature DATA in the TES4 record anymore. Set has_sizes=False
        if the game in question follows Starfield in this."""
        def __init__(self, has_sizes=True):
            self._has_sizes = has_sizes
            super().__init__(_MelMaster(b'MAST', 'plugin_masters'),
                _MelMasterSize(b'DATA', 'master_sizes') if has_sizes else None)

        def dumpData(self,record,out):
            record._truncate_master_sizes()
            mel_mast, *mel_data = self.elements
            for i, master_name in enumerate(record.masters):
                mel_mast.packSub(out, master_name.reencode(None))
                for mel_size in mel_data: # interleave the DATA, if we have it
                    mel_size.packSub(out, mel_size.packer(
                        record.master_sizes[i]))

    class MelAuthor(MelString):
        _wrapper_bytes_type = _AuthorStr
        def __init__(self):
            super().__init__(b'CNAM', 'author_pstr',
                             maxSize=bush.game.Esp.max_author_length)

    class MelDescription(MelString):
        _wrapper_bytes_type = _DescrStr
        def __init__(self):
            super().__init__(b'SNAM', 'description_pstr',
                             maxSize=bush.game.Esp.max_desc_length)

    @property
    def description(self):
        return to_unix_newlines(str(self.description_pstr or ''))
    @description.setter
    def description(self, new_desc):
        self.description_pstr = _DescrStr.from_unicode(
            to_win_newlines(new_desc)) # we may dump the bytes as they are

    @property
    def author(self):
        return str(self.author_pstr or '')
    @author.setter
    def author(self, new_author):
        self.author_pstr = _AuthorStr.from_unicode(new_author)

    def loadData(self, ins, endPos, *, file_offset=0):
        """Loads data from input stream - we need to grab the masters as
        soon as possible due to ONAM needing FID wrapping."""
        super().loadData(ins, endPos, file_offset=file_offset)
        self.set_form_id_type(ins)
        self._truncate_master_sizes()

    def set_form_id_type(self, ins):
        """Set the global FORM_ID type, used by FID to generate formIDs."""
        if utils_constants.FORM_ID is None:
            in_overlay_plugin = getattr(self.flags1, 'overlay_flag', False)
            utils_constants.FORM_ID = FormId.from_masters(
                (*self.masters_paths, ins.inName), in_overlay_plugin)

    def _truncate_master_sizes(self):
        # Starfield (and newer, most likely) don't have DATA and so don't have
        # a master_sizes either
        if hasattr(self, 'master_sizes'):
            num_masters = self.num_masters
            num_sizes = len(self.master_sizes)
            # TODO(inf) For Morrowind, this will have to query the files for
            #  their size and then store that
            # Just in case, truncate or pad the sizes with zeroes as needed
            if num_masters != num_sizes:
                bolt.deprint(f'Masters sizes array mismatch - masters '
                             f'{num_masters}, master sizes {num_sizes}')
            self.master_sizes = self.master_sizes[:num_masters] + [0] * (
                    num_masters - num_sizes) # [] * (-n) == []

    def getNextObject(self):
        """Gets next object index and increments it for next time."""
        self.nextObject += 1
        self.setChanged()
        return self.nextObject - 1

    @property
    def masters(self):
        return self.plugin_masters

    @masters.setter
    def masters(self, new_masters):
        # TODO below must be per plugin or use bolt.PluginEncoding or... -> note we dump in cp1252
        old_masters = self.plugin_masters
        # keep the bytes of the masters we don't rename
        old_strs = {str(m): m for m in old_masters}
        self.plugin_masters = [MasterStr.from_unicode(
            old_strs.get(str(x), str(x)), force_encoding='cp1252')
            for x in new_masters]
        # TODO(inf) For Morrowind, this will have to query the files for
        #  their size and then store that - till then keep the ones we have
        if hasattr(self, 'master_sizes') and len(old_masters) != len(
                self.plugin_masters): # else some were renamed at most
            old_sizes = dict(zip(old_masters, self.master_sizes))
            self.master_sizes = [old_sizes.get(m, 0) for m in
                                 self.plugin_masters]

    @property
    def num_masters(self): return len(self.plugin_masters)

    @property
    def masters_paths(self) -> list[FName]:
        """The masters as FNames - use this whenever we need the strings."""
        return [FName(str(x)) for x in self.masters]

#------------------------------------------------------------------------------
class AMreImad(MelRecord):
    """Base class for Image Space Adapters. This is perhaps the weirdest record
    implementation in our codebase. There is a ton of duplication and it's
    really ugly to implement, so we generate most of the subrecords and
    counters programmatically."""
    rec_sig = b'IMAD'

    class imad_dof_flags(Flags):
        mode_front: bool
        mode_back: bool
        no_sky: bool
        blur_radius_bit_2: bool
        blur_radius_bit_1: bool
        blur_radius_bit_0: bool

        @property
        def blur_radius(self) -> int:
            return self._field & 0b111

        @blur_radius.setter
        def blur_radius(self, new_radius: int) -> None:
            self._field = (self._field & ~0b111) | (new_radius & 0b111)

    dnam_attrs1 = (
        'eye_adapt_speed_mult', 'eye_adapt_speed_add',
        'bloom_blur_radius_mult', 'bloom_blur_radius_add',
        'bloom_threshold_mult', 'bloom_threshold_add', 'bloom_scale_mult',
        'bloom_scale_add', 'target_lum_min_mult', 'target_lum_min_add',
        'target_lum_max_mult', 'target_lum_max_add', 'sunlight_scale_mult',
        'sunlight_scale_add', 'sky_scale_mult', 'sky_scale_add',
        'unknown_08_mult', 'unknown_48_add', 'unknown_09_mult',
        'unknown_49_add', 'unknown_0a_mult', 'unknown_4a_add',
        'unknown_0b_mult', 'unknown_4b_add', 'unknown_0c_mult',
        'unknown_4c_add', 'unknown_0d_mult', 'unknown_4d_add',
        'unknown_0e_mult', 'unknown_4e_add', 'unknown_0f_mult',
        'unknown_4f_add', 'unknown_10_mult', 'unknown_50_add',
        'saturation_mult', 'saturation_add', 'brightness_mult',
        'brightness_add', 'contrast_mult', 'contrast_add', 'unknown_14_mult',
        'unknown_54_add', 'tint_color', 'blur_radius',
        'double_vision_strength', 'radial_blur_strength',
        'radial_blur_ramp_up', 'radial_blur_start')
    dnam_counters1 = tuple(f'{x}_count' for x in dnam_attrs1)
    dnam_attrs2 = ('dof_strength', 'dof_distance', 'dof_range')
    dnam_counters2 = tuple(f'{x}_count' for x in dnam_attrs2)
    dnam_attrs3 = ('radial_blur_ramp_down', 'radial_blur_down_start',
                   'fade_color', 'motion_blur_strength')
    dnam_counters3 = tuple(f'{x}_count' for x in dnam_attrs3)
    dnam_counter_mapping = dict(zip(chain(dnam_counters1, dnam_counters2,
        dnam_counters3), chain(dnam_attrs1, dnam_attrs2, dnam_attrs3)))
    imad_sig_attr = [
        (b'BNAM', 'blur_radius'),
        (b'VNAM', 'double_vision_strength'),
        (b'TNAM', 'tint_color'),
        (b'NAM3', 'fade_color'),
        (b'RNAM', 'radial_blur_strength'),
        (b'SNAM', 'radial_blur_ramp_up'),
        (b'UNAM', 'radial_blur_start'),
        (b'NAM1', 'radial_blur_ramp_down'),
        (b'NAM2', 'radial_blur_down_start'),
        (b'WNAM', 'dof_strength'),
        (b'XNAM', 'dof_distance'),
        (b'YNAM', 'dof_range'),
        (b'NAM4', 'motion_blur_strength'),
        (b'\x00IAD', 'eye_adapt_speed_mult'),
        (b'\x40IAD', 'eye_adapt_speed_add'),
        (b'\x01IAD', 'bloom_blur_radius_mult'),
        (b'\x41IAD', 'bloom_blur_radius_add'),
        (b'\x02IAD', 'bloom_threshold_mult'),
        (b'\x42IAD', 'bloom_threshold_add'),
        (b'\x03IAD', 'bloom_scale_mult'),
        (b'\x43IAD', 'bloom_scale_add'),
        (b'\x04IAD', 'target_lum_min_mult'),
        (b'\x44IAD', 'target_lum_min_add'),
        (b'\x05IAD', 'target_lum_max_mult'),
        (b'\x45IAD', 'target_lum_max_add'),
        (b'\x06IAD', 'sunlight_scale_mult'),
        (b'\x46IAD', 'sunlight_scale_add'),
        (b'\x07IAD', 'sky_scale_mult'),
        (b'\x47IAD', 'sky_scale_add'),
        (b'\x08IAD', 'unknown_08_mult'),
        (b'\x48IAD', 'unknown_48_add'),
        (b'\x09IAD', 'unknown_09_mult'),
        (b'\x49IAD', 'unknown_49_add'),
        (b'\x0AIAD', 'unknown_0a_mult'),
        (b'\x4AIAD', 'unknown_4a_add'),
        (b'\x0BIAD', 'unknown_0b_mult'),
        (b'\x4BIAD', 'unknown_4b_add'),
        (b'\x0CIAD', 'unknown_0c_mult'),
        (b'\x4CIAD', 'unknown_4c_add'),
        (b'\x0DIAD', 'unknown_0d_mult'),
        (b'\x4DIAD', 'unknown_4d_add'),
        (b'\x0EIAD', 'unknown_0e_mult'),
        (b'\x4EIAD', 'unknown_4e_add'),
        (b'\x0FIAD', 'unknown_0f_mult'),
        (b'\x4FIAD', 'unknown_4f_add'),
        (b'\x10IAD', 'unknown_10_mult'),
        (b'\x50IAD', 'unknown_50_add'),
        (b'\x11IAD', 'saturation_mult'),
        (b'\x51IAD', 'saturation_add'),
        (b'\x12IAD', 'brightness_mult'),
        (b'\x52IAD', 'brightness_add'),
        (b'\x13IAD', 'contrast_mult'),
        (b'\x53IAD', 'contrast_add'),
        (b'\x14IAD', 'unknown_14_mult'),
        (b'\x54IAD', 'unknown_54_add'),
    ]
    special_impls: defaultdict[bytes, type[MelBase]] = defaultdict(
        lambda: MelValueInterpolator)
    # Doing it this way avoids PyCharm complaining about type mismatch
    special_impls[b'TNAM'] = MelColorInterpolator
    special_impls[b'NAM3'] = MelColorInterpolator

#------------------------------------------------------------------------------
class AMreLeveledList(MelRecord):
    """Base class for leveled item/creature/npc/spells.

    It uses the following attributes:
    Class attributes:
        _top_copy_attrs -> List of attributes to modify by copying when merging
        _entry_copy_attrs -> List of attributes to modify by copying for each
                             list entry when merging
    Instance attributes:
        entries -> List of items. Each must have at least 'listId' and
                   otherwise must have all the attributes defined in
                   _entry_copy_attrs.
        flags -> Flags field. See MelLLFlags."""
    _top_copy_attrs: tuple[str, ...]
    _entry_copy_attrs: tuple[str, ...]
    __slots__ = ('mergeOverLast', 'mergeSources', 'items', 'de_records',
                 're_records')
                # + ['flags', 'entries'] # define those in the subclasses

    def __init__(self, header, ins=None, do_unpack=True):
        super().__init__(header, ins, do_unpack=do_unpack)
        self.mergeOverLast = False #--Merge overrides last mod merged
        self.mergeSources = None #--Set to list by other functions
        self.items = None #--Set of items included in list
        self.de_records = None #--Set of items deleted by list (Delev and Relev mods)
        self.re_records = None #--Set of items relevelled by list (Relev mods)

    def keep_fids(self, keep_plugins):
        super().keep_fids(keep_plugins)
        self.entries = [entry for entry in self.entries if
                        entry.listId.mod_fn in keep_plugins]

    def merge_list(self, other, otherMod):
        """Merges newLevl settings and entries with self.
        Requires that self.items, other.de_records and other.re_records be
        defined."""
        #--Relevel or not?
        if other.re_records:
            for attr in self.__class__._top_copy_attrs:
                setattr(self, attr, getattr(other, attr))
            self.flags = other.flags() # Flags copy!
        else:
            for attr in self.__class__._top_copy_attrs:
                otherAttr = getattr(other, attr)
                try: # a group that other lacks is not None but empty
                    is_set = otherAttr.has_mel_data()
                except AttributeError: # not a group
                    is_set = otherAttr is not None
                if is_set:
                    setattr(self, attr, otherAttr)
            self.flags |= other.flags
        #--Remove items based on other.removes
        if other.de_records or other.re_records:
            removeItems = self.items & (other.de_records | other.re_records)
            self.entries = [entry for entry in self.entries if entry.listId not in removeItems]
            self.items = (self.items | other.de_records) - other.re_records
        #--Add new items from other
        new_entries = [e for e in other.entries if e.listId not in self.items]
        self.entries.extend(new_entries)
        # Check if merging exceeded the counter's limit and, if so, truncate it
        # and warn. Note that pre-Skyrim games do not have this limitation.
        max_lvl_size = bush.game.Esp.max_lvl_list_size
        if max_lvl_size and len(self.entries) > max_lvl_size:
            # TODO(inf) In the future, offer an option to auto-split these into
            #  multiple sub-lists instead
            bolt.deprint(f"Merging changes from mod '{otherMod}' to leveled "
                         f"list {self!r} caused it to exceed {max_lvl_size:d} "
                         f"entries. Truncating back to {max_lvl_size:d}, you "
                         f"will have to fix this manually!")
            self.entries = self.entries[:max_lvl_size]
        all_entry_attrs = self.__class__._entry_copy_attrs
        coed_attrs = ('item_owner', 'item_global', 'item_condition')
        if all(a in all_entry_attrs for a in coed_attrs):
            entry_sort_key = gen_coed_key(tuple(a for a in all_entry_attrs
                                                if a not in coed_attrs))
        else:
            entry_sort_key = attrgetter(*all_entry_attrs)
        if new_entries: # note we don't need to resort if we just removed items
            self.items.update(e.listId for e in new_entries)
            self.entries.sort(key=entry_sort_key)
        #--Is merged list different from other? (And thus written to patch.)
        ##: what if the list is marked mergeOverLast already (see _AListsMerger.scanModFile)
        # Check copy-attributes first, break if they are different
        self.mergeOverLast = len(self.entries) != len(other.entries) or \
            self.flags != other.flags or any(getattr(self, att) != getattr(
                other, att) for att in self.__class__._top_copy_attrs)
        if not self.mergeOverLast:
            # Then, check if any of the sort-attributes differs for any entry
            other.entries.sort(key=entry_sort_key) # first sort (len is equal)
            self.mergeOverLast = any(any(
                    getattr(e, a) != getattr(othe, a) for a in all_entry_attrs)
                for e, othe in zip(self.entries, other.entries))
        if self.mergeOverLast:
            self.mergeSources.append(otherMod)
        else:
            self.mergeSources = [otherMod]
        self.setChanged(self.mergeOverLast)

    def get_entries(self):
        return {list_entry.listId for list_entry in self.entries}

#------------------------------------------------------------------------------
class AMreMgefTes5(AMreWithKeywords):
    """Base class for MGEF records since Skyrim."""
    def keep_fids(self, keep_plugins):
        super().keep_fids(keep_plugins)
        self.mgef_sounds = [s for s in self.mgef_sounds
                            if s.ms_sound.mod_fn in keep_plugins]

#------------------------------------------------------------------------------
class AMreRace(MelRecord):
    """Base class for RACE records."""
    def keep_fids(self, keep_plugins):
        super().keep_fids(keep_plugins)
        self.eyes = [e for e in self.eyes if e.mod_fn in keep_plugins]
        self.hairs = [h for h in self.hairs if h.mod_fn in keep_plugins]

#------------------------------------------------------------------------------
class AMreRegn(MelRecord):
    """Base class for REGN records."""
    rec_sig = b'REGN'

    class HeaderFlags(MelRecord.HeaderFlags):
        border_region: bool = flag(6)

#------------------------------------------------------------------------------
class AMreWrld(MelRecord):
    """Base class for WRLD records."""
    rec_sig = b'WRLD'
    ref_types = set() # same as AMreCell
    exterior_temp_extra = [] # exterior cell temp cell references
    wrld_children_extra = [] # record sigs that appear in wrld children grup

    class HeaderFlags(MelRecord.HeaderFlags):
        cant_wait: bool = flag(19)

    @classmethod
    def nested_records_sigs(cls):
        return {*cls.ref_types, *cls.exterior_temp_extra,
                *cls.wrld_children_extra}

#------------------------------------------------------------------------------
class AMreWthr(MelRecord):
    """Base class for WTHR records."""
    def keep_fids(self, keep_plugins):
        super().keep_fids(keep_plugins)
        self.sounds = [s for s in self.sounds
                       if s.sound.mod_fn in keep_plugins]

#------------------------------------------------------------------------------
# Full classes ----------------------------------------------------------------
#------------------------------------------------------------------------------
class MreAstp(MelRecord):
    """Association Type."""
    rec_sig = b'ASTP'

    melSet = MelSet(
        MelEdid(),
        MelString(b'MPRT', 'male_parent_title'),
        MelString(b'FPRT', 'female_parent_title'),
        MelString(b'MCHT', 'male_child_title'),
        MelString(b'FCHT', 'female_child_title'),
        MelUInt32(b'DATA', 'family_association'),
    )

#------------------------------------------------------------------------------
class MreColl(MelRecord):
    """Collision Layer."""
    rec_sig = b'COLL'

    class _coll_flags(Flags):
        trigger_volume: bool
        sensor: bool
        navmesh_obstacle: bool

    melSet = MelSet(
        MelEdid(),
        MelDescription(),
        MelUInt32(b'BNAM', 'layer_index'),
        MelColor(b'FNAM'),
        MelUInt32Flags(b'GNAM', 'layer_flags', _coll_flags),
        MelString(b'MNAM', 'layer_name'),
        MelUInt32(b'INTV', 'interactables_count'),
        MelSorted(MelSimpleArray('collides_with', MelFid(b'CNAM'))),
    )

#------------------------------------------------------------------------------
class MreDebr(MelRecord):
    """Debris."""
    rec_sig = b'DEBR'

    melSet = MelSet(
        MelEdid(),
        MelGroups('debr_models',
            MelDebrData(),
            # Ignore texture hashes - they're only an optimization, plenty
            # of records in Skyrim.esm are missing them
            MelNull(b'MODT'),
        ),
    )

#------------------------------------------------------------------------------
class MreDlbr(MelRecord):
    """Dialog Branch."""
    rec_sig = b'DLBR'

    class _dlbr_flags(Flags):
        top_level: bool
        blocking: bool
        exclusive: bool

    melSet = MelSet(
        MelEdid(),
        MelFid(b'QNAM', 'dlbr_quest'),
        MelUInt32(b'TNAM', 'dlbr_category'),
        MelUInt32Flags(b'DNAM', 'dlbr_flags', _dlbr_flags),
        MelFid(b'SNAM', 'starting_topic'),
    )

#------------------------------------------------------------------------------
class MreDlvw(MelRecord):
    """Dialog View"""
    rec_sig = b'DLVW'

    melSet = MelSet(
        MelEdid(),
        MelFid(b'QNAM', 'dlvw_quest'),
        MelSimpleGroups('dlvw_branches', MelFid(b'BNAM')),
        MelSimpleGroups('dlvw_topics', MelFid(b'TNAM')),
        MelUInt32(b'ENAM', 'view_category'),
        MelUInt8Bool(b'DNAM', 'show_all_text'),
    )

#------------------------------------------------------------------------------
class MreDual(MelRecord):
    """Dual Cast Data."""
    rec_sig = b'DUAL'

    class _inherit_scale_flags(Flags):
        hit_effect_art_scale: bool
        projectile_scale: bool
        explosion_scale: bool

    melSet = MelSet(
        MelEdid(),
        MelBounds(),
        MelStruct(b'DATA', ['6I'], (FID, 'dual_projectile'),
            (FID, 'dual_explosion'), (FID, 'effect_shader'),
            (FID, 'dual_hit_effect_art'), (FID, 'dual_impact_dataset'),
            (_inherit_scale_flags, 'inherit_scale_flags')),
    )

#------------------------------------------------------------------------------
class MreFstp(MelRecord):
    """Footstep."""
    rec_sig = b'FSTP'

    melSet = MelSet(
        MelEdid(),
        MelImpactDataset(b'DATA'),
        MelString(b'ANAM', 'fstp_tag'),
    )

#------------------------------------------------------------------------------
class MreFsts(MelRecord):
    """Footstep Set."""
    rec_sig = b'FSTS'

    melSet = MelSet(
        MelEdid(),
        MelStruct(b'XCNT', ['5I'], 'count_walking', 'count_running',
            'count_sprinting', 'count_sneaking', 'count_swimming'),
        MelSimpleArray('footstep_sets', MelFid(b'DATA')),
    )

#------------------------------------------------------------------------------
class MreGmst(MelRecord):
    """Game Setting.."""
    rec_sig = b'GMST'
    isKeyedByEid = True # NULL fids are acceptable.

    melSet = MelSet(
        MelEdid(),
        MelUnion({
            'b': MelUInt32Bool(b'DATA', 'value'),
            'f': MelFloat(b'DATA', 'value'),
            's': MelLString(b'DATA', 'value'),
        }, decider=AttrValDecider(
            'eid', transformer=lambda e: str(e)[0] if e else 'i'),
            fallback=MelSInt32(b'DATA', 'value')
        ),
    )

#------------------------------------------------------------------------------
class MreOtft(MelRecord):
    """Outfit."""
    rec_sig = b'OTFT'

    melSet = MelSet(
        MelEdid(),
        MelSorted(MelSimpleArray('items', MelFid(b'INAM'))),
    )

    def keep_fids(self, keep_plugins):
        super().keep_fids(keep_plugins)
        self.items = [i for i in self.items if i.mod_fn in keep_plugins]

#------------------------------------------------------------------------------
class MreRfct(MelRecord):
    """Visual Effect."""
    rec_sig = b'RFCT'

    class _RfctFlags(Flags):
        rotate_to_face_target: bool
        attach_to_camera: bool
        inherit_rotation: bool

    melSet = MelSet(
        MelEdid(),
        MelStruct(b'DATA', ['3I'], (FID, 'rfct_effect_art'),
            (FID, 'rfct_shader'), (_RfctFlags, 'rfct_flags')),
    )

#------------------------------------------------------------------------------
class MelModelCompare(MelGroup):
    """A model that compares by what it shows - so not by the case of its path,
    the order of its alternate textures (we sort them on saving a plugin, see
    MelMODS), the bound radius (MODB) and the texture hashes (MODT). Those may
    differ though nobody changed the model."""

    class _CompareModels(AttrsCompare):
        compare_actions = {'modPath': lambda x: x and x.lower(),
            'alternateTextures': lambda x: sorted(x or (), key=itemgetter(
                0, 2))} # 3D name and index
        ignored_attrs = {'modb', 'modb_p', 'modt_p'}

    _mel_object_base_type = _CompareModels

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
"""This module houses mergers. A merger is an import patcher that targets a
list of entries, adding, removing (and, for more complex entries, changing)
entries from multiple tagged plugins to create a final merged list. The goal is
to eventually absorb all of them under the _AMerger base class."""

import copy
from collections import Counter, defaultdict
from itertools import chain

from ..base import ImportPatcher, ListPatcher
from ... import bush, load_order
from ...exception import ModSigMismatchError, BPConfigError
from ...parsers import ActorFactions, FactionRelations
from ...paths import FName

#------------------------------------------------------------------------------
##: additions are appended - ordered subrecords need them inserted in place
##: add ForceAdd support
##: once the two tasks above are done, absorb all other mergers
##: a lot of code still shared with APreserver - move to ImportPatcher
class _AMerger(ImportPatcher):
    """Still very WIP base class for mergers."""
    # Bash tags for each function of the merger. None means that it does not
    # support that function. E.g. the change tag is only applicable if the
    # entries in question are more complex than mere FormIDs.
    _add_tag = None
    _change_tag = None
    _remove_tag = None
    # Dict mapping each record type to the subrecord we want to merge for it
    _wanted_subrecord = {}
    # We want inactives since we process our sources in scanModFiles
    _scan_inactive = True
    _filter_in_patch = True

    def __init__(self, p_name, p_file, p_sources):
        # Set of record signatures that are actually provided by sources
        self._present_sigs = set()
        self.touched = set()
        # Maps record sigs to fids to the entries read from our csv sources -
        # _parse_csv_sources fills it, so it must exist before super().__init__
        self._csv_ids = {}
        super(_AMerger, self).__init__(p_name, p_file, p_sources)
        self._id_deltas = defaultdict(list)
        self.mod_id_entries = {}
        self.inventOnlyMods = {x for x in self.srcs if
                               x in p_file.ii_mode} if self.iiMode else set()

    ##: post-tweak pooling, see if we can use RecPath for this
    def _entry_key(self, subrecord_entry):
        """Returns a key to sort and compare by for the specified subrecord
        entry. Default implementation returns the entry itself (useful if the
        subrecord is e.g. just a list of FormIDs)."""
        return subrecord_entry

    @property
    def _read_sigs(self):
        # isActive and no _present_sigs means we are in initData
        return (self._present_sigs if self._present_sigs
                else self._wanted_subrecord) if self.isActive else set()

    def _process_sources(self, p_sources, p_file):
        """We need to scan the masters recursively - add to p_file read
        factories."""
        sup = super()._process_sources(p_sources, p_file)
        self._masters_and_srcs = {*chain.from_iterable(
            p_file.p_file_minfos[srcMod].recurse_masters() for srcMod in
            self.srcs), *self.srcs}
        return sup

    def initData(self,progress):
        if not self.isActive: return
        if self.srcs:
            progress.setFull(len(self.srcs))
        present_sigs = set()
        for srcMod in self.srcs:
            srcFile = self.patchFile.get_loaded_mod(srcMod)
            for s, block in srcFile.iter_tops(self._wanted_subrecord):
                present_sigs.add(s)
                for rid, record in block.iter_present_records():
                    if (not record.isKeyedByEid and rid.mod_fn not in
                            self.patchFile.all_plugins):
                        continue  # or break filter mods
                    self.touched.add(rid)
            progress.plus()
        self._present_sigs.update(present_sigs)
        self.isActive = bool(self._present_sigs)

    def scanModFile(self, modFile, progress, scan_sigs=None):
        touched = self.touched
        id_deltas = self._id_deltas
        mod_id_entries = self.mod_id_entries
        modName = modFile.fileInfo.fn_key
        #--Master or source?
        if modName in self._masters_and_srcs:
            id_entries = mod_id_entries[modName] = {}
            for curr_sig, block in modFile.iter_tops(self._read_sigs):
                sr_attr = self._wanted_subrecord[curr_sig] # ex. 'relations'
                for rid, record in block.iter_present_records():
                    if rid in touched:
                        try:
                            id_entries[rid] = getattr(record, sr_attr)[:]
                        except AttributeError:
                            raise ModSigMismatchError(modName, record)
        #--Source mod?
        if modName in self.srcs:
            # The applied tags limit what data we're going to collect
            applied_tags = self.patchFile.all_tags[modName]
            can_add = self._add_tag in applied_tags
            can_change = self._change_tag in applied_tags
            can_remove = self._remove_tag in applied_tags
            master_id_entries = {}
            # Determine the effective master entries. First, find the winning
            # master entries (as determined by rule of one)
            for master in modFile.tes4.masters_paths:
                ##: we may have missing masters - due to 'Filter'?
                if master in mod_id_entries:
                    master_id_entries.update(mod_id_entries[master])
            # Then, apply all deltas that originate from masters of this source
            src_masters_set = set(modFile.tes4.masters_paths)
            for m_fid, curr_entries in list(master_id_entries.items()):
                # Check here since this is a defaultdict and we don't want to
                # fill it with a ton of empty lists, that just wastes memory
                if m_fid in id_deltas:
                    new_entries = curr_entries
                    for delta in id_deltas[m_fid]:
                        # Only apply deltas that actually belong to masters of
                        # this source
                        if delta[0] in src_masters_set:
                            new_entries = self._merge_delta(
                                delta, new_entries)
                    if new_entries != curr_entries:
                        master_id_entries[m_fid] = new_entries
            for rid, entries in mod_id_entries[modName].items():
                if (masterEntries := master_id_entries.get(rid)) is None:
                    continue # new record defined in modName - no deltas
                removed, added, changed = self._entries_diff(masterEntries,
                                                             entries)
                delta = (modName, removed if can_remove else [],
                         added if can_add else [],
                         changed if can_change else [])
                if any(delta[1:]):
                    id_deltas[rid].append(delta)
        # Copy the new records we want to keep, unless we're an IIM merger and
        # the mod is IIM-tagged
        if modFile.fileInfo.fn_key not in self.inventOnlyMods:
            super().scanModFile(modFile, progress, scan_sigs)

    @property
    def _keep_ids(self):
        # Copy the defining version of each record into the BP - updating it is
        # handled by mergeModFile/update_patch_records_from_mod
        return self.touched

    def _entries_diff(self, master_entries, mod_entries):
        """Return the master entries mod_entries remove, the entries they add -
        each with the number of entries of its key in mod_entries - and the
        (master entry, entry) pairs they change. Equal entries are matched
        first, then the rest pair up by key in order, so duplicates work."""
        en_key = self._entry_key
        removed, new_entries = master_entries[:], []
        for entry in mod_entries:
            try:
                removed.remove(entry)
            except ValueError:
                new_entries.append(entry)
        key_counts = Counter(map(en_key, mod_entries))
        added, changed = [], []
        for entry in new_entries:
            if same_key := [x for x in removed if en_key(x) == en_key(entry)]:
                removed.remove(same_key[0])
                changed.append((same_key[0], entry))
            else:
                added.append((entry, key_counts[en_key(entry)]))
        return removed, added, changed

    def _merge_delta(self, delta, record_entries):
        """Perform one set of removals, changes and additions on a copy of the
        specified record's entries and return it."""
        en_key = self._entry_key
        _modName, removed, added, changed = delta
        entries = record_entries[:]
        def _find(entry): # an equal entry, else the first one with its key -
            # another plugin may have changed it
            try:
                return entries.index(entry)
            except ValueError:
                return next((i for i, x in enumerate(entries) if
                             en_key(x) == en_key(entry)), None)
        # First execute removals, don't want to change something we're going
        # to remove
        for old in removed:
            if (i := _find(old)) is not None: del entries[i]
        # Then execute changes in place, don't want to modify our own additions
        for old, new in changed:
            if (i := _find(old)) is not None: entries[i] = new
        # Finally execute additions, up to the number of entries of their key
        # in the plugin - another plugin may have added them already
        key_counts = Counter(map(en_key, entries))
        for new, wanted in added:
            if key_counts[k := en_key(new)] < wanted:
                entries.append(new)
                key_counts[k] += 1
        return entries

    def _parse_csv_sources(self):
        filtered_dict = super()._parse_csv_sources()
        # _filter_csv_fids dropped the records of plugins not loading before
        # the BP - drop the rows keyed by the fids of such plugins too
        earlier_loading = self.patchFile.all_plugins
        self._csv_ids = {sig: fid_rows for sig, d in filtered_dict.items() if (
            fid_rows := {f: rows for f, r in d.items() if (rows := {
                k: v for k, v in r.items() if k.mod_fn in earlier_loading})})}
        # The csv records must reach the patch, and a csv-only configuration
        # must stay active in initData
        self.touched.update(*self._csv_ids.values()) # few entries
        self._present_sigs.update(self._csv_ids)

    def _csv_delta(self, record, csv_data):
        """Return the delta the csv rows for the specified record amount to:
        a row changes the entry with its key, else adds it. Only called if we
        read csv sources, see _parse_csv_sources."""
        csv_entries = [self._csv_entry(record, *row) for row in
                       csv_data.items()]
        return self._csv_key, [], [(e, 1) for e in csv_entries], [
            (e, e) for e in csv_entries]

    def _csv_entry(self, record, entry_key, csv_values):
        """Return the entry of the specified record a csv row amounts to."""
        raise NotImplementedError

    def buildPatch(self,log,progress):
        if not self.isActive: return
        keep = self.patchFile.getKeeper()
        id_deltas = self._id_deltas
        mod_count = Counter()
        for curr_sig, p_block in self.patchFile.iter_tops(self._read_sigs):
            sr_attr = self._wanted_subrecord[curr_sig]
            csv_ids = self._csv_ids.get(curr_sig, {})
            for rid, record in p_block.id_records.items():
                deltas = id_deltas.get(rid, ())
                if csv_data := csv_ids.get(rid):
                    # The csv rows come last, so they win over the plugins
                    deltas = [*deltas, self._csv_delta(record, csv_data)]
                if not deltas: continue
                wip_entries = old_entries = getattr(record, sr_attr)
                for delta in deltas:
                    wip_entries = self._merge_delta(delta, wip_entries)
                if wip_entries != old_entries:
                    setattr(record, sr_attr, wip_entries)
                    keep(rid, record)
                    mod_count[record.fid.mod_fn] += 1
        self._patchLog(log,mod_count)

#------------------------------------------------------------------------------
# Absorbed patchers -----------------------------------------------------------
#------------------------------------------------------------------------------
class ImportActorsPerksPatcher(_AMerger):
    logMsg = '\n=== ' + _('Perk Lists Changed')
    _add_tag = 'NPC.Perks.Add'
    _change_tag = 'NPC.Perks.Change'
    _remove_tag = 'NPC.Perks.Remove'
    _wanted_subrecord = {x: 'npc_perks' for x in bush.game.actor_types}
    patcher_tags = {'NPC.Perks.Add', 'NPC.Perks.Change', 'NPC.Perks.Remove'}

    def _entry_key(self, subrecord_entry):
        return subrecord_entry.npc_perk_fid

#------------------------------------------------------------------------------
class ImportInventoryPatcher(_AMerger):
    logMsg = '\n=== ' + _('Inventories Changed')
    _add_tag = 'Invent.Add'
    _change_tag = 'Invent.Change'
    _remove_tag = 'Invent.Remove'
    _wanted_subrecord = {x: 'items' for x in bush.game.inventory_types}
    iiMode = True
    patcher_tags = {'Invent.Add', 'Invent.Change', 'Invent.Remove'}

    def _entry_key(self, subrecord_entry):
        return subrecord_entry.item

#------------------------------------------------------------------------------
class ImportOutfitsPatcher(_AMerger):
    logMsg = '\n=== ' + _('Outfits Changed')
    _add_tag = 'Outfits.Add'
    _remove_tag = 'Outfits.Remove'
    _wanted_subrecord = {b'OTFT': 'items'}
    patcher_tags = {'Outfits.Add', 'Outfits.Remove'}

#------------------------------------------------------------------------------
class ImportRacesRelationsPatcher(_AMerger):
    logMsg = '\n=== ' + _('Race Relations Changed')
    _add_tag = 'R.Relations.Add'
    _change_tag = 'R.Relations.Change'
    _remove_tag = 'R.Relations.Remove'
    _wanted_subrecord = {b'RACE': 'relations'}
    patcher_tags = {'R.Relations.Add', 'R.Relations.Change',
                    'R.Relations.Remove'}

    def _entry_key(self, subrecord_entry):
        return subrecord_entry.faction

#------------------------------------------------------------------------------
class _ActorFactionsParser(ActorFactions):
    _fp_types = () # We don't need the first pass - only reads csvs

    def _read_record_sp(self, record):
        raise NotImplementedError # only used as a csv reader in patcher

class ImportActorsFactionsPatcher(_AMerger):
    logMsg = '\n=== ' + _('Refactioned Actors')
    srcsHeader = '=== ' + _('Source Mods/Files')
    _add_tag = 'Actors.Factions.Add'
    _change_tag = 'Actors.Factions.Change'
    _remove_tag = 'Actors.Factions.Remove'
    _wanted_subrecord = {x: 'factions' for x in bush.game.actor_types}
    patcher_tags = {'Actors.Factions.Add', 'Actors.Factions.Change',
                    'Actors.Factions.Remove'}
    _csv_key = 'Factions'
    _csv_parser = _ActorFactionsParser

    def _csv_entry(self, record, faction_fid, rank):
        fact_entry = self._csv_parser.get_empty_object(record, faction_fid)
        fact_entry.rank = rank
        return fact_entry

    def _entry_key(self, subrecord_entry):
        return subrecord_entry.faction

#------------------------------------------------------------------------------
class _FactionRelationsParser(FactionRelations):
    _fp_types = ()

class ImportRelationsPatcher(_AMerger):
    logMsg = '\n=== ' + _('Modified Factions')
    _add_tag = 'Relations.Add'
    _change_tag = 'Relations.Change'
    _remove_tag = 'Relations.Remove'
    _wanted_subrecord = {b'FACT': 'relations'}
    patcher_tags = {'Relations.Add', 'Relations.Change', 'Relations.Remove'}
    _csv_key = 'Relations'
    _csv_parser = _FactionRelationsParser

    def _csv_entry(self, record, other_fid, rel_vals):
        csv_parser = self._csv_parser
        rel_entry = csv_parser.get_empty_object(record, other_fid)
        for rel_attr, rel_val in zip(csv_parser.array_item_attrs, rel_vals):
            setattr(rel_entry, rel_attr, rel_val)
        return rel_entry

    def _entry_key(self, subrecord_entry):
        return subrecord_entry.faction

#------------------------------------------------------------------------------
# Patchers to absorb ----------------------------------------------------------
#------------------------------------------------------------------------------
class ImportActorsAIPackagesPatcher(ImportPatcher):
    logMsg = '\n=== ' + _('AI Package Lists Changed')
    _read_sigs = bush.game.actor_types
    patcher_tags = {'Actors.AIPackages', 'Actors.AIPackagesForceAdd'}

    def __init__(self, p_name, p_file, p_sources):
        super().__init__(p_name, p_file, p_sources)
        # long_fid -> {'merged':list[long_fid], 'deleted':list[long_fid]}
        self.id_merged_deleted = {}

    def _insertPackage(self, id_merged_deleted, fi, index, pkg, recordData):
        fi_merged = id_merged_deleted[fi][u'merged']
        if index == 0: fi_merged.insert(0, pkg)# insert as first item
        elif index == (len(recordData[u'merged']) - 1):
            fi_merged.append(pkg)  # insert as last item
        else:  # figure out a good spot to insert it based on next or last
            # recognized item (ugly ugly ugly)
            i = index - 1
            while i >= 0:
                if recordData[u'merged'][i] in fi_merged:
                    slot = fi_merged.index(
                        recordData[u'merged'][i]) + 1
                    fi_merged.insert(slot, pkg)
                    break
                i -= 1
            else:
                i = index + 1
                while i != len(recordData[u'merged']):
                    if recordData[u'merged'][i] in fi_merged:
                        slot = fi_merged.index(
                            recordData[u'merged'][i])
                        fi_merged.insert(slot, pkg)
                        break
                    i += 1

    def initData(self,progress):
        """Get data from source files."""
        if not self.isActive: return
        if self.srcs:
            progress.setFull(len(self.srcs))
        mer_del = self.id_merged_deleted
        for srcMod in self.srcs:
            tempData = {}
            srcFile = self.patchFile.get_loaded_mod(srcMod)
            force_add = 'Actors.AIPackagesForceAdd' in \
                        self.patchFile.all_tags[srcMod]
            mod_tops = set()
            for rsig, block in srcFile.iter_tops(self._read_sigs):
                mod_tops.add(rsig)
                for rid, record in block.iter_present_records():
                    # copy the list, we edit it below and srcFile is cached
                    tempData[rid] = record.ai_packages[:]
            for master in reversed(srcFile.fileInfo.masterNames):
                if not (masterFile := self.patchFile.get_loaded_mod(master)):
                    continue # or break filter mods
                for rsig, block in masterFile.iter_tops(mod_tops):
                    for rid, record in block.iter_present_records():
                        if rid not in tempData: continue
                        if record.ai_packages == tempData[rid] and not force_add:
                            # if subrecord is identical to the last master
                            # then we don't care about older masters.
                            del tempData[rid]
                            continue
                        if rid in mer_del:
                            if tempData[rid] == mer_del[rid][u'merged']:
                                continue
                        recordData = {'deleted': [], 'merged': tempData[rid]}
                        for pkg in record.ai_packages:
                            if pkg not in tempData[rid]:
                                recordData[u'deleted'].append(pkg)
                        if rid not in mer_del:
                            mer_del[rid] = recordData
                        else:
                            for pkg in recordData[u'deleted']:
                                if pkg in mer_del[rid][u'merged']:
                                    mer_del[rid][u'merged'].remove(pkg)
                                mer_del[rid][u'deleted'].append(pkg)
                            if mer_del[rid][u'merged'] == []:
                                for pkg in recordData[u'merged']:
                                    if pkg in mer_del[rid][u'deleted'] and not force_add:
                                        continue
                                    mer_del[rid][u'merged'].append(pkg)
                                continue
                            for index, pkg in enumerate(recordData[u'merged']):
                                fi_merged = mer_del[rid]['merged']
                                if pkg not in fi_merged: # so needs to be
                                    # added... (unless deleted that is)
                                    # find the correct position to add and add.
                                    if force_add or pkg not in mer_del[rid][
                                            'deleted']:
                                        self._insertPackage(mer_del, rid, index,
                                                            pkg, recordData)
                                    continue # Done with this package
                                if index == (dex := fi_merged.index(pkg)) or (
                                        len(recordData['merged']) - index) == (
                                        len(fi_merged) - dex):
                                    continue  # pkg same in both lists.
                                # this import is later loading so we'll assume
                                # it is better order
                                fi_merged.remove(pkg)
                                self._insertPackage(mer_del, rid, index,
                                                    pkg, recordData)
            progress.plus()

    @property
    def _keep_ids(self):
        return self.id_merged_deleted

    def _add_to_patch(self, rid, record, top_sig):
        return record.ai_packages != self.id_merged_deleted[rid]['merged']

    def buildPatch(self,log,progress): # buildPatch1:no modFileTops, for type..
        """Applies delta to patchfile."""
        if not self.isActive: return
        keep = self.patchFile.getKeeper()
        merged_deleted = self.id_merged_deleted
        mod_count = Counter()
        for top_grup_sig, block in self.patchFile.iter_tops(self._read_sigs):
            for rid, record in block.id_records.items():
                if rid not in merged_deleted: continue
                if record.ai_packages != merged_deleted[rid][u'merged']:
                    record.ai_packages = merged_deleted[rid][u'merged']
                    mod_count[rid.mod_fn] += keep(rid, record)
        self.id_merged_deleted.clear()
        self._patchLog(log,mod_count)

#------------------------------------------------------------------------------
class ImportActorsSpellsPatcher(ImportPatcher):
    logMsg = '\n=== ' + _('Spell Lists Changed')
    _actor_sigs = bush.game.actor_types
    _spel_sigs = bush.game.spell_types
    if bush.game.Esp.sort_lvsp_after_spel:
        # We need to read LVSP & SPEL to properly sort spell lists in actors
        ##: This is a workaround, see MelSpellsTes4 for the proper solution
        _read_sigs = _actor_sigs | _spel_sigs
    else:
        _read_sigs = _actor_sigs
    patcher_tags = {'Actors.Spells', 'Actors.SpellsForceAdd'}

    def __init__(self, p_name, p_file, p_sources):
        super().__init__(p_name, p_file, p_sources)
        # long_fid -> {'merged':list[long_fid], 'deleted':list[long_fid]}
        self._id_merged_deleted = {}
        # long_fid -> rec_sig
        self._spel_type = {}
        self._indexed_mods = set()

    def _index_spells(self, modFile):
        """Helper method for indexing SPEL and LVSP types during initData."""
        if bush.game.Esp.sort_lvsp_after_spel and \
                modFile.fileInfo.fn_key not in self._indexed_mods:
            self._indexed_mods.add(modFile.fileInfo.fn_key)
            spel_type = self._spel_type
            for spel_top_sig, block in modFile.iter_tops(self._spel_sigs):
                for rid, record in block.iter_present_records():
                    # Don't worry about overwriting - record type collisions
                    # are going to cause far worse problems than some
                    # mis-sorted spells in the BP :)
                    spel_type[rid] = record._rec_sig

    def initData(self,progress):
        """Get data from source files."""
        if not self.isActive: return
        if self.srcs:
            progress.setFull(len(self.srcs))
        mer_del = self._id_merged_deleted
        for srcMod in self.srcs:
            tempData = {}
            srcFile = self.patchFile.get_loaded_mod(srcMod)
            self._index_spells(srcFile)
            force_add = 'Actors.SpellsForceAdd' in \
                        self.patchFile.all_tags[srcMod]
            mod_tops = set()
            for rsig, block in srcFile.iter_tops(self._actor_sigs):
                mod_tops.add(rsig)
                for rid, record in block.iter_present_records():
                    # copy the list, we edit it below and srcFile is cached
                    tempData[rid] = record.spells[:]
            for master in reversed(srcFile.fileInfo.masterNames):
                if not (masterFile := self.patchFile.get_loaded_mod(master)):
                    continue # or break filter mods
                self._index_spells(masterFile)
                for rsig, block in masterFile.iter_tops(mod_tops):
                    for rid, record in block.iter_present_records():
                        if rid not in tempData: continue
                        if record.spells == tempData[rid] and not force_add:
                            # if subrecord is identical to the last master then we don't care about older masters.
                            del tempData[rid]
                            continue
                        if rid in mer_del:
                            if tempData[rid] == mer_del[rid][u'merged']: continue
                        recordData = {u'deleted':[],u'merged':tempData[rid]}
                        for spell in record.spells:
                            if spell not in tempData[rid]:
                                recordData[u'deleted'].append(spell)
                        if rid not in mer_del:
                            mer_del[rid] = recordData
                        else:
                            for spell in recordData[u'deleted']:
                                if spell in mer_del[rid][u'merged']:
                                    mer_del[rid][u'merged'].remove(spell)
                                mer_del[rid][u'deleted'].append(spell)
                            if mer_del[rid][u'merged'] == []:
                                for spell in recordData[u'merged']:
                                    if spell in mer_del[rid][u'deleted'] and not force_add: continue
                                    mer_del[rid][u'merged'].append(spell)
                                continue
                            len_mer = len(rec_merged := recordData['merged'])
                            fi_merged = mer_del[rid]['merged']
                            for index, spell in enumerate(rec_merged):
                                if spell not in fi_merged: # so needs to be added... (unless deleted that is)
                                    # find the correct position to add and add.
                                    if spell in mer_del[rid][u'deleted'] and not force_add: continue #previously deleted
                                    if index == 0: #insert as first item
                                        fi_merged.insert(0, spell)
                                    elif index == (len_mer - 1):
                                        fi_merged.append(spell) #insert as last item
                                    else: #figure out a good spot to insert it based on next or last recognized item (ugly ugly ugly)
                                        for i in range(index - 1, -1, -1):
                                            try:
                                                slot = fi_merged.index(rec_merged[i]) + 1
                                                fi_merged.insert(slot, spell)
                                                break
                                            except ValueError: continue
                                        else:
                                            for i in range(index + 1, len_mer):
                                                try:
                                                    slot = fi_merged.index(rec_merged[i])
                                                    fi_merged.insert(slot, spell)
                                                    break
                                                except ValueError: continue
                                    continue # Done with this package
                                elif index == (dex := fi_merged.index(spell)) or (len_mer - index) == (len(fi_merged) - dex): continue #spell same in both lists.
                                else: #this import is later loading so we'll assume it is better order
                                    fi_merged.remove(spell)
                                    if index == 0: # insert as first item
                                        fi_merged.insert(0, spell)
                                    elif index == (len_mer - 1):
                                        fi_merged.append(spell) # insert as last item
                                    else:
                                        for i in range(index - 1, -1, -1):
                                            try:
                                                slot = fi_merged.index(rec_merged[i]) + 1
                                                fi_merged.insert(slot, spell)
                                                break
                                            except ValueError: continue
                                        else:
                                            for i in range(index + 1, len_mer):
                                                try:
                                                    slot = fi_merged.index(rec_merged[i])
                                                    fi_merged.insert(slot, spell)
                                                    break
                                                except ValueError: continue
            progress.plus()

    def scanModFile(self, modFile, progress, scan_sigs=None):
        super().scanModFile(modFile, progress, self._actor_sigs) ##: todo corect?
        # This plugin may override a record we're interested in and add spells
        # we then need to sort, so we have to index them here
        self._index_spells(modFile)

    @property
    def _keep_ids(self):
        return self._id_merged_deleted

    def _add_to_patch(self, rid, record, top_sig):
        return record.spells != self._id_merged_deleted[rid]['merged']

    def buildPatch(self,log,progress): # buildPatch1:no modFileTops, for type..
        """Applies delta to patchfile."""
        if not self.isActive: return
        keep = self.patchFile.getKeeper()
        merged_deleted = self._id_merged_deleted
        spel_type = self._spel_type
        mod_count = Counter()
        def sorted_spells(spell_list):
            # First pass: sort by the final load order (and ObjectID)
            spells_ret = sorted(spell_list,
                key=lambda s: (load_order.cached_lo_index(s.mod_fn), s.object_dex))
            if spel_type:
                # Second pass: sort LVSP after SPEL
                spells_ret.sort(key=lambda s: spel_type.get(s) == b'LVSP')
            return spells_ret
        for top_grup_sig, block in self.patchFile.iter_tops(self._actor_sigs):
            for rid, record in block.id_records.items():
                if rid not in merged_deleted:
                    continue
                merged_spells = sorted_spells(merged_deleted[rid]['merged'])
                if sorted_spells(record.spells) != merged_spells:
                    record.spells = merged_spells
                    mod_count[rid.mod_fn] += keep(rid, record)
        self._id_merged_deleted.clear()
        self._patchLog(log,mod_count)

#------------------------------------------------------------------------------
class AListsMerger(ListPatcher):
    """Merges lists of objects, e.g. leveled lists or FormID lists."""
    patcher_group = u'Special'
    patcher_order = 45
    iiMode = True
    # De/Re Tags - None means the patcher does not have such a tag
    _de_tag: str | None = None
    _re_tag: str | None = None
    _sig_to_label: dict[bytes, str]
    _de_re_header: str
    OverhaulUOPSkips = ()

    def __init__(self, p_name, p_file, p_sources, remove_empty: bool = False):
        """In addition to default parameters, accepts a boolean remove_empty,
        which determines whether or not the 'empty sublist removal' logic
        should run. p_sources maps each plugin in our list to the set of
        tags to apply to it (as unicode strings, e.g. 'Delev')."""
        super().__init__(p_name, p_file, p_sources)
        self.isActive |= bool(p_file.load_dict) # Can do meaningful work even without sources
        self.type_list = {rsig: {} for rsig in self._read_sigs}
        self.masterItems = defaultdict(dict)
        # Calculate levelers/de_masters first, using unmodified self.srcs
        self.levelers = [leveler for leveler in self.srcs if
                         leveler in self.patchFile.merged_or_loaded]
        # de_masters is a set of all the masters of each leveler, i.e. each
        # tagged plugin. These are the masters we have to consider records from
        # when determining whether or not to carry forward removals done by a
        # 'De'-tagged plugin
        self.de_masters = set()
        for leveler in self.levelers:
            self.de_masters.update(p_file.all_plugins[leveler].masterNames)
        self.srcs = {s for s in self.srcs if s in p_file.load_dict}
        self.remove_empty_sublists = remove_empty
        self._tag_choices = defaultdict(set, p_sources)

    @classmethod
    def valid_srcs(cls, p_file, src_fns=None, raise_on_errors=False):
        """Automatic lists the plugins that carry our tags, but the user may
        add any other one - the tags picked in our list override the
        plugin's own, that's what the list is for."""
        if src_fns is None:
            src_fns = [src_fn for src_fn, src_tags in p_file.all_tags.items()
                       if cls.patcher_tags & src_tags]
        return super().valid_srcs(p_file, src_fns, raise_on_errors)

    def scanModFile(self, modFile, progress):
        #--Begin regular scan
        sc_name = modFile.fileInfo.fn_key
        #--PreScan for later Relevs/Delevs?
        if sc_name in self.de_masters:
            for _sig, block in modFile.iter_tops(self._read_sigs):
                for rid, de_list in block.iter_present_records():
                    self.masterItems[rid][sc_name] = de_list.get_entries()
        skips = self.OverhaulUOPSkips if sc_name == ('Unofficial Oblivion '
                                                     'Patch.esp') else ()
        #--Relev/Delev setup
        applied_tags = self._tag_choices[sc_name]
        is_relev = self._re_tag in applied_tags
        is_delev = self._de_tag in applied_tags
        #--Scan
        mod_masts = {*modFile.tes4.masters_paths}
        for list_type_sig, new_lists in modFile.iter_tops(self._read_sigs):
            # Ensure the block exists in the patch file - needed in buildPatch
            self.patchFile.tops[list_type_sig]
            stored_lists = self.type_list[list_type_sig]
            for rid, new_list in new_lists.iter_present_records():
                # skip the list from UOP - list owner is Oblivion.esm so if we
                # don't encounter the list again we mark last version to be
                # kept in buildPatch (else stored_lists[rid].merge_list will
                # be called to mark the new list as mergeOverLast True) ##: or so
                # it seems - we need better docs, including ecxpected load
                # order of overhauls/UOP (and maybe a better solution)
                if rid in skips:
                    stored_lists[rid].mergeOverLast = True
                    continue
                is_list_owner = (rid.mod_fn == sc_name)
                #--Items, delevs and relevs sets
                new_list.items = items = new_list.get_entries()
                if is_list_owner:
                    merge_srcs = []
                else:
                    #--Relevs
                    new_list.re_records = items.copy() if is_relev else set()
                    #--Delevs: all items in masters minus current items
                    new_list.de_records = delevs = set()
                    if is_delev:
                        if mast_items := self.masterItems.get(rid):
                            delevs.update(*(it for m, it in mast_items.items()
                                            if m in mod_masts))
                            delevs -= items # remove our items from de_records
                            new_list.items |= delevs
                    if stored_list := stored_lists.get(rid): # merge the lists
                        stored_list.merge_list(new_list, sc_name)
                        continue
                    merge_srcs = [sc_name]
                stored_lists[rid] = de_list = copy.deepcopy(new_list)
                de_list.mergeSources = merge_srcs

    def buildPatch(self, log, progress):
        keep = self.patchFile.getKeeper()
        tags = self._tag_choices
        # Relevs/Delevs List
        log.setHeader(f'= {self._patcher_name}', True)
        log.setHeader(f'=== {self._de_re_header}')
        for leveler in self.levelers:
            log(f'* {self.annotate_plugin(leveler, tags)}')
        # Save to patch file
        sig_label = {k: v for k, v in self._sig_to_label.items() if
                     k in self._read_sigs}
        for list_type_sig, list_label in sig_label.items():
            log.setHeader('=== ' + _('Merged %(ll_label)s Lists') % {
                'll_label': list_label})
            stored_lists = self.type_list[list_type_sig]
            for stored_list in sorted(stored_lists.values(),
                                      key=lambda l: l.eid or ''):
                if not stored_list.mergeOverLast: continue
                list_fid = stored_list.fid
                if keep(list_fid, stored_list):
                    self.patchFile.tops[list_type_sig].setRecord(
                        stored_lists[list_fid], do_copy=False)
                    log(f'* {stored_list.eid or list_fid}')
                    for merge_source in stored_list.mergeSources:
                        log(f'  * {self.annotate_plugin(merge_source, tags)}')
                self._check_list(stored_list, log)
        #--Discard empty sublists
        if not self.remove_empty_sublists: return
        for list_type_sig, patch_block in self.patchFile.iter_tops(sig_label):
            stored_lists = self.type_list[list_type_sig]
            empty_lists = []
            # Build a dict mapping leveled lists to other leveled lists that
            # they are sublists in
            sub_supers = defaultdict(list)
            for list_fid, stored_list in stored_lists.items():
                if not stored_list.items:
                    empty_lists.append(list_fid)
                else:
                    sub_lists = [x for x in stored_list.items if
                                 x in stored_lists]
                    for sub_list in sub_lists:
                        sub_supers[sub_list].append(list_fid)
            #--Clear empties
            removed_empty_sublists = set()
            cleaned_lists = set()
            while empty_lists:
                empty_list = empty_lists.pop()
                # look if the empty list is a sublist of any other list
                for sub_super in sub_supers[empty_list]:
                    stored_list = stored_lists[sub_super]
                    # Remove the emtpy list from this sublist
                    old_entries = stored_list.entries
                    stored_list.entries = [x for x in stored_list.entries
                                           if x.listId != empty_list]
                    stored_list.items.remove(empty_list)
                    patch_block.setRecord(stored_list, do_copy=False)
                    # If removing the empty list made this list empty too, then
                    # we should investigate it as well - could clean up even
                    # more lists
                    if not stored_list.items:
                        empty_lists.append(sub_super)
                    removed_empty_sublists.add(
                        str(stored_lists[empty_list].eid or empty_list))
                    # We don't need to write out records where another mod has
                    # already removed the empty sublist - that would just make
                    # an ITPO
                    if old_entries != stored_list.entries:
                        cleaned_lists.add(str(stored_list.eid or sub_super))
                        keep(sub_super, stored_list)
            log.setHeader('=== ' + _('Empty %(ll_label)s Sublists') % {
                'll_label': sig_label[list_type_sig]})
            for list_eid in sorted(removed_empty_sublists, key=str.lower):
                log('* ' + list_eid)
            log.setHeader('=== ' + _('Empty %(ll_label)s Sublists Removed') % {
                'll_label': sig_label[list_type_sig]})
            for list_eid in sorted(cleaned_lists, key=str.lower):
                log('* ' + list_eid)

    @staticmethod
    def annotate_plugin(item, conf_choices) -> str:
        """Returns the name of the specified plugin, with any Relev/Delev tags
        appended as [ADR], similar to how the patcher GUI displays it.
        :param item: The plugin to return the name for.
        :param conf_choices: dict mapping plugins to their tags or when used
            from the GUI patchers their configuration choices."""
        choice = ''.join(sorted(i[0] for i in conf_choices.get(item, ()) if i))
        return f'{item}{f" [{choice}]" if choice else ""}'

    # Methods for patchers to override
    def _check_list(self, record, log):
        """Checks if any warnings for the specified list have to be logged.
        Default implementation does nothing."""

class LeveledListsPatcher(AListsMerger):
    """Merges leveled lists."""
    _read_sigs = bush.game.leveled_list_types # bush.game must be set!
    _de_tag = 'Delev'
    _re_tag = 'Relev'
    _sig_to_label = {
        b'LVLC': _('Creature'),
        b'LVLN': _('Actor'),
        b'LVLI': _('Item'),
        b'LVSP': _('Spell'),
    }
    _de_re_header = _('Delevelers/Relevelers')
    patcher_tags = {_de_tag, _re_tag}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.__overhaul_compat(self.srcs)

    def __overhaul_compat(self, mods):
        if FName('Unofficial Oblivion Patch.esp') in mods:
            OOO_WC = {*map(FName, ("Oscuro's_Oblivion_Overhaul.esm",
                "Oscuro's_Oblivion_Overhaul.esp", 'Oblivion Warcry.esp',
                'Oblivion Warcry EV.esp'))}
            FransMods = {*map(FName, ('Francesco.esp',
                "Francesco's Leveled Creatures-Items Mod.esm"))}
            TIEMods = FName('TIE.esp')
            if (OOO_WC & mods) or (FransMods & mods and not (TIEMods in mods)):
                self.OverhaulUOPSkips = {*map(bush.game.master_fid, [
                        0x03AB5D,  # VendorWeaponBlunt
                        0x03C7F1,  # LL0LootWeapon0Magic4Dwarven100
                        0x03C7F2,  # LL0LootWeapon0Magic7Ebony100
                        0x03C7F3,  # LL0LootWeapon0Magic5Elven100
                        0x03C7F4,  # LL0LootWeapon0Magic6Glass100
                        0x03C7F5,  # LL0LootWeapon0Magic3Silver100
                        0x03C7F7,  # LL0LootWeapon0Magic2Steel100
                        0x03E4D2,  # LL0NPCWeapon0MagicClaymore100
                        0x03E4D3,  # LL0NPCWeapon0MagicClaymoreLvl100
                        0x03E4DA,  # LL0NPCWeapon0MagicWaraxe100
                        0x03E4DB,  # LL0NPCWeapon0MagicWaraxeLvl100
                        0x03E4DC,  # LL0NPCWeapon0MagicWarhammer100
                        0x03E4DD,  # LL0NPCWeapon0MagicWarhammerLvl100
                        0x0733EA,  # ArenaLeveledHeavyShield,
                        0x0C7615,  # FGNPCWeapon0MagicClaymoreLvl100
                        0x181C66,  # SQ02LL0NPCWeapon0MagicClaymoreLvl100
                        0x053877,  # LL0NPCArmor0MagicLightGauntlets100
                        0x053878,  # LL0NPCArmor0MagicLightBoots100
                        0x05387A,  # LL0NPCArmor0MagicLightCuirass100
                        0x053892,  # LL0NPCArmor0MagicLightBootsLvl100
                        0x053893,  # LL0NPCArmor0MagicLightCuirassLvl100
                        0x053894,  # LL0NPCArmor0MagicLightGauntletsLvl100
                        0x053D82,  # LL0LootArmor0MagicLight5Elven100
                        0x053D83,  # LL0LootArmor0MagicLight6Glass100
                        0x052D89,  # LL0LootArmor0MagicLight4Mithril100
                    ])}

    def _check_list(self, record, log):
        # Emit a warning for lists that may have exceeded 255 - note that
        # pre-Skyrim games have no size limit since they have no counter
        max_lvl_size = bush.game.Esp.max_lvl_list_size
        if max_lvl_size and len(record.entries) == max_lvl_size:
            trunc_warn_msg = _("Warning: Now has %(max_ll_size)d entries, may "
                               "have been truncated - check and fix manually!")
            log(f'  * __{trunc_warn_msg}__' % {'max_ll_size': max_lvl_size})

#------------------------------------------------------------------------------
class FormIDListsPatcher(AListsMerger):
    """Merges FormID lists."""
    patcher_order = 46
    _read_sigs = (b'FLST',)
    _de_tag = 'Deflst'
    _sig_to_label = {b'FLST': 'FormID'}
    _de_re_header = _('Deflsters')
    patcher_tags = {_de_tag}

#------------------------------------------------------------------------------
class ImportRacesSpellsPatcher(ImportPatcher):
    _read_sigs = (b'RACE',)
    _filter_in_patch = True
    patcher_tags = {'R.AddSpells', 'R.ChangeSpells'}

    def __init__(self, p_name, p_file, p_sources):
        super().__init__(p_name, p_file, p_sources)
        self.raceData = defaultdict(dict) #--Race eye meshes, hair, eyes

    @classmethod
    def _validate_mod(cls, p_file, src_fn, raise_on_errors):
        if sup := super()._validate_mod(p_file, src_fn, raise_on_errors):
            if 'R.ChangeSpells' in (src_tags := p_file.all_tags[src_fn]) and \
                    'R.AddSpells' in src_tags:
                if raise_on_errors:
                    raise BPConfigError(f'WARNING mod {src_fn} has both '
                        f'R.AddSpells and R.ChangeSpells tags - only one of '
                        f'those tags should be on a mod at one time')
                return False
        return sup

    def initData(self, progress):
        if not self.isActive: return
        if self.srcs:
            progress.setFull(len(self.srcs))
        for srcMod in self.srcs:
            srcFile = self.patchFile.get_loaded_mod(srcMod)
            if not (race_block := srcFile.tops.get(b'RACE')): continue
            src_tags = self.patchFile.all_tags[srcMod]
            tmp_race_data = defaultdict(dict) #so as not to carry anything over!
            change_spells = 'R.ChangeSpells' in src_tags
            add_spells = 'R.AddSpells' in src_tags
            for rid, race in race_block.iter_present_records():
                if add_spells:
                    tmp_race_data[rid]['AddSpells'] = race.spells
                if change_spells:
                    self.raceData[rid]['spellsOverride'] = race.spells
            for master in srcFile.fileInfo.masterNames:
                if not (masterFile := self.patchFile.get_loaded_mod(master)):
                    continue # or break filter mods
                if not (mast_race := masterFile.tops.get(b'RACE')): continue
                for rid, race in mast_race.iter_present_records():
                    if rid not in tmp_race_data: continue
                    tempRaceData = tmp_race_data[rid]
                    raceData = self.raceData[rid]
                    if u'AddSpells' in tempRaceData:
                        raceData.setdefault(u'AddSpells', []) ##: set?
                        for spell in tempRaceData[u'AddSpells']:
                            if spell not in race.spells:
                                if spell not in raceData[u'AddSpells']:
                                    raceData[u'AddSpells'].append(spell)
                        del tempRaceData[u'AddSpells']
                    for race_key in tempRaceData:
                        if tempRaceData[race_key] != getattr(race, race_key):
                            raceData[race_key] = tempRaceData[race_key]
            progress.plus()

    def buildPatch(self, log, progress):
        if not (race_block := self.patchFile.tops.get(b'RACE')): return
        keep = self.patchFile.getKeeper()
        racesPatched = []
        for rfid, race in race_block.id_records.items():
            raceData = self.raceData.get(rfid, None)
            if not raceData: continue
            orig_spells = race.spells
            race.spells = [*raceData.get('spellsOverride', orig_spells)]
            race.spells.extend(s for s in raceData.get('AddSpells', ()) if
                               s not in race.spells)
            #--Changed
            if race.spells != orig_spells:
                racesPatched.append(race.eid or f'{rfid}')
                keep(rfid, race)
        #--Done
        log.setHeader(u'= ' + self._patcher_name)
        self._log_srcs(log)
        log(u'\n=== ' + _(u'Merged'))
        if not racesPatched:
            log(f'. ~~{_("None")}~~')
        else:
            for eid in sorted(racesPatched):
                log(f'* {eid}')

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
from __future__ import annotations

import collections
import copy
import datetime
import io
import os
import pickle
import re
import struct
import sys
import textwrap
import traceback as _traceback
from collections.abc import Callable, Iterable
from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass, field
from enum import Enum
from functools import partial
from itertools import chain
from keyword import iskeyword
from operator import attrgetter
from typing import ClassVar, Self, TypeVar, get_type_hints
# only allowed internal imports - paths used to be part of bolt
from . import exception, paths
from .paths import decode_lines, decoder, encoder, _encode_complex_string, \
    FName, GPath, Path, truncate_encoded
from .paths import GPath_no_norm #734: unpickles old FNames

# structure aliases, mainly introduced to reduce uses of 'pack' and 'unpack'
struct_pack = struct.pack
struct_unpack = struct.unpack
struct_error = struct.error
struct_calcsize = struct.calcsize

# Typing ----------------------------------------------------------------------
K = TypeVar('K')
V = TypeVar('V')

class Tee:
    """Similar to the Unix utility tee, this class redirects writes etc. to two
    separate IO streams. The name comes from T-splitters (often called tees),
    which combine or divide streams of fluid.

    Note that it is currently pretty geared for its use case of handling the
    BashBugDump, e.g. it lacks methods for closing/reading/etc."""
    def __init__(self, stream_a, stream_b):
        self._stream_a = stream_a
        self._stream_b = stream_b

    def flush(self) -> None:
        self._stream_a.flush()
        self._stream_b.flush()

    def write(self, s: str) -> int:
        self._stream_a.write(s)
        return self._stream_b.write(s)

def to_unix_newlines(s: str) -> str:
    """Replaces non-Unix newlines in the specified string with Unix newlines.
    Handles both CR-LF (Windows) and pure CR (macOS)."""
    return s.replace('\r\n', '\n').replace('\r', '\n')

def remove_newlines(s: str) -> str:
    """Removes all newlines (whether they are in LF, CR-LF or CR form) from the
    specified string."""
    return to_unix_newlines(s).replace('\n', '')

# The current OS's path seperator, escaped for use in regexes
os_sep_re = re.escape(os.path.sep)

def _conv_obj(o, conv_enc='utf-8', *,
              __list_types=frozenset((list, set, tuple))):
    """Converts an object containing bytestrings to an equivalent object that
    contains decoded versions of those bytestrings instead. Decoding is done
    by trying the specified encoding first, then falling back on the regular
    'guess and try' logic."""
    if isinstance(o, dict):
        new_dict = o.copy()
        new_dict.clear()
        new_dict.update(((_conv_obj(k, conv_enc), _conv_obj(v, conv_enc)) for
                         k, v in o.items()))
        return new_dict
    elif type(o) in __list_types:
        return type(o)(_conv_obj(e, conv_enc) for e in o)
    elif isinstance(o, bytes):
        return decoder(o, encoding=conv_enc)
    else:
        return o

def timestamp(): return datetime.datetime.now().strftime(u'%Y-%m-%d %H.%M.%S')

##: Keep an eye on https://github.com/python/cpython/issues/75930
def round_size(size_bytes):
    """Returns the specified size in bytes as a human-readable size string."""
    ##: Maybe offer an option to switch between KiB and KB?
    prefix_pt2 = u'B' # if bass.settings[...] else u'iB'
    size_bytes /= 1024 # Don't show bytes
    for prefix_pt1 in (u'K', u'M', u'G', u'T', u'P', u'E', u'Z', u'Y'):
        if size_bytes < 1024:
            # Show a single decimal digit, but never show trailing zeroes
            return f'{f"{size_bytes:.1f}".rstrip("0").rstrip(".")} ' \
                   f'{prefix_pt1 + prefix_pt2}'
        size_bytes /= 1024
    return _(u'<very large>') # ;)

# Decode/encode dicts
class SigToStr(dict):
    """Dict of decoded record signatures - will decode unknown keys."""
    __slots__ = ()

    def __missing__(self, key):
        try:
            return self.setdefault(key, key.decode('iso-8859-1'))
        except AttributeError:
            return key

_sig_to_str = SigToStr()
sig_to_str = _sig_to_str.__getitem__

class StrToSig(dict):
    """Dict of encoded record strings - will encode unknown keys in *ascii*."""
    __slots__ = ()

    def __missing__(self, key):
        return self.setdefault(key, key.encode('ascii'))

_str_to_sig = StrToSig()
str_to_sig = _str_to_sig.__getitem__

# Helpers ---------------------------------------------------------------------
def sortFiles(files, *, __split=os.path.split):
    """Utility function. Sorts files by directory, then file name."""
    return sorted(files, key=lambda x: __split(x.lower()))

def str_or_none(uni_str):
    return None if uni_str.lower() == u'none' else uni_str

def int_or_none(uni_str):
    try:
        return int(uni_str)
    except ValueError:
        return None

def int_or_zero(uni_str):
    try:
        return int(uni_str)
    except ValueError:
        return 0

def float_or_none(uni_str):
    """None only for the None we write - else raise, None drops subrecords."""
    if uni_str.lower() == 'none': return None
    # spreadsheets write a decimal comma in many locales
    return Rounder(float(uni_str.replace(',', '.')))

def combine_dicts(dict_a: dict[K, V], dict_b: dict[K, V],
        f: Callable[[V, V], V]) -> dict[K, V]:
    """Merge two dictionaries, but combine their values (as opposed to the
    last-added value overwriting all earlier values with the same key).

    :param dict_a: The first dict to merge.
    :param dict_b: The second dict to merge.
    :param f: A function taking one value from dict_a and one from dict_b and
        returning the combined result."""
    return {**dict_a, **dict_b,
            **{k: f(dict_a[k], dict_b[k]) for k in dict_a.keys() & dict_b}}

def reverse_dict(source_dict: dict[K, V]) -> dict[V, K]:
    """Create a dict that represents the reverse/inverse mapping of the
    specified dict. If a -> b in target_dict, then b -> a in the returned
    dict.

    Note that this is meant for 1-to-1 mappings - if you have two keys with the
    same value, you'll lose the first key! See reverse_dict_multi for a method
    that avoids this problem."""
    return {v: k for k, v in source_dict.items()}

def reverse_dict_multi(source_dict: dict[K, V]) -> dict[V, set[K]]:
    """Create a dict that represents the reverse/inverse mapping of the
    specified dict, with support for duplicate values in the source dict. See
    also reverse_dict for simple 1-to-1 mappings."""
    di = {}
    for k, v in source_dict.items():
        di.setdefault(v, set()).add(k)
    return di

def flatten_multikey_dict(multikey_dict: dict[K | tuple[K, ...], V]) \
        -> dict[K, V]:
    """Create a flattened version of the specified multikey dict. A multikey
    dict is one where keys may be of type K or of type tuple[K, ...], where
    each tuple key is called a multikey - any key in this tuple can be used for
    accessing the associated value. Before such a dict can be used for regular
    lookups, however, it first needs to be fed into this method."""
    flattened_dict = {}
    for mk_index, mk_values in multikey_dict.items():
        if not isinstance(mk_index, tuple):
            mk_index = (mk_index,)
        for split_index in mk_index:
            if split_index in flattened_dict:
                raise SyntaxError(f"Invalid multikey dict: Duplicate key "
                                  f"'{split_index!r}'")
            flattened_dict[split_index] = mk_values
    return flattened_dict

def gen_enum_parser(enum_type: type[Enum]):
    """Create a dict that maps the values of the specified enum to the matching
    enum entries. Useful e.g. for when the enum's values represent information
    inside a file and you want to parse that information into enum entries."""
    return {e.value: e for e in enum_type.__members__.values()}

_not_cached = object()

class classproperty:
    """Defines a property on the class rather than an instance. Does not
    support writing to the property though."""
    def __init__(self, fget):
        self.fget = fget

    def __get__(self, obj, owner_):
        return self.fget(owner_)

# JSON parsing ----------------------------------------------------------------
class JsonParsable:
    """Base class for classes that will be parsed from JSON based on their type
    annotations and a special '_parsers' class var (see below). Call
    parse_single or parse_many to create instances.

    Note: this *MUST* be used together with @dataclass!"""
    # Specifies special handling for any number of attributes in the parsed
    # JSON dict. Each 'parser' is a function taking the JSON dict and the
    # attribute being parsed and returning the parsed object
    _parsers: dict[str, Callable] = {}
    __slots__ = ()

    def __init__(self, **_kwargs): # To make PyCharm shut up
        super().__init__()

    @classmethod
    def parse_single(cls, json_dict: dict) -> Self:
        """Parses an instance of this JSON parsable from the specified
        JSON-sourced dict."""
        if json_dict is None:
            return None # Handle optional parsables
        inst_args = {}
        for cls_attr, cls_type_str in cls.__annotations__.items():
            attr_parser = cls._parsers.get(cls_attr)
            if attr_parser is None:
                # No special parser, access JSON dict directly
                parsed_obj = json_dict[cls_attr]
            else:
                parsed_obj = attr_parser(json_dict, cls_attr)
            inst_args[cls_attr] = parsed_obj
        return cls(**inst_args)

    @classmethod
    def parse_many(cls, json_list: list[dict]) -> list[Self]:
        """Parses multiple instances of this JSON parsable from the specified
        JSON-sourced list of dicts."""
        return [cls.parse_single(d) for d in json_list]

def json_remap(remap_attr: str):
    """Simple JSON parser that uses a different attribute for accessing the
    JSON dict. Used to avoid bad names (e.g. name) and builtins (e.g. id)."""
    def _remap_func(json_dict, _cls_attr):
        return json_dict[remap_attr]
    return _remap_func

# LowStrings ------------------------------------------------------------------
class CIstr(str):
    """See: http://stackoverflow.com/q/43122096/281545"""
    __slots__ = ()

    #--Hash/Compare
    def __hash__(self):
        return hash(self.lower())
    def __eq__(self, other):
        if isinstance(other, CIstr):
            return self.lower() == other.lower()
        return NotImplemented
    def __ne__(self, other):
        if isinstance(other, CIstr):
            return self.lower() != other.lower()
        return NotImplemented
    def __lt__(self, other):
        if isinstance(other, CIstr):
            return self.lower() < other.lower()
        return NotImplemented
    def __ge__(self, other):
        if isinstance(other, CIstr):
            return self.lower() >= other.lower()
        return NotImplemented
    def __gt__(self, other):
        if isinstance(other, CIstr):
            return self.lower() > other.lower()
        return NotImplemented
    def __le__(self, other):
        if isinstance(other, CIstr):
            return self.lower() <= other.lower()
        return NotImplemented
    #--repr
    def __repr__(self):
        return f'{type(self).__name__}({super(CIstr, self).__repr__()})'

class DecodedStr(str):
    """A str that remembers the bytes it was decoded from. Write those back if
    it was not edited - encoding it may give others, we guess the encoding."""
    __slots__ = ('raw',)

    def __new__(cls, uni_str: str, raw: bytes):
        new_str = super().__new__(cls, uni_str)
        new_str.raw = raw
        return new_str

    @classmethod
    def from_unicode(cls, uni_str: str):
        """Encode uni_str, unless it has its bytes already."""
        if isinstance(uni_str, cls): return uni_str
        return cls(uni_str, encoder(uni_str, # cp1252 as in plugins.txt
            firstEncoding=paths.pluginEncoding or 'cp1252'))

class PluginStr(bytes):
    """Plugin string - decode/rstrip when needed in comparisons. Base class
    will use paths.pluginEncoding for decoding. The case matters, but for the
    paths - see PathStr."""
    _preferred_encoding = None
    # Nonempty __slots__ does not work for classes derived from
    # "variable-length" built-in types such as long, str and tuple.
    _avoid_encodings = {'utf8', 'utf-8'}
    _ci_comparison = False
    _compare_bytes = True # False if our text is not just the decoded bytes
    _min_size = 0 # FIXME rename

    def __new__(cls, byte_str=b''):
        # c-strings - drop the null terminator(s) and what follows, dumping
        # adds one back. This way empty strings are falsy and len works
        new_str = super().__new__(cls, byte_str.partition(b'\x00')[0])
        if isinstance(byte_str, PluginStr): # don't guess its encoding again
            new_str._preferred_encoding = byte_str._preferred_encoding
        return new_str

    def __copy__(self): return self # immutable
    def __deepcopy__(self, memodict={}): return self

    @property
    def preferred_encoding(self):
        return self._preferred_encoding or paths.pluginEncoding

    @property
    def _decoded(self):
        """Keep the encoding used by the decoder - if self.preferred_encoding
        is None or decoder failed with it it will fallback to chardet."""
        try:
            return self._decoded_str
        except AttributeError:
            self._decode()
            return self._decoded_str

    def _decode(self):
        # it may happen to have more than one null terminator
        self._decoded_str, self._preferred_encoding = decode_lines(
            self.rstrip(b'\x00'), self.preferred_encoding,
            self._avoid_encodings)

    @property
    def encoding(self):
        """The encoding our bytes are in - we must decode them to find out."""
        if not hasattr(self, '_decoded_str'): self._decode() # sets it
        return self._preferred_encoding

    @property
    def _cmp_key(self):
        return self._decoded.lower() if self._ci_comparison else self._decoded

    @property
    def _lower(self): # FName uses this to compare with us
        return self._decoded.lower()

    def lower(self): # bytes.lower() is only about ascii
        return self._decoded.lower()

    def reencode(self, target_encoding, maxSize=None, minSize=0):
        """Decode then reencode the bytes if they are not in target_encoding -
        None means keep them as they are. Keep them also if target_encoding
        can't encode our text, any other encoding is garbage for the game."""
        if target_encoding and not self.isascii() and (
                self.encoding != target_encoding):
            try:
                self._decoded.encode(target_encoding)
                return _encode_complex_string(self._decoded, maxSize, minSize,
                                              target_encoding)
            except UnicodeEncodeError: pass
        byte_str = self
        if maxSize is not None and len(self) > maxSize:
            byte_str = truncate_encoded(self, maxSize, self.encoding)
        return byte_str.ljust(minSize or 0, b'\x00')

    @classmethod
    def from_unicode(cls, uni_str, force_encoding=None):
        return cls._encode_with(uni_str, force_encoding or
            cls._preferred_encoding or paths.pluginEncoding or
            'cp1252') # as in plugins.txt

    @classmethod
    def _encode_with(cls, uni_str, encoding):
        byte_str, encoding = encoder(uni_str, firstEncoding=encoding,
                                     returnEncoding=True)
        new_str = cls(byte_str)
        if encoding: # None if we were passed bytes
            new_str._preferred_encoding = encoding # don't guess it later
        return new_str

    #--Hash/Compare
    def __hash__(self):
        return hash(self._cmp_key)
    def _cmp_keys(self, other):
        """Return what to compare for self and other, None if we can't. Decode
        only if we must: ascii bytes compare as their text does, and the same
        bytes in the same encoding are the same text."""
        ignore_case = self._ci_comparison
        if isinstance(other, PluginStr):
            ignore_case = ignore_case or other._ci_comparison
            if self._compare_bytes and other._compare_bytes and (
                    (self.isascii() and other.isascii()) or
                    (bytes.__eq__(self, other) and
                     self.preferred_encoding == other.preferred_encoding)):
                key, other_key = self[:], other[:] # plain bytes
            else:
                key, other_key = self._decoded, other._decoded
        elif isinstance(other, str):
            key, other_key = self._decoded, other
        else: return None
        return (key.lower(), other_key.lower()) if ignore_case else (
            key, other_key)

    def __eq__(self, other):
        keys = self._cmp_keys(other)
        return NotImplemented if keys is None else keys[0] == keys[1]
    def __ne__(self, other):
        keys = self._cmp_keys(other)
        return NotImplemented if keys is None else keys[0] != keys[1]
    def __lt__(self, other):
        keys = self._cmp_keys(other)
        return NotImplemented if keys is None else keys[0] < keys[1]
    def __ge__(self, other):
        keys = self._cmp_keys(other)
        return NotImplemented if keys is None else keys[0] >= keys[1]
    def __gt__(self, other):
        keys = self._cmp_keys(other)
        return NotImplemented if keys is None else keys[0] > keys[1]
    def __le__(self, other):
        keys = self._cmp_keys(other)
        return NotImplemented if keys is None else keys[0] <= keys[1]
    #--repr
    def __repr__(self):
        return u'%s(%s)' % (type(self).__name__, super(PluginStr, self).__repr__())
    def __str__(self):
        return self._decoded
    def __format__(self, format_spec):
        return format(self._decoded, format_spec)

class ChardetStr(PluginStr):
    """Use if you want automatic encoding detection - slow!"""

    @property
    def preferred_encoding(self):
        return self._preferred_encoding # None == automatic detection

    @classmethod
    def from_unicode(cls, uni_str, force_encoding=None):  # automatic detection
        return cls._encode_with(uni_str, force_encoding)

class PathStr(PluginStr):
    """The path or the name of a file - ignore its case, as FName does."""
    _ci_comparison = True

class StripNewlines(PluginStr):
    """Removes all newlines (whether they are in LF, CR-LF or CR form) from
    the decoded string."""
    _compare_bytes = False

    def _decode(self):
        # in addition to super remove all newlines
        super(StripNewlines, self)._decode()
        # todo would (r)strip suffice??
        self._decoded_str = remove_newlines(self._decoded_str)

class LowerDict(dict):
    """Dictionary that transforms its keys to CIstr instances.
    See: https://stackoverflow.com/a/43457369/281545
    """
    __slots__ = () # no __dict__ - that would be redundant

    @staticmethod # because this doesn't make sense as a global function.
    def _process_args(mapping=(), **kwargs):
        if hasattr(mapping, u'items'):
            mapping = mapping.items()
        return ((CIstr(k), v) for k, v in chain(mapping, kwargs.items()))

    def __init__(self, mapping=(), **kwargs):
        # dicts take a mapping or iterable as their optional first argument
        super().__init__(self._process_args(mapping, **kwargs))

    def __getitem__(self, k):
        return super().__getitem__(CIstr(k) if type(k) is str else k)

    def __setitem__(self, k, v):
        return super().__setitem__(CIstr(k) if type(k) is str else k, v)

    def __delitem__(self, k):
        return super().__delitem__(CIstr(k) if type(k) is str else k)

    def copy(self): # don't delegate w/ super - dict.copy() -> dict :(
        return type(self)(self)

    def get(self, k, default=None):
        return super().get(CIstr(k) if type(k) is str else k, default)

    def setdefault(self, k, default=None):
        return super().setdefault(CIstr(k) if type(k) is str else k, default)

    __no_default = object()
    def pop(self, k, v=__no_default):
        if v is LowerDict.__no_default:
            # super will raise KeyError if no default and key does not exist
            return super().pop(CIstr(k) if type(k) is str else k)
        return super().pop(CIstr(k) if type(k) is str else k, v)

    def update(self, mapping=(), **kwargs):
        super().update(self._process_args(mapping, **kwargs))

    def __contains__(self, k):
        return super().__contains__(CIstr(k) if type(k) is str else k)

    @classmethod
    def fromkeys(cls, keys, v=None):
        return super().fromkeys(
            (CIstr(k) if type(k) is str else k for k in keys), v)

    def __repr__(self):
        return f'{type(self).__name__}({super().__repr__()})'

class FNDict(dict):
    """Dictionary that transforms its keys to FName instances. Only str keys
    are accepted - FName will do the type check."""
    __slots__ = () # no __dict__ - that would be redundant

    @staticmethod # because this doesn't make sense as a global function.
    def _process_args(mapping=(), **kwargs):
        if hasattr(mapping, u'items'):
            mapping = mapping.items()
        return ((FName(k), v) for k, v in chain(mapping, kwargs.items()))

    def __init__(self, mapping=(), **kwargs):
        # dicts take a mapping or iterable as their optional first argument
        super().__init__(self._process_args(mapping, **kwargs))

    def __getitem__(self, k):
        return super().__getitem__(FName(k))

    def __setitem__(self, k, v):
        return super().__setitem__(FName(k), v)

    def __delitem__(self, k):
        return super().__delitem__(FName(k))

    def copy(self): # don't delegate w/ super - dict.copy() -> dict :(
        return type(self)(self)
    def __copy__(self): # else copy.copy uses __reduce__, which returns a dict
        return self.copy() # not __copy__ = copy: DefaultFNDict overrides copy

    def get(self, k, default=None):
        return super().get(FName(k), default)

    def setdefault(self, k, default=None):
        return super().setdefault(FName(k), default)

    __no_default = object()
    def pop(self, k, v=__no_default):
        if v is FNDict.__no_default:
            # super will raise KeyError if no default and key does not exist
            return super().pop(FName(k))
        return super().pop(FName(k), v)

    def update(self, mapping=(), **kwargs):
        super().update(self._process_args(mapping, **kwargs))

    def __contains__(self, k):
        return super().__contains__(FName(k))

    @classmethod
    def fromkeys(cls, keys, v=None):
        return super(FNDict, cls).fromkeys((FName(k) for k in keys), v)

    def __repr__(self):
        return f'{type(self).__name__}({super().__repr__()})'

    def __reduce__(self): #734: we 'd rather not save custom types
        return dict, (dict(self),) # you need the dict here - recursion

# Forward compat functions - as we only want to pickle std types those stay
def forward_compat_path_to_fn(di, fn_value=False): ##:(734) drop f'{k} in try
    try: # str**2 in case of a Path that wraps a CIstr in its _s attribute
        return FNDict(((f'{k}', FName(str(f'{v}'))) for k, v in di.items())
            if fn_value else ((f'{k}', v) for k, v in di.items()))
    except ValueError:
        return FNDict(((str(f'{k}'), FName(str(f'{v}'))) for k, v in di.items()
            )  if fn_value else ((str(f'{k}'), v) for k, v in di.items()))

def forward_compat_path_to_fn_list(li, ret_type=list):
    try:
        return ret_type(map(FName, map(str, li)))
    except ValueError: # tried to FName(str(path)) where type(path.s) == CIstr
        return ret_type(map(FName, map(str, map(str, li))))

class DefaultLowerDict(LowerDict, collections.defaultdict):
    """LowerDict that inherits from defaultdict."""
    __slots__ = () # no __dict__ - that would be redundant

    def __init__(self, default_factory=None, mapping=(), **kwargs):
        # note we can't use LowerDict __init__ directly
        super(LowerDict, self).__init__(default_factory,
                                        self._process_args(mapping, **kwargs))

    def copy(self):
        return type(self)(self.default_factory, self)

    def __repr__(self):
        return f'{type(self).__name__}({self.default_factory}, ' \
               f'{super(collections.defaultdict, self).__repr__()})'

class DefaultFNDict(FNDict, collections.defaultdict):
    """FNDict that inherits from defaultdict."""
    __slots__ = () # no __dict__ - that would be redundant

    def __init__(self, default_factory=None, mapping=(), **kwargs):
        # note we can't use FNDict __init__ directly
        super(FNDict, self).__init__(default_factory,
                                     self._process_args(mapping, **kwargs))

    def copy(self):
        return type(self)(self.default_factory, self)

    def __repr__(self):
        return f'{type(self).__name__}({self.default_factory}, ' \
               f'{super(collections.defaultdict, self).__repr__()})'

class OrderedLowerDict(LowerDict, collections.OrderedDict):
    """LowerDict that inherits from OrderedDict."""
    __slots__ = () # no __dict__ - that would be redundant

#------------------------------------------------------------------------------
# cache attrgetter objects
class _AttrGettersCache(dict):
    __slots__ = ()
    def __missing__(self, ag_key):
        return self.setdefault(ag_key, attrgetter(ag_key) if isinstance(
            ag_key, str) else attrgetter(*ag_key))

attrgetter_cache = _AttrGettersCache()

# noinspection PyDefaultArgument
def setattr_deep(obj, attr, value, *, __attrgetters=attrgetter_cache,
        __split_cache={}):
    try:
        parent_attr, leaf_attr = __split_cache[attr]
    except KeyError:
        dot_dex = attr.rfind('.')
        if dot_dex > 0:
            parent_attr = attr[:dot_dex]
            leaf_attr = attr[dot_dex + 1:]
        else:
            parent_attr = ''
            leaf_attr = attr
        __split_cache[attr] = parent_attr, leaf_attr
    setattr(__attrgetters[parent_attr](obj) if parent_attr else obj,
        leaf_attr, value)

def top_level_files(directory): # faster than listdir then is_file
    return top_level_items(directory)[1]

def top_level_dirs(directory): # faster than listdir then isdir
    return top_level_items(directory)[0]

def top_level_items(directory):
    try:
        _directory, folders, files = next(os.walk(directory))
    except StopIteration: # thrown also if directory does not exist
        return [], []
    return map(FName, folders), map(FName, files)

# We need to split every time we hit a new 'type' of component. So greedily
# match as many of one type as possible (except dots and dashes, since those
# are guaranteed to start a new component)
_component_re = re.compile(r'(\.|-|\d+|[^\d.-]+)')
_separators = frozenset({'.', '-'})
class LooseVersion:
    """A class for representing and comparing versions, where the term
    'version' refers to any and every possible string. The way this class works
    is pretty simple: there are three 'types' of components to a LooseVersion:

     - separators (dots and dashes)
     - digits
     - everything else

    Separators begin a new component to the version, but are not part of the
    version themselves. Digits are compared numerically, so 2 < 10. Everything
    else is compared alphabetically, so 'a' < 'm'. A whole version is compared
    by comparing the components in it as a tuple."""
    _parsed_version: tuple[int | str]

    def __init__ (self, ver_string: str):
        ver_components = _component_re.split(ver_string)
        parsed_version = []
        for ver_comp in ver_components:
            if not ver_comp or ver_comp in _separators:
                # Empty components and separators are not part of the version
                continue
            try:
                parsed_version.append(int(ver_comp))
            except ValueError:
                parsed_version.append(ver_comp)
        self._parsed_version = tuple(parsed_version)

    def __repr__(self):
        return '.'.join([str(c) for c in self._parsed_version])

    def __eq__(self, other):
        if not isinstance(other, LooseVersion):
            return NotImplemented
        return self._parsed_version == other._parsed_version

    def __lt__(self, other):
        if not isinstance(other, LooseVersion):
            return NotImplemented
        return self._parsed_version < other._parsed_version

    def __le__(self, other):
        if not isinstance(other, LooseVersion):
            return NotImplemented
        return self._parsed_version <= other._parsed_version

    def __gt__(self, other):
        if not isinstance(other, LooseVersion):
            return NotImplemented
        return self._parsed_version > other._parsed_version

    def __ge__(self, other):
        if not isinstance(other, LooseVersion):
            return NotImplemented
        return self._parsed_version >= other._parsed_version

    @property
    def version_tuple(self):
        return self._parsed_version

# Util Classes ----------------------------------------------------------------
#------------------------------------------------------------------------------
_not_a_flag = object()  # sentinel for Flags typehints

def flag(index: int | None) -> bool:
    """Type erasing method for assigning Field index values."""
    return index    # type: ignore

class Flags:
    """Represents a flag field.  New Flags classes are defined by subclassing.

    When subclassing, simply typehint attribute names with `bool` to
    have these as aliases for bits in the Flags instance. Bit 0 refers to the
    least significant bit, and successive names increment from there. To
    override which bit an attribute maps to, set it using `= flag(bit)`.

    To support Flags types whose fields are determined at runtime, you can
    specify `= flag(None)` to indicate that the index should be incremented,
    but no name associated with that bit of the field. This is intended for
    usage with static deciders like `fnv_only` and `sse_only`."""
    __slots__ = ('_field',)
    _names: ClassVar[dict[str, int]] = {}

    @classmethod
    def __init_subclass__(cls, *args, **kwargs):
        super().__init_subclass__(*args, **kwargs)
        names_dict = {}
        current_index = 0
        hints = get_type_hints(cls)
        hints = ((att, hint) for att, hint in hints.items() if hint is bool)
        for attr, hint in hints: # we're only considering the 'bool' hints
            override = getattr(cls, attr, _not_a_flag)
            if override is not _not_a_flag:
                if override is None:
                    # None indicates just increment the index
                    current_index += 1
                    continue
                # Error checks
                if not isinstance(override, int):
                    raise TypeError(f'{cls.__name__} flag field index must '
                                    f'be an integer or None, got {override!r}')
                if override < 0:
                    raise ValueError(
                        f'{cls.__name__} flag field index must be a '
                        f'positive integer or None, got {override}')
                current_index = override
            names_dict[attr] = current_index
            current_index += 1
        cls._names = names_dict

    #--Generation
    def __init__(self, value: int | Self = 0):
        """Set the internal int value."""
        object.__setattr__(self, u'_field', int(value))

    def __call__(self,newValue=None): ##: ideally drop in favor of copy (explicit)
        """Returns a clone of self, optionally with new value."""
        if newValue is not None:
            return self.__class__(int(newValue))
        else:
            return self.__class__(self._field)

    def __deepcopy__(self, memodict={}):
        newFlags = self.__class__(self._field)
        memodict[id(self)] = newFlags ##: huh?
        return newFlags

    def __copy__(self):
        return self.__class__(self._field)

    #--As hex string
    def hex(self):
        """Returns hex string of value."""
        return f'{self._field:08X}'
    def dump(self):
        """Returns value for packing"""
        return self._field

    #--As int
    def __int__(self):
        """Return as integer value for saving."""
        return self._field
    def __index__(self):
        """Same as __int__, needed for packing in python3."""
        return self._field

    #--As list
    def __getitem__(self, index): # internal use only - remove!
        """Get value by index. E.g., flags[3]"""
        return bool((self._field >> index) & 1)

    def __setitem__(self,index,value): # internal use only - remove!
        """Set value by index. E.g., flags[3] = True"""
        value = ((value or 0) and 1) << index
        mask = 1 << index
        self._field = ((self._field & ~mask) | value)

    #--As class
    def __getattribute__(self, attr_key: str):
        """Get value by flag name. E.g. flags.isQuestItem.
        Since some flag names may have values set on the class itself via
        `flagname = flag(bit)`, we can't use __getattr__ as accessing these
        won't raise AttributeError (which leads to __getattr__ being called).
        """
        try:
            index = type(self)._names[attr_key]
            return (super().__getattribute__('_field') >> index) & 1 == 1
        except KeyError:
            return super().__getattribute__(attr_key)

    def __setattr__(self, attr_key, value):
        """Set value by flag name. E.g., flags.isQuestItem = False"""
        if attr_key == u'_field':
            object.__setattr__(self, attr_key, value)
        else:
            self.__setitem__(self.__class__._names[attr_key], value)

    #--Native operations
    def __eq__(self, other):
        """Logical equals. No flags set is the same as no flags (None), that's
        what a record that lacks their subrecord has."""
        if isinstance(other, Flags): other = other._field
        return self._field == (0 if other is None else other)

    def __ne__(self, other):
        """Logical not equals."""
        return not self == other

    def __and__(self,other):
        """Bitwise and."""
        if isinstance(other,Flags): other = other._field
        return self.__class__(self._field & other)

    def __invert__(self):
        """Bitwise inversion."""
        return self.__class__(~self._field)

    def __or__(self,other):
        """Bitwise or."""
        if isinstance(other,Flags): other = other._field
        return self.__class__(self._field | other)

    def __xor__(self,other):
        """Bitwise exclusive or."""
        if isinstance(other,Flags): other = other._field
        return self.__class__(self._field ^ other)

    def getTrueAttrs(self):
        """Returns attributes that are true."""
        return tuple(flname for flname in self.__class__._names if
                     getattr(self, flname))

    def __repr__(self):
        """Shows all set flags."""
        allflags = ', '.join(self.getTrueAttrs()) if self._field else 'None'
        return f'0x{self.hex()} ({allflags})'

class TrimmedFlags(Flags):
    """Flags subtype that will discard unnamed flags on __init__ and dump."""
    __slots__ = ()

    def __init__(self, value=0):
        super().__init__(value)
        self._clean_flags()

    def _clean_flags(self):
        """Remove all unnamed flags."""
        final_flags = 0
        for flg_name, flg_idx in self.__class__._names.items():
            if getattr(self, flg_name):
                final_flags |= 1 << flg_idx
        self._field = final_flags

    def dump(self):
        self._clean_flags()
        return super().dump()

#------------------------------------------------------------------------------
##: This seems highly unnecessary now, can we get rid of it?
class MasterSet(set):
    """Set of master names."""
    __slots__ = ()

    def add(self, element):
        """Add a long fid's mod name."""
        try:
            super().add(element.mod_fn)
        except AttributeError:
            if element is not None:
                raise

#------------------------------------------------------------------------------
class DataDict(object):
    """Mixin class that handles dictionary emulation, assuming that
    dictionary is its '_data' attribute."""

    def __init__(self, data_dict):
        self._data = data_dict # not final - see for instance InstallersData

    def __contains__(self,key):
        return key in self._data
    def __getitem__(self,key):
        """Return value for key or raise KeyError if not present."""
        return self._data[key]
    def __setitem__(self,key,value):
        self._data[key] = value
    def __delitem__(self,key):
        del self._data[key]
    def __len__(self):
        return len(self._data)
    def __iter__(self):
        return iter(self._data)
    def values(self):
        return self._data.values()
    def items(self):
        return self._data.items()
    def get(self,key,default=None):
        return self._data.get(key, default)
    def pop(self,key,default=None):
        return self._data.pop(key, default)

#------------------------------------------------------------------------------
class AFile:
    """Abstract file or folder, supports caching."""
    _null_stat = (-1, None)
    __slots__ = ('fsize', 'ftime', '_file_key')

    def __init__(self, fullpath, *, cached_stat=None, **kwargs):
        self._file_key = GPath(fullpath) # abs path of the file but see ModInfo
        # Set cache info (ftime, size[, ctime]) and reload/reset cache
        try:
            self._reset_cache(self._stat_tuple(cached_stat), **kwargs)
        except OSError:
            self._reset_cache(self._null_stat)

    def _stat_tuple(self, cached_stat=None):
        return self.abs_path.size_mtime() if cached_stat is None else (
            cached_stat.st_size, cached_stat.st_mtime)

    @property
    def abs_path(self): return self._file_key

    @abs_path.setter
    def abs_path(self, val): self._file_key = val

    def do_update(self, *, raise_os_error=False, force_update=False,
                  cached_stat=None, **kwargs):
        """Check cache, reset it if needed. Return True if reset else False.
        If the stat call fails and this instance was previously stat'ed we
        consider the file deleted and return True except if raise_os_error is
        True, whereupon raise the OSError we got in stat(). If raise_os_error
        is False user must check if file exists.

        :param raise_os_error: If True, raise on errors instead of just
            resetting the cache and returning.
        :param **kwargs: various:
            - itsa_ghost: In ModInfos, if we have the ghosting info available,
              skip recalculating it.
            - progress: will be useful for installers
        """
        try:
            stat_tuple = self._stat_tuple(cached_stat)
        except OSError: # PY3: FileNotFoundError case?
            file_was_stated = self._file_changed(self._null_stat)
            self._reset_cache(self._null_stat, **kwargs)
            if raise_os_error: raise
            return file_was_stated # file previously existed, we need to update
        if force_update or self._file_changed(stat_tuple):
            self._reset_cache(stat_tuple, load_cache=True, **kwargs)
            return True
        return False

    def _file_changed(self, stat_tuple):
        return (self.fsize, self.ftime) != stat_tuple

    def _reset_cache(self, stat_tuple, **kwargs):
        """Reset cache flags (fsize, ftime,...) and possibly reload the cache
         or reset it (in bsa/inis), so it gets reloaded later. Avoid calling
         outside __init__ and do_update.
        :param **kwargs: various
            - load_cache: if True load the cache (header/masters) in ModInfo
            and SaveInfo)
        """
        self.fsize, self.ftime = stat_tuple

    def fs_copy(self, dupl_path: Path, *, set_time=None, do_move=False):
        """Copy/move file to dup_path. If set_time is None, we set the mtime
        of the duplicate path to ftime. This should really be a
        _mark_not_changed internal API (what about ctime?)."""
        from .env import copy_to, move_to # env imports bolt
        if do_move: move_to(self.abs_path, dupl_path)
        else: copy_to(self.abs_path, dupl_path, set_time or self.ftime)

    def __repr__(self):
        return f'{self.__class__.__name__}<{self.abs_path.stail}>'

class DelFile(AFile):
    """Remember deleted/invalid status (_deleted) and whether the file was
    updated (has_changed). Calling do_update *won't* reset the flag so you
    must reset has_changed yourself when used (cf IniInfos). Use sparingly."""
    __slots__ = ('_deleted', 'has_changed')

    def __init__(self, *args, **kwargs):
        self._deleted = False
        self.has_changed = False
        super().__init__(*args, **kwargs)

    def do_update(self, **kwargs):
        self.has_changed |= (sup := super().do_update(**kwargs))
        return sup # notify for new updates, not the value of has_changed

    def _reset_cache(self, stat_tuple, **kwargs):
        if failed := stat_tuple == self._null_stat:
            # True if file was previously stated or for a new non existing file
            self.has_changed |= not self._deleted
        self._deleted = failed
        super()._reset_cache(stat_tuple, **kwargs)

#------------------------------------------------------------------------------
class ListInfo:
    """Info object displayed in Wrye Bash list - comes last in MI (*above*
    Afile)."""
    file_exts = frozenset() # subclasses that represent files must define this!
    _is_filename = True
    _has_digits = False

    def __init__(self, fn_key):
        self.fn_key = FName(fn_key)

    @classmethod
    def validate_filename_str(cls, name_str: str, allowed_exts=frozenset()):
        """Basic validation of list item name - those are usually filenames, so
        they should contain valid chars. We also require to end in (a subset
        of) file_exts if this is not empty (i.e. apart from projects and
        markers). Return a tuple - if the second element is None validation
        failed and the first element is the message to show. `allowed_exts`
        is noop if cls.file_exts is empty else it must be a subset of those."""
        if not name_str:
            return _('Name may not be empty.'), None
        char = cls._is_filename and Path.has_invalid_chars(name_str)
        if char:
            inv = _('%(new_name)s contains invalid character (%(bad_char)s).')
            return inv % {'new_name': name_str, 'bad_char': char}, None
        if fe := cls.file_exts:
            allowed_exts = (allowed_exts or fe) & fe # disallow unknown exts
            if not os.path.splitext(name_str)[1].lower() in allowed_exts:
                msg = _('%(invalid_name)s does not have correct extension '
                        '(%(allowed_extensions)s).')
                return msg % {'invalid_name': name_str,
                    'allowed_extensions': ', '.join(allowed_exts)}, None
            exts_re = fr'(\.(?:{"|".join(e[1:] for e in allowed_exts)}))'
        else: exts_re = ''
        rePattern = cls._name_re(exts_re)
        maPattern = rePattern.match(name_str)
        if maPattern:
            ma_groups = maPattern.groups(default=u'')
            root = ma_groups[0]
            num_str = ma_groups[1] if cls._has_digits else None
            if not (root or num_str): # allow number only names for screenshots
                pass # will return the error message at the end
            elif cls._has_digits: return FName(root), num_str
            else: return FName(name_str), root
        return (_('Bad extension or file root (%(ext_or_root)s).') % {
            'ext_or_root': name_str}), None

    def validate_name(self, name_str, **kwargs):
        """Only used in _EditableMixin.OnFileEdited and File_Duplicate.Execute.
        """
        # disallow extension change but not if no-extension info type
        if name_str and self.__class__.file_exts:
            kwargs['allowed_exts'] = {self_ext := self.fn_key.fn_ext.lower()}
            if not name_str.lower().endswith(self_ext):
                fm = {'bad_name_str': name_str, 'expected_ext': self_ext}
                return _('%(bad_name_str)s: Incorrect file extension (must be '
                         '%(expected_ext)s).') % fm, None
        return self.__class__.validate_filename_str(name_str, **kwargs)

    @classmethod
    def _name_re(cls, exts_re):
        # The reason we do the regex like this is to support names like
        # foo.ess.ess.ess etc.
        exts_prefix = r'(?=.+\.)' if exts_re else ''
        final_regex = f'^{exts_prefix}(.*?)'
        if cls._has_digits: final_regex += r'(\d*)'
        final_regex += f'{exts_re}$'
        return re.compile(final_regex, re.I)

    # Generate unique filenames when duplicating files etc
    @staticmethod
    def _new_name(base_name, count): # only use in unique_name - count is > 0 !
        r, e = os.path.splitext(base_name)
        return FName(f'{r} ({count}){e}')

    @classmethod
    def unique_name(cls, name_str, check_exists=False, *, __unique_counter=0,
                    names=None):
        base_name = name_str = FName(name_str)
        store = cls._store()
        while (store.store_dir.join(name_str).exists() if check_exists else
               name_str in (names or store)): # must wrap a FNDict
            __unique_counter += 1
            name_str = cls._new_name(base_name, __unique_counter)
        if names is not None: # we are called in a loop to produce unique names
            names.add(name_str)
        return name_str

    def unique_key(self, base=None, names=None) -> FName | None:
        """Generate a unique name based on base - duplicating or renaming."""
        base = self.fn_key if (add_copy := base is None) else base
        if self.__class__.file_exts or (ext := ''):
            base, ext = base.fn_body, base.fn_ext
        new_name = base + (f' {_("Copy")}' if add_copy else '') + ext
        if self.named_as(new_name): # new and old names are ci-same
            return None
        return self.unique_name(new_name, names=names)

    def named_as(self, text_cnt: str): # check if names are ci-same
        return text_cnt == self.fn_key

    # Gui renaming stuff ------------------------------------------------------
    @classmethod
    def rename_area_idxs(cls, text_str, start=0, stop=None):
        """Return the selection span of item being renamed - usually to
        exclude the extension."""
        if cls.file_exts and not start: # start == 0
            return 0, len(GPath(text_str[:stop]).sbody)
        return 0, len(text_str) # if selection not at start reset

    @classmethod
    def _store(cls): # use sparingly
        raise NotImplementedError(f'{cls} does not provide a data store')

    def set_path_keys(self, new_fn: FName, *, infodir=None):
        old_key, self.fn_key = self.fn_key, new_fn
        return {}

    def get_rename_paths(self, new_name, rename_dir, *args):
        return [] # no rename paths for markers

    def info_status(self, **kwargs):
        raise NotImplementedError # screens, bsas

    def __str__(self):
        """Alias for self.fn_key."""
        return self.fn_key

    def __repr__(self):
        return f'{self.__class__.__name__}<{self.fn_key}>'

#------------------------------------------------------------------------------
class AFileInfo(AFile, ListInfo):
    """List Info representing a file."""

    def __init__(self, fullpath, **kwargs):
        ListInfo.__init__(self, fullpath.stail) # ghost must be lopped off
        super().__init__(fullpath, **kwargs)

    def get_rename_paths(self, new_name, rename_dir, *args):
        """Return possible paths this file's renaming might affect (possibly
        omitting some that do not exist)."""
        return [(self.abs_path, (rename_dir or self.info_dir).join(new_name))]

    def fs_copy(self, dupl_path, *, set_time=None, do_move=False):
        from .env import copy_to, move_to # env imports bolt
        dest_dir, dest_fn = dupl_path.headTail
        src_dst = iter(self.get_rename_paths(FName(dest_fn.s), dest_dir,
                                             False))
        src, dst = next(src_dst) # base info path always exists
        if do_move: move_to(src, dst)
        else: copy_to(src, dst, set_time or self.ftime)
        # rest is for cosaves - for mods, as we pass a destDir, we only get one
        # path back from get_rename_paths
        for src, dst in src_dst:
            ##: for makeBackup and Save_Move, the latter needs some thought
            dst.remove() # stale if self has none - copy_to would write into it
            if not src.exists(): continue
            if do_move: move_to(src, dst, check_exist=False)
            else: copy_to(src, dst)

    def set_path_keys(self, new_fn: FName, *, infodir=None):
        super().set_path_keys(new_fn)
        new_path = (infodir or self.info_dir).join(new_fn)
        old_path, self.abs_path = self.abs_path, new_path
        return {old_path: self.abs_path} # use abs_path here for ghosts

    @property
    def info_dir(self):
        return self.abs_path.head

    def get_hide_dir(self):
        return self._store().hide_dir

    def __repr__(self): # bypass AFile - abs path is not always set
        return super(AFile, self).__repr__()

#------------------------------------------------------------------------------
# show your type off - it's unique, maps existing [new] infos fn_keys to tuples
# of (info (call its do_update) [None (call init)], kwargs for the method call)
_RIn = dict[FName, tuple[None | AFileInfo, dict]]
@dataclass(slots=True)
class RefrIn:
    """WIP! requesting refresh from the data store."""
    new_or_present: _RIn = field(default_factory=dict)
    # client is responsible for checking that the infos are actually deleted
    del_infos: set = field(default_factory=set)

    @classmethod
    def from_tabled_infos(cls, store, extra_attrs, *, ghosts=False):
        """Set persistent attributes to info objects, modified in place if
        available in the store, else we are *adding* infos, so we pass the
        att_val _TabledInfo.__init__ parameter, keep uses low."""
        fn_info_dict= {k: (store.get(k) if store else None, v) for k, v in
                       extra_attrs.items()}
        try:
            for k, (inf, kws) in fn_info_dict.items():
                if inf is None: # pass extra_attrs to the info object __init__
                    fn_info_dict[k] = (None, {'att_val': kws})
                else: # set extra_attrs on the info object
                    for att, val in kws.items():
                        inf.set_table_prop(att, val)
                    fn_info_dict[k] = (inf, {
                        'itsa_ghost': inf.is_ghost if ghosts else None})
        except AttributeError: # ScreenInfos
            pass
        return cls(fn_info_dict)

    @classmethod
    def from_added(cls, added_fns):
        if isinstance(added_fns, dict):
            return cls({k: (None, v) for k, v in added_fns.items()})
        return cls({k: (None, {}) for k in added_fns})

    def __ior__(self, other, *, __np=attrgetter_cache['new_or_present']):
        nps, npo = __np(self), __np(other)
        self.del_infos.update(other.del_infos)
        self.del_infos = {v for v in self.del_infos if v.fn_key not in npo}
        for fn in nps.keys() & npo:
            attrs = nps[fn][1]
            for k, v in npo[fn][1].items():
                if isinstance(v, dict):
                    attrs.setdefault(k, {}).update(v)
                else: attrs[k] = v
            nps[fn] = npo[fn][0], attrs  # assignment might flip None <-> info
        for fn in npo.keys() - nps.keys():
            nps[fn] = npo[fn]
        for fn in (nps.keys() & {v.fn_key for v in self.del_infos}):
            del nps[fn]
        return self

#------------------------------------------------------------------------------
@dataclass(slots=True)
class RefrData:
    """Encapsulate info the backend needs to pass on to the UI for refresh."""
    redraw: set[FName] = field(default_factory=set)
    to_del: set[FName] = field(default_factory=set, kw_only=True)
    to_add: set[FName] = field(default_factory=set, kw_only=True)
    # renames are a dict of old fn keys to new fn keys
    renames: dict[FName, FName] = field(default_factory=dict)
    ren_paths: dict[Path, Path] = field(default_factory=dict)

    def __bool__(self):
        return bool(self.to_add or self.to_del or self.redraw)

    def __ior__(self, other):
        # we suppose `other` is more up to date so deleted infos might reappear
        self.to_del -= other.new_changed()
        self.to_del |= other.to_del
        for att in ('redraw', 'to_add'):
            (attr := getattr(self, att)).update(getattr(other, att))
            attr.difference_update(other.to_del)
        for att in ('renames', 'ren_paths'):
            getattr(self, att).update(getattr(other, att))
        return self

    def new_changed(self): return self.to_add | self.redraw

    @property
    def is_rename(self) -> bool:
        """True if it's a rename operation (or duplicating in store_dir)."""
        return self.renames and all(k != v for k, v in self.renames.items())

#------------------------------------------------------------------------------
class PickleDict(object):
    """Dictionary saved in a pickle file.
    Note: self.vdata and self.data are not reassigned! (Useful for some clients.)"""
    def __init__(self, pkl_path, readOnly=False, load_pickle=False):
        """Initialize."""
        self._pkl_path = pkl_path
        self._backup = pkl_path.backup
        self.readOnly = readOnly
        self.vdata = {}
        self.pickled_data = {}
        if load_pickle: self.load()

    def exists(self):
        return self._pkl_path.exists() or self._backup.exists()

    class Mold(Exception):
        def __init__(self, moldedFile):
            msg = (f'Your settings in {moldedFile} come from an ancient Bash '
                   f'version. Please load them in 307 so they are converted '
                   f'to the newer format')
            super(PickleDict.Mold, self).__init__(msg)

    def load(self):
        """Loads vdata and data from file or backup file.

        If file does not exist, or is corrupt, then reads from backup file. If
        backup file also does not exist or is corrupt, then no data is read. If
        no data is read, then self.data is cleared.

        A file we can't read, say as it is in use, raises: taken for a missing
        one it would be overwritten.

        If file exists and has a vdata header, then that will be recorded in
        self.vdata. Otherwise, self.vdata will be empty.

        Returns:
          0: No data read (files don't exist and/or are corrupt)
          1: Data read from file
          2: Data read from backup file
        """
        from .env import copy_to, move_to # env imports bolt
        self.vdata.clear()
        self.pickled_data.clear()
        cor = cor_name =  None
        def _perform_load():
            self.vdata.update(pickle.load(ins, encoding='bytes'))
            self.pickled_data.update(pickle.load(ins, encoding='bytes'))
        for path in (self._pkl_path, self._backup):
            if cor is not None:
                move_to(cor, cor_name)
                cor = None
            try:
                resave = False
                with path.open(u'rb') as ins:
                    try:
                        firstPickle = pickle.load(ins, encoding='bytes')
                    except ValueError:
                        cor = path
                        cor_name = GPath(f'{path} ({timestamp()}).corrupted')
                        deprint(f'Unable to load {path} (will be moved to '
                                f'"{cor_name.tail}")', traceback=True)
                        continue  # file corrupt - try next file
                    if firstPickle == u'VDATA3':
                        _perform_load() # new format, simply load
                    elif firstPickle == b'VDATA2':
                        # old format, load and convert
                        _perform_load()
                        self.vdata = _conv_obj(self.vdata)
                        self.pickled_data = _conv_obj(self.pickled_data)
                        deprint(f'Converted {path} to VDATA3 format')
                        resave = True
                    else:
                        raise PickleDict.Mold(path)
                # Check if we need to resave the settings after conversion
                if resave:
                    # Make a permanent backup copy of the VDATA2 version before
                    # saving over it
                    copy_to(path, path.root + '-vdata2.dat.bak') # Path.__add__
                    self.save()
                return 1 + (path == self._backup)
            except (FileNotFoundError, EOFError, ValueError,
                    pickle.UnpicklingError):
                pass
        else:
            if cor is not None:
                move_to(cor, cor_name)
        #--No files and/or files are corrupt
        return 0

    def save(self):
        """Save to pickle file.

        Three objects are writen - a version string and the vdata and
        pickled_data dictionaries, in this order. Current version string is
        VDATA3."""
        if self.readOnly: return False
        from .env import copy_to # env imports bolt
        #--Pickle it
        with self._pkl_path.replace_with_temp() as temp_pkl:
            with open(temp_pkl, 'wb') as out:
                for pkl in ('VDATA3', self.vdata, self.pickled_data):
                    pickle.dump(pkl, out, -1)
            try:
                copy_to(self._pkl_path, self._backup)
            except FileNotFoundError:
                pass # No settings file to back up yet, this is fine
        return True

    def __repr__(self):
        return f'PickleDict<{self._pkl_path}>'

#------------------------------------------------------------------------------
class Settings(DataDict):
    """Settings/configuration dictionary with persistent storage.

    Default setting for configurations are either set in bulk (by the
    loadDefaults function) or are set as needed in the code (e.g., various
    auto-continue settings for bash). Only settings that have been changed from
    the default values are saved in persistent storage."""

    def __init__(self, dictFile):
        """Initialize. Read settings from dictFile."""
        self.dictFile = dictFile
        if self.dictFile:
            res = dictFile.load()
            self.vdata = dictFile.vdata.copy()
            super().__init__(dictFile.pickled_data.copy())
        else:
            self.vdata = {}
            super().__init__({})
        self._default_settings = {}

    def loadDefaults(self, default_settings):
        """Add default settings to dictionary."""
        self._default_settings = default_settings
        #--Clean colors dictionary
        if (color_dict := self.get(u'bash.colors', None)) is not None:
            currentColors = set(color_dict)
            defaultColors = set(default_settings[u'bash.colors'])
            invalidColors = currentColors - defaultColors
            missingColors = defaultColors - currentColors
            for key in invalidColors:
                del self[u'bash.colors'][key]
            for key in missingColors:
                self[u'bash.colors'][key] = default_settings[u'bash.colors'][key]
        # fill up missing settings from defaults, making sure we do not
        # modify the latter
        self._data = collections.ChainMap(self._data, copy.deepcopy(
            self._default_settings))

    def save(self):
        """Save to pickle file. Only key/values differing from defaults are
        saved."""
        dictFile = self.dictFile
        dictFile.vdata = self.vdata.copy()
        to_save = {}
        dflts = self._default_settings
        for sett_key, sett_val in self.items():
            if sett_key in dflts and dflts[sett_key] == sett_val:
                continue # not all settings are in defaults
            to_save[sett_key] = sett_val
        self.dictFile.pickled_data = to_save
        dictFile.save()

# Structure wrappers ----------------------------------------------------------
class _StructsCache(dict):
    __slots__ = ()
    def __missing__(self, key):
        return self.setdefault(key, struct.Struct(key))

structs_cache = _StructsCache()
def unpack_str16(ins, *, __unpack=structs_cache['H'].unpack) -> bytes:
    return ins.read(__unpack(ins.read(2))[0])
def unpack_str32(ins, *, __unpack=structs_cache['I'].unpack) -> bytes:
    return ins.read(__unpack(ins.read(4))[0])
def unpack_int(ins, *, __unpack=structs_cache['I'].unpack) -> int:
    return __unpack(ins.read(4))[0]
def pack_int(out, value: int, *, __pack=structs_cache['=I'].pack):
    out.write(__pack(value))
def unpack_int64(ins, *, __unpack=structs_cache['Q'].unpack) -> int:
    return __unpack(ins.read(8))[0]
def unpack_short(ins, *, __unpack=structs_cache['H'].unpack) -> int:
    return __unpack(ins.read(2))[0]
def pack_short(out, val: int, *, __pack=structs_cache['=H'].pack):
    out.write(__pack(val))
def unpack_float(ins, *, __unpack=structs_cache['f'].unpack) -> float:
    return __unpack(ins.read(4))[0]
def pack_float(out, val: float, *, __pack=structs_cache['=f'].pack):
    out.write(__pack(val))
def unpack_double(ins, *, __unpack=structs_cache['d'].unpack) -> float:
    return __unpack(ins.read(8))[0]
def pack_double(out, val: float, *, __pack=structs_cache['=d'].pack):
    out.write(__pack(val))
def unpack_byte(ins, *, __unpack=structs_cache['B'].unpack) -> int:
    return __unpack(ins.read(1))[0]
def pack_byte(out, val: int, *, __pack=structs_cache['=B'].pack):
    out.write(__pack(val))
def unpack_int_signed(ins, *, __unpack=structs_cache['i'].unpack) -> int:
    return __unpack(ins.read(4))[0]
def pack_int_signed(out, val: int, *, __pack=structs_cache['=i'].pack):
    out.write(__pack(val))
def unpack_int64_signed(ins, *, __unpack=structs_cache['q'].unpack) -> int:
    return __unpack(ins.read(8))[0]
def unpack_4s(ins, *, __unpack=structs_cache['4s'].unpack) -> bytes:
    return __unpack(ins.read(4))[0]
def pack_4s(out, val: bytes, *, __pack=structs_cache['=4s'].pack):
    out.write(__pack(val))
def unpack_str16_delim(ins, *, __unpack=structs_cache['Hc'].unpack) -> bytes:
    str_len = __unpack(ins.read(3))[0]
    # The actual string (including terminator) isn't stored for empty strings
    if not str_len: return b''
    str_value = ins.read(str_len)
    ins.seek(1, 1) # discard string terminator
    return str_value
def unpack_str_int_delim(ins, *, __unpack=structs_cache['Ic'].unpack) -> int:
    return __unpack(ins.read(5))[0]
def unpack_str_byte_delim(ins, *, __unpack=structs_cache['Bc'].unpack) -> int:
    return __unpack(ins.read(2))[0]
def unpack_str8(ins, *, __unpack=structs_cache['B'].unpack) -> bytes:
    return ins.read(__unpack(ins.read(1))[0])
def pack_str8(out, val: bytes, *, __pack=structs_cache['=B'].pack):
    pack_byte(out, len(val))
    out.write(val)
def pack_bzstr8(out, val: bytes, *, __pack=structs_cache['=B'].pack):
    pack_byte(out, len(val) + 1)
    out.write(val)
    out.write(b'\x00')
def pack_byte_signed(out, value: int, *, __pack=structs_cache['b'].pack):
    out.write(__pack(value))

def unpack_many(ins, fmt: str):
    return struct_unpack(fmt, ins.read(struct.calcsize(fmt)))

def unpack_spaced_string(ins, replacement_char=b'\x07') -> bytes:
    """Unpacks a space-terminated string. Occurs if someone used
    std::stringstream to convert struct data into strings. Obviously that means
    a replacement character is needed for spaces, which is \x07 by default."""
    wip_string = []
    while next_char := ins.read(1):
        if next_char == b' ': return b''.join(wip_string)
        wip_string.append(b' ' if next_char == replacement_char else next_char)
    raise struct_error('No space at the end of the string') # end of file

#------------------------------------------------------------------------------
class DataTable(PickleDict):
    """Simple data table of rows and columns, saved in a pickle file. It is
    currently used by TableFileInfos to pickle properties associated with
    mod/save/bsa/ini files, where each file is a row, and each property (e.g.
    modified date or 'mtime') is a column.

    self.pickled_data is actually a dictionary of dictionaries. E.g.
        propValue = self.pickled_data['fileName']['propName']
    Rows are the first index ('fileName') and columns are the second index
    ('propName')."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pickled_data = forward_compat_path_to_fn(self.pickled_data)

# Util Functions --------------------------------------------------------------
#------------------------------------------------------------------------------
def cmp_(x, y):
    """Compares x and y. For backwards compatibility since py3 drops cmp."""
    # TODO(lojack): Hunt down and rewrite any usages of this
    return (x > y) - (x < y)

class Rounder(float):
    """Float wrapper used for inexact comparison of float record elements."""
    __slots__ = ()

    #--Hash/Compare
    def __hash__(self):
        raise TypeError(f'unhashable type: {type(self)}')
    def __eq__(self, b, rel_tol=1e-06, abs_tol=1e-12):
        """Check if the two floats are equal to the sixth place (relatively)
        or to the twelfth place (absolutely). Note that these parameters
        were picked fairly arbitrarily, so feel free to tweak them if they
        turn out to be a problem.""" # PY3: drop in favor of math.isclose
        try:
            return abs(self - b) <= max(rel_tol * max(abs(self), abs(b)),
                                        abs_tol)
        except TypeError:
            return super(Rounder, self).__eq__(b)
    def __ne__(self, b, rel_tol=1e-06, abs_tol=1e-12):
        try:
            return abs(self - b) > max(rel_tol * max(abs(self), abs(b)),
                                       abs_tol)
        except TypeError:
            return super(Rounder, self).__ne__(b)
    def __lt__(self, other):
        return self != other and super(Rounder, self).__lt__(other)
    def __gt__(self, other):
        return self != other and super(Rounder, self).__gt__(other)
    def __le__(self, other):
        return self == other or super(Rounder, self).__lt__(other)
    def __ge__(self, other):
        return self == other or super(Rounder, self).__gt__(other)
    #--repr
    def __repr__(self):
        return f'{type(self).__name__}({super(Rounder, self).__repr__()})'
    def __str__(self):
        return f'{round(self, 6):.6f}'  # for writing out in csv

    # Action API --------------------------------------------------------------
    def dump(self): return self  ##: TODO round?

def cstrip(inString): # TODO(ut): hunt down and deprecate - it's O(n)+
    """Convert c-string (null-terminated string) to python string."""
    zeroDex = inString.find(b'\x00')
    if zeroDex == -1:
        return inString
    else:
        return inString[:zeroDex]

def text_wrap(text_to_wrap, width=60):
    """Wraps paragraph to width characters."""
    pars = [textwrap.fill(line, width) for line in text_to_wrap.split(u'\n')]
    return u'\n'.join(pars)

# Constants used for censoring the user's home directory (see below)
_USER_DIR = os.path.expanduser('~')
_CENSORED_DIR = os.path.join(os.path.split(_USER_DIR)[0], '*****')

def censor_home(msg: str) -> str:
    """Hide the user name in the paths in msg - also in their reprs (e.g. in
    OSErrors), which double the backslashes on Windows."""
    return msg.replace(_USER_DIR, _CENSORED_DIR).replace(
        *(d.replace('\\', '\\\\') for d in (_USER_DIR, _CENSORED_DIR)))

def deprint(*args, traceback=False, trace=True, frame=1):
    """Prints message along with file and line location.
       Available keyword arguments:
       trace: (default True) - if a Truthy value, displays the module,
              line number, and function this was used from
       traceback: (default False) - if a Truthy value, prints any tracebacks
              for exceptions that have occurred.
       frame: (default 1) - With `trace`, determines the function caller's
              frame for getting the function name
    """
    if trace:
        # Warning: This may be CPython-only due to _getframe usage - if we ever
        # want to run on something besides CPython, add a fallback path that
        # uses the (much slower) inspect.stack() API
        parent_frame = sys._getframe(frame)
        code_obj = parent_frame.f_code
        msg = f'{os.path.basename(code_obj.co_filename)} ' \
              f'{parent_frame.f_lineno:4d} {code_obj.co_name}: '
    else:
        msg = u''
    try:
        msg += ' '.join([f'{x}' for x in args]) # OK, even with unicode args
    except UnicodeError:
        # If the args failed to convert to unicode for some reason
        # we still want the message displayed any way we can
        for x in args:
            try:
                msg += f' {x}'
            except UnicodeError:
                msg += f' {x!r}'
    # Print to stdout by default, but change to stderr if we have an error
    target_stream = sys.stdout
    if traceback:
        target_stream = sys.stderr
        exc_fmt = _traceback.format_exc()
        msg += f'\n{exc_fmt}'
    # Censor the user's home directory - we're on py3 now so no more need to
    # worry about unicode weirdness, this is now just a way for people to
    # unknowingly doxx themselves
    print(censor_home(msg), flush=True, file=target_stream)

@contextmanager
def redirect_stdout_to_deprint(use_bytes=False):
    io_stream = (io.StringIO, io.BytesIO)[use_bytes]()
    with redirect_stdout(io_stream):
        yield
    # 1 = this function's frame
    # 2 = @contextmanager's frame
    # 3 = caller's frame
    # rstrip to remove newlines due to using io.<*>IO
    deprint(io_stream.getvalue().rstrip(), frame=3)

def getMatch(reMatch,group=0):
    """Returns the match or an empty string."""
    if reMatch: return reMatch.group(group)
    else: return u''

# Log/Progress ----------------------------------------------------------------
#------------------------------------------------------------------------------
class LogFile:
    """Log Callable wrapping an io.StringIO instance.

    Log is divided into sections with headers. Header text is assigned (through
    setHeader), but isn't written until a message is written under it. I.e.,
    if no message are written under a given header, then the header itself is
    never written."""

    def __init__(self):
        self.out = io.StringIO()
        self.log_header = None
        self.prevHeader = None

    def setHeader(self,header,writeNow=False,doFooter=True):
        """Sets the header."""
        self.log_header = header
        if self.prevHeader:
            self.prevHeader += 'x'
        self.doFooter = doFooter
        if writeNow: self()

    def __call__(self,message=None,appendNewline=True):
        """Callable. Writes message, and if necessary, header and footer."""
        if self.log_header != self.prevHeader:
            if self.prevHeader and self.doFooter:
                self.writeFooter()
            if self.log_header:
                self.writeLogHeader(self.log_header)
            self.prevHeader = self.log_header
        if message: self.writeMessage(message,appendNewline)

    def writeLogHeader(self, header):
        self.out.write(header + '\n')

    def writeFooter(self):
        self.out.write('\n')

    def writeMessage(self,message,appendNewline):
        self.out.write(message)
        if appendNewline: self.out.write('\n')

#------------------------------------------------------------------------------
class Progress(object):
    """Progress Callable: Shows progress when called."""
    def __init__(self, full=1.0):
        if not full: raise exception.ArgumentError('Full must be non-zero!')
        self.message = ''
        self.full = 1.0 * full
        self.state = 0

    def getParent(self):
        return None

    def setFull(self, full):
        """Sets full and for convenience, returns self."""
        if not full: raise exception.ArgumentError('Full must be non-zero!')
        self.full = 1.0 * full
        return self

    def plus(self,increment=1):
        """Increments progress by 1."""
        self.__call__(self.state+increment)

    def __call__(self,state,message=u''):
        """Update progress with current state. Progress is state/full."""
        if self.full == 0:
            raise exception.ArgumentError('Full must be non-zero!')
        if message: self.message = message
        self._do_progress(1.0 * state / self.full, self.message)
        self.state = state

    def _do_progress(self, state, message):
        """Default _do_progress does nothing."""

    # __enter__ and __exit__ for use with the 'with' statement
    def __enter__(self): return self
    def __exit__(self, exc_type, exc_value, exc_traceback): pass

#------------------------------------------------------------------------------
class SubProgress(Progress):
    """Sub progress goes from base to ceiling."""
    def __init__(self,parent,baseFrom=0.0,baseTo=u'+1',full=1.0,silent=False):
        """For creating a subprogress of another progress meter.
        progress: parent (base) progress meter
        baseFrom: Base progress when this progress == 0.
        baseTo: Base progress when this progress == full
          Usually a number. But string '+1' sets it to baseFrom + 1
        full: Full meter by this progress' scale."""
        Progress.__init__(self,full)
        if baseTo == u'+1': baseTo = baseFrom + 1
        if baseFrom < 0 or baseFrom >= baseTo:
            raise exception.ArgumentError(u'BaseFrom must be >= 0 and BaseTo must be > BaseFrom')
        self.parent = parent
        self.baseFrom = baseFrom
        self.scale = 1.0*(baseTo-baseFrom)
        self.silent = silent

    def __call__(self,state,message=u''):
        """Update progress with current state. Progress is state/full."""
        if self.silent: message = u''
        self.parent(self.baseFrom+self.scale*state/self.full,message)
        self.state = state

#------------------------------------------------------------------------------
def readCString(ins, file_path):
    """Read null terminated string, dropping the final null byte."""
    byte_list = []
    for b in iter(partial(ins.read, 1), b''):
        if b == b'\0': break
        byte_list.append(b)
    else:
        raise exception.FileError(file_path,
                                  u'Reached end of file while expecting null')
    return b''.join(byte_list)

class StringTable(dict):
    """For reading .STRINGS, .DLSTRINGS, .ILSTRINGS files."""
    encodings = {
        # Encoding to fall back to if UTF-8 fails, based on language. Default
        # is the one in the settings, as we dump these strings in that
        'russian': 'cp1251',
    }

    def loadFile(self, path, progress, lang='english'):
        formatted = path.cext != '.strings'
        backupEncoding = self.encodings.get(lang.lower(), paths.pluginEncoding)
        if backupEncoding in (None, 'utf-8'): # we try UTF-8 first anyway
            backupEncoding = 'cp1252' # Western European
        try:
            # These may be extracted from a BSA, so their case may not match
            # what we expect at all
            from .env import canonize_ci_path
            canon_path = canonize_ci_path(path)
            with open(canon_path, u'rb') as ins:
                ins.seek(0, os.SEEK_END)
                eof = ins.tell()
                ins.seek(0)
                if eof < 8:
                    deprint(f"Warning: Strings file '{canon_path}' file size "
                            f"({eof}) is less than 8 bytes. 8 bytes "
                            f"are the minimum required by the expected "
                            f"format, assuming the Strings file is empty.")
                    return
                numIds,dataSize = unpack_many(ins, u'=2I')
                progress.setFull(max(numIds,1))
                stringsStart = 8 + (numIds*8)
                if stringsStart != eof-dataSize:
                    deprint(f"Warning: Strings file '{canon_path}' dataSize "
                            f"element ({dataSize}) results in a string start "
                            f"location of {eof - dataSize}, but the expected "
                            f"location is {stringsStart}")
                id_ = -1
                offset = -1
                for x in range(numIds):
                    try:
                        progress(x)
                        id_,offset = unpack_many(ins, u'=2I')
                        pos = ins.tell()
                        ins.seek(stringsStart + offset)
                        if formatted:
                            value = unpack_str32(ins) # TODO(ut): unpack_str32_null
                            # seems needed, strings are null terminated
                            value = cstrip(value)
                        else:
                            # drops the null byte
                            value = readCString(ins, canon_path)
                        try:
                            value = value.decode('utf-8')
                        except UnicodeDecodeError:
                            value = decoder(value, backupEncoding)
                        ins.seek(pos)
                        self[id_] = value
                    except:
                        deprint('\n'.join(
                            ['Error reading string file:', f'id: {id_}',
                             f'offset: {offset}', f'filePos: {ins.tell()}']))
                        raise
        except:
            deprint(u'Error loading string file:', path.stail, traceback=True)
            return

#------------------------------------------------------------------------------
_esub_component = re.compile(r'\$(\d+)\(([^)]+)\)')
_rsub_component = re.compile(r'\\(\d+)')
_plain_component = re.compile(r'[^\\\$]+')

def build_esub(esub_str):
    r"""Builds an esub (enhanced substitution) callable and returns it. These
    expand normal re.sub syntax to allow the case of a match to be preserved,
    even while the letters change.

    The syntax looks like this:
        my_sub = build_esub('$1(s)tamina')
        print(re.sub(r'\b(f|F)atigue\b', my_sub, u'Fatigue'))
        # prints 'Stamina'

    The $1(s) part is what's important. The $1 identifies which regex group to
    target. The part in parentheses will be what the case of the group gets
    applied to."""
    # Callables we'll chain together at the end
    final_components = []
    i = 0
    while i < len(esub_str):
        esub_match = _esub_component.match(esub_str, i)
        if esub_match:
            # esub substitution - return the target string, with the case of
            # the wanted group's contents
            esub_group = int(esub_match.group(1))
            target_str = esub_match.group(2)
            def esub_impl(ma_obj, g=esub_group, s=target_str):
                wip_str = []
                wip_append = wip_str.append
                for t, o in zip(s, ma_obj.group(g)):
                    # Carry forward the target string, but keep the case
                    wip_append(t.upper() if o.isupper() else t.lower())
                # Add in the rest of the target string unchanged
                return u''.join(wip_str + list(s[len(wip_str):]))
            final_components.append(esub_impl)
            i = esub_match.end(0)
            continue # skip the other match attempts
        rsub_match = _rsub_component.match(esub_str, i)
        if rsub_match:
            # Regular substitution - return the wanted group's contents
            rsub_group = int(rsub_match.group(1))
            def rsub_impl(ma_obj, g=rsub_group):
                return ma_obj.group(g)
            final_components.append(rsub_impl)
            i = rsub_match.end(0)
            continue # skip the plain match attempt
        plain_match = _plain_component.match(esub_str, i)
        if plain_match:
            # Plain component, just return it unaltered (and make sure to
            # capture the value of group(0) so that plain_match can get GC'd)
            plain_contents = plain_match.group(0)
            final_components.append(lambda _ma_obj, p=plain_contents: p)
            i = plain_match.end(0)
            continue # skip the error check
        raise SyntaxError(f'Could not parse esub string {esub_str!r}')
    def final_impl(ma_obj):
        return u''.join(c(ma_obj) for c in final_components)
    return final_impl

#------------------------------------------------------------------------------
# We want record attributes to be ASCII
_valid_rpath_attr = re.compile(r'^[^\d\W]\w*\Z', re.ASCII)

class _ARP_Subpath(object):
    """Abstract base class for all subpaths of a larger record path."""
    __slots__ = ('_subpath_attr', '_next_subpath',)

    def __init__(self, sub_rpath: str, rest_rpath: str):
        if not _valid_rpath_attr.match(sub_rpath):
            raise SyntaxError(f"'{sub_rpath}' is not a valid subpath. "
                              f"Your record path likely contains a typo.")
        elif iskeyword(sub_rpath):
            raise SyntaxError(f"Record path subpaths may not be "
                              f"Python keywords (was '{sub_rpath}').")
        self._subpath_attr = sub_rpath
        self._next_subpath = _parse_rpath(rest_rpath)

    # See RecPath for documentation of these methods
    def rp_eval(self, record) -> list:
        raise NotImplementedError

    def rp_map(self, record, func, *args) -> None:
        raise NotImplementedError

class _RP_Subpath(_ARP_Subpath):
    """A simple, intermediate subpath. Simply forwards all calls to the next
    part of the record path."""
    def rp_eval(self, record) -> Iterable:
        try:
            return self._next_subpath.rp_eval(getattr(
                record, self._subpath_attr))
        except AttributeError: # if getattr returns None next rp_eval will blow
            return []

    def rp_map(self, record, func, *args) -> None:
        self._next_subpath.rp_map(getattr(record, self._subpath_attr), func,
                                  *args)

    def __repr__(self):
        return f'{self._subpath_attr}.{self._next_subpath!r}'

class _RP_LeafSubpath(_ARP_Subpath):
    """The final part of a record path. This is the part that actually gets
    and sets values. Those values must be str instances."""

    def rp_eval(self, record):
        rec_val = getattr(record, self._subpath_attr)
        return [str(rec_val)] if rec_val is not None else []

    def rp_map(self, record, func, *args) -> None:
        s_attr = self._subpath_attr
        rec_val = getattr(record, s_attr)
        if rec_val is not None:
            setattr(record, s_attr, func(*args, str(rec_val)))

    def __repr__(self):
        return self._subpath_attr

class _RP_IteratedSubpath(_ARP_Subpath):
    """An iterated part of a record path, corresponding to a record attribute
    that holds a list of (Mel) objects. A record path can't resolve to more
    than one value unless it involves at least one of these."""
    def __init__(self, sub_rpath, rest_rpath):
        if not rest_rpath: raise SyntaxError('A RecPath may not end with an '
                                             'iterated subpath.')
        super().__init__(sub_rpath, rest_rpath)

    def rp_eval(self, record) -> Iterable:
        eval_next = self._next_subpath.rp_eval
        return chain(*map(eval_next, getattr(record, self._subpath_attr)))

    def rp_map(self, record, func, *args) -> None:
        map_next = self._next_subpath.rp_map
        for rec_element in getattr(record, self._subpath_attr):
            map_next(rec_element, func, *args)

    def __repr__(self):
        return f'{self._subpath_attr}[*].{self._next_subpath!r}'

class _RP_OptionalSubpath(_RP_Subpath):
    """An optional part of a record path. If it doesn't exist, mapping and
    evaluating will simply not continue past this part."""
    def __init__(self, sub_rpath, rest_rpath):
        if not rest_rpath: raise SyntaxError('A RecPath may not end with an '
                                             'optional subpath.')
        super().__init__(sub_rpath, rest_rpath)

    def rp_eval(self, record) -> Iterable:
        try:
            return super().rp_eval(record)
        except AttributeError:
            return [] # Attribute did not exist, rest of the path evals to []

    def rp_map(self, record, func, *args) -> None:
        try:
            super().rp_map(record, func, *args)
        except AttributeError:
            pass # Attribute did not exist, can't map any further

    def __repr__(self):
        return f'{self._subpath_attr}?.{self._next_subpath!r}'

class RecPath(object):
    """Record paths (or 'rpaths' for short) provide a way to get and set
    attributes from a record, even if the way to those attributes is very
    complex (e.g. contains repeated or optional attributes). Does quite a bit
    of validation and preprocessing, making it much faster and safer than a
    'naive' solution. See the wiki page '[dev] Record Paths' for a full
    overview of syntax and usage. Current implementation supports paths to
    record attributes of type str, using None to signal the absence of the
    attribute."""
    __slots__ = ('_root_subpath',)

    def __init__(self, rpath_str: str):
        self._root_subpath = _parse_rpath(rpath_str)

    def rp_eval(self, record) -> Iterable:
        """Evaluates this record path for the specified record, returning a
        list of all attribute values that it resolved to."""
        return self._root_subpath.rp_eval(record)

    def rp_map(self, record, func, *args) -> None:
        """Maps the specified function over all the values that this record
        path points to and assigns the altered values to the corresponding
        attributes on the specified record. *args is an array of arguments
        for func that are passed first, followed by the record value, as in
        func(*args, rec_val)"""
        self._root_subpath.rp_map(record, func, *args)

    def __repr__(self):
        return repr(self._root_subpath)

def _parse_rpath(rpath_str: str) -> _ARP_Subpath | None:
    """Parses the given unicode string as an RPath subpath."""
    if not rpath_str: return None
    sub_rpath, rest_rpath = (rpath_str.split('.', 1) if '.' in rpath_str
                             else (rpath_str, None))
    # Iterated subpath
    if sub_rpath.endswith('[*]'):
        return _RP_IteratedSubpath(sub_rpath[:-3], rest_rpath)
    # Optional subpath
    elif sub_rpath.endswith('?'):
        return _RP_OptionalSubpath(sub_rpath[:-1], rest_rpath)
    else:
        return (_RP_Subpath if rest_rpath else
                _RP_LeafSubpath)(sub_rpath, rest_rpath)

#------------------------------------------------------------------------------
_digit_re = re.compile('([0-9]+)')

def natural_key():
    """Returns a sort key for 'natural' sort order, i.e. similar to how most
    file managers display it - a1.png, a2.png, a10.png. Can handle both strings
    and paths. Inspired by
    https://blog.codinghorror.com/sorting-for-humans-natural-sort-order/."""
    def _to_cmp(sub_str):
        """Helper function that prepares substrings for comparison."""
        return int(sub_str) if sub_str.isdigit() else sub_str.lower()
    return lambda curr_str: [_to_cmp(s) for s in
                             _digit_re.split(f'{curr_str}')]

def dict_sort(di, *, key_f=None, values_dex=(), by_value=False, reverse=False):
    """WIP wrap common dict sorting patterns - key_f if passed takes
    precedence, then values_dex then by_value. Copies the keys."""
    if key_f is None:
        if values_dex:
            key_f = lambda k: tuple(di[k][x] for x in values_dex)
        elif by_value:
            key_f = lambda k: di[k]
    for k_ in sorted(di, key=key_f, reverse=reverse):
        yield k_, di[k_]

#------------------------------------------------------------------------------
def readme_url(mopy, advanced=False, skip_local=False):
    """Return the URL of the WB readme in the specified Mopy folder - or of
    the hosted one, if it is missing or skip_local is set."""
    readme_name = (u'Wrye Bash Advanced Readme.html' if advanced else
                   u'Wrye Bash General Readme.html')
    readme = mopy.join(u'Docs', readme_name)
    if not skip_local and readme.is_file():
        readme = u'file:///' + readme.s.replace(u'\\', u'/')
    else:
        # Fallback to hosted version
        readme = f'http://wrye-bash.github.io/docs/{readme_name}'
    return readme.replace(u' ', u'%20')

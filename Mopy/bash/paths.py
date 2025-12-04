# -*- coding: utf-8 -*-
#
# GPL License and Copyright Notice ============================================
#  This file is part of Wrye Bash.
#
#  Wrye Bash is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  Wrye Bash is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Wrye Bash; if not, write to the Free Software Foundation,
#  Inc., 59 Temple Place - Suite 330, Boston, MA  02111-1307, USA.
#
#  Wrye Bash copyright (C) 2005-2009 Wrye, 2010-2025 Wrye Bash Team
#  https://github.com/wrye-bash
#
# =============================================================================
"""Houses Path, our file path class, along with FName and the encoding and
file system helpers they need. A very top level module - at module level it
imports only exception from Wrye Bash, so that even bass can import it."""
from __future__ import annotations

import io
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import webbrowser
from typing import Iterator, overload
from zlib import crc32

from . import exception

try:
    import chardet
except ImportError:
    chardet = None # We will raise an error on boot in bash._import_deps

#-- To make commands executed with Popen hidden
startupinfo = None
os_name = os.name ##:(600) usages belong to env
if os_name =='nt':
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

# Reflinks --------------------------------------------------------------------
try:
    from reflink import reflink, ReflinkImpossibleError
except ImportError:
    # Optional, no reflink copies will be possible if missing
    reflink = ReflinkImpossibleError = None

if reflink is not None:
    def _copy_or_reflink(a: str | os.PathLike, b: str | os.PathLike):
        """Behaves like shutil.copyfile, but uses a reflink if possible. See
        https://en.wikipedia.org/wiki/Data_deduplication#reflink for more
        information."""
        a, b = os.fspath(a), os.fspath(b)  # reflink needs strings
        try:
            reflink(a, b)
        except (OSError, ReflinkImpossibleError, NotImplementedError):
            shutil.copyfile(a, b)

    def copy_or_reflink2(a: str | os.PathLike, b: str | os.PathLike):
        """Behaves like shutil.copy2, but uses a reflink if possible. See
        https://en.wikipedia.org/wiki/Data_deduplication#reflink for more
        information."""
        a, b = os.fspath(a), os.fspath(b)  # reflink needs strings
        try:
            # Don't alter b itself in case we need to fall back to copy2
            if os.path.isdir(final_b := b):
                final_b = os.path.join(final_b, os.path.basename(a))
            reflink(a, final_b)
            shutil.copystat(a, final_b)
        except (OSError, ReflinkImpossibleError, NotImplementedError):
            shutil.copy2(a, b)
else:
    def _copy_or_reflink(a: str | os.PathLike, b: str | os.PathLike):
        """Behaves like shutil.copyfile, but uses a reflink if possible. See
        https://en.wikipedia.org/wiki/Data_deduplication#reflink for more
        information."""
        shutil.copyfile(a, b)

    def copy_or_reflink2(a: str | os.PathLike, b: str | os.PathLike):
        """Behaves like shutil.copy2, but uses a reflink if possible. See
        https://en.wikipedia.org/wiki/Data_deduplication#reflink for more
        information."""
        shutil.copy2(a, b)

# Unicode ---------------------------------------------------------------------
#--decode unicode strings
#  This is only useful when reading fields from mods, as the encoding is not
#  known.  For normal filesystem interaction, these functions are not needed
encodingOrder = (
    'ascii',    # Plain old ASCII (0-127)
    'gbk',      # GBK (simplified Chinese + some)
    'cp932',    # Japanese
    'cp949',    # Korean
    'cp1252',   # English (extended ASCII)
    'utf8',
    'cp500',
    'UTF-16LE',
)
if os_name =='nt':
    encodingOrder += ('mbcs',)
_encodingSwap = {
    # The encoding detector reports back some encodings that
    # are subsets of others.  Use the better encoding when
    # given the option
    # 'reported encoding':'actual encoding to use',
    'GB2312': 'gbk',        # Simplified Chinese
    'SHIFT_JIS': 'cp932',   # Japanese
    'windows-1252': 'cp1252',
    'windows-1251': 'cp1251',
    'utf-8': 'utf8',
}

# Preferred encoding to use when decoding/encoding strings in plugin files
# None = auto
# setting it tries the specified encoding first
pluginEncoding = None

# Encodings that we can't use because Python doesn't even support them
_blocked_encodings = {'EUC-TW'}

def getbestencoding(bitstream):
    """Tries to detect the encoding a bitstream was saved in.  Uses Mozilla's
       detection library to find the best match (heuristics)"""
    if not bitstream:
        # Default to UTF-8 if the stream we're given is empty and hence no
        # inference can be made (chardet returns None, which breaks when passed
        # to decode())
        return 'utf8', 1.0
    # If we're fed a really big stream, go through it 16 KB at a time so as to
    # not time out (really only here so we don't freeze on boot when we get
    # malformed data fed in, no bytestring we pass in under normal
    # circumstances is *this* large)
    if len(bitstream) > 16384:
        bitstream_view = io.BytesIO(bitstream)
        result = result_sentinel = {
            'encoding': None,
            'confidence': 0.0,
            'language': None,
        }
        while block := bitstream_view.read(16384):
            result = chardet.detect(block)
            # If we got a useful result out of chardet here, we're done and can
            # return it
            if result != result_sentinel:
                break
    else:
        result = chardet.detect(bitstream)
    encoding_, confidence = result['encoding'], result['confidence']
    encoding_ = _encodingSwap.get(encoding_,encoding_)
    return encoding_, confidence

def decoder(byte_str, encoding=None, avoidEncodings=()) -> str:
    """Decode a byte string to unicode, using heuristics on encoding."""
    if isinstance(byte_str, str) or byte_str is None: return byte_str
    # Try the user specified encoding first
    if encoding:
        # TODO(ut) monkey patch
        if encoding == 'cp65001':
            encoding = 'utf-8'
        try: return str(byte_str, encoding)
        except UnicodeDecodeError: pass
    # Try to detect the encoding next
    encoding, confidence = getbestencoding(byte_str)
    if encoding and confidence >= 0.55 and (
            encoding not in avoidEncodings or confidence == 1.0) and (
            encoding not in _blocked_encodings):
        try: return str(byte_str, encoding)
        except UnicodeDecodeError: pass
    # If even that fails, fall back to the old method, trial and error
    for encoding in encodingOrder:
        try: return str(byte_str, encoding)
        except UnicodeDecodeError: pass
    raise UnicodeError(f'{byte_str=} could not be decoded using any method')

def encoder(text_str, encodings=encodingOrder, firstEncoding=None,
            returnEncoding=False):
    """Encode unicode string to byte string, using heuristics on encoding."""
    if isinstance(text_str, bytes) or text_str is None:
        if returnEncoding: return text_str, None
        else: return text_str
    # Try user specified encoding
    if firstEncoding:
        try:
            text_str = text_str.encode(firstEncoding)
            if returnEncoding: return text_str, firstEncoding
            else: return text_str
        except UnicodeEncodeError:
            pass
    goodEncoding = None
    # Try the list of encodings in order
    for encoding in encodings:
        try:
            test_encoded = text_str.encode(encoding)
            detectedEncoding = getbestencoding(test_encoded)
            if detectedEncoding[0] == encoding:
                # This encoding also happens to be detected
                # By the encoding detector as the same thing,
                # which means use it!
                if returnEncoding: return test_encoded, encoding
                else: return test_encoded
            # The encoding detector didn't detect it, but
            # it works, so save it for later
            if not goodEncoding: goodEncoding = (test_encoded, encoding)
        except UnicodeEncodeError:
            pass
    # Non of the encodings also where detectable via the
    # detector, so use the first one that encoded without error
    if goodEncoding:
        if returnEncoding: return goodEncoding
        else: return goodEncoding[0]
    raise UnicodeError(f'{text_str=!r} could not be encoded using any of the '
                       f'following encodings: {encodings}')

def encode_complex_string(string_val: str, max_size: int | None = None,
        min_size: int | None = None,
        preferred_encoding: str | None = None) -> bytes:
    """Handles encoding of a string that must satisfy certain conditions. Any
    of the keyword arguments may be omitted, in which case they will simply not
    apply.

    :param string_val: The unicode string to encode.
    :param max_size: The maximum size (in bytes) of the encoded string. If the
        result of encoding string_val is longer than this, it will be
        truncated.
    :param min_size: The minimum size (in bytes) of the encoded string. If the
        result of encoding string_val is shorter than this, it will be
        right-padded with null bytes.
    :param preferred_encoding: The encoding to try first. Defaults to
        paths.pluginEncoding.
    :return: The encoded string."""
    preferred_encoding = preferred_encoding or pluginEncoding
    bytes_val = encoder(to_win_newlines(string_val.rstrip()),
        firstEncoding=preferred_encoding)
    if max_size is not None:
        bytes_val = bytes_val[:max_size]
    if min_size is not None and (num_nulls := min_size - len(bytes_val)) > 0:
        bytes_val += b'\x00' * num_nulls
    return bytes_val

def to_win_newlines(s, *, __reUnixNewLine=re.compile(r'(?<!\r)\n', re.U)):
    """Converts LF (Unix) newlines to CR-LF (Windows) newlines."""
    return __reUnixNewLine.sub('\r\n', s)

# FName - case-insensitive data store keys  -----------------------------------
# Still 2x faster on 3.12 - PY3.13: retest?
class fast_cached_property:
    """Similar to functools.cached_property, but ~2x faster because it lacks
    that decorator's runtime error checking."""
    def __init__(self, wrapped_func):
        self._wrapped_func = wrapped_func
        self._wrapped_attr = None # set later

    def __set_name__(self, owner_, name):
        self._wrapped_attr = name

    def __get__(self, instance, owner_=None):
        try:
            wrapped_val = instance.__dict__[self._wrapped_attr]
        except KeyError:
            wrapped_val = self._wrapped_func(instance)
            instance.__dict__[self._wrapped_attr] = wrapped_val
        return wrapped_val

class FName(str):
    """Class modeling the case insensitive key in data stores, usually a
    filename. It only accepts an instance of type str in its constructor.
    FName is-a str as it is being used mostly as a plain str instance, apart
    from comparisons. It compares case insensitive with both FName and str
    which has a catch: classes that compare with str will compare with FName,
    while FName won't compare with those. Special code was added to paths.Path
    for that purpose, but there is no way to make this work with types in the
    wild. Note:
      - currently we triple storage for each string (self, cache key and
      fn_body). Apart from bsas code fn_body appears rarely
      - we added no other special methods like __add__ or slice operations
      to return FName - too much magic
      - pickling: eventually we want to pickle strings as string type and
      convert to internal format on load. Reason: backwards and forward
      compatibility. Of course on unpickling we must ensure __new__ is called.
      - __slots__ is not an option for variable length builtin overrides,
      keep an eye for that.
    """
    _filenames_cache: dict[str, FName] = {}
    _hash: int # Lazily cached since it's needed so often

    def __new__(cls, unicode_str: None | FName | str, *args,
                __cache=_filenames_cache, **kwargs):
        if type(unicode_str) is FName or unicode_str is None:
            return unicode_str
        try:
            return __cache[unicode_str]
        except KeyError:
            if type(unicode_str) is not str:
                raise ValueError(f'{unicode_str!r} type is '
                                 f'{type(unicode_str)} - a str is required')
            return __cache.setdefault(unicode_str, super().__new__(
                cls, unicode_str, *args, **kwargs))

    @fast_cached_property
    def _lower(self): return super().lower()

    def lower(self): return self._lower

    @fast_cached_property
    def fn_ext(self):
        return FName('' if (dot := self.rfind('.')) == -1 else self[dot:])

    @fast_cached_property
    def fn_body(self):
        return FName(self[:-len(self.fn_ext)]) if self.fn_ext else self

    def unghost(self):
        return self.fn_body if self.fn_ext == '.ghost' else self

    def __reduce__(self): # convert to a plain string on saving
        return str, (str(self),) # str is needed else infinite recursion

    def __deepcopy__(self, memodict={}):
        return self # immutable

    def __copy__(self):
        return self # immutable

    #--Hash/Compare
    def __hash__(self):
        try:
            return self._hash
        except AttributeError:
            self._hash = hash(self._lower)
            return self._hash
    def __eq__(self, other):
        try:
            return self._lower == other._lower # (self is other) or self...
        except AttributeError:
            # this will blow if other is not a str even if it defines lower
            return other is not None and self._lower == str.lower(other)
    def __ne__(self, other):
        try:
            return self._lower != other._lower
        except AttributeError:
            return other is None or self._lower != str.lower(other)
    def __lt__(self, other):
        try:
            return self._lower < other._lower
        except AttributeError:
            return self._lower < str.lower(other)
    def __ge__(self, other):
        try:
            return self._lower >= other._lower
        except AttributeError:
            return self._lower >= str.lower(other)
    def __gt__(self, other):
        try:
            return self._lower > other._lower
        except AttributeError:
            return self._lower > str.lower(other)
    def __le__(self, other):
        try:
            return self._lower <= other._lower
        except AttributeError:
            return self._lower <= str.lower(other)
    #--repr
    def __repr__(self):
        return f'{type(self).__name__}({super().__repr__()})'

# Paths -----------------------------------------------------------------------
#------------------------------------------------------------------------------
_gpaths: dict[str | os.PathLike[str], Path] = {}

@overload
def GPath(str_or_uni: None) -> None: ...
@overload
def GPath(str_or_uni: str | os.PathLike[str]) -> Path: ...
def GPath(str_or_uni: str | os.PathLike[str] | None) -> Path | None:
    """Path factory and cache."""
    if isinstance(str_or_uni, Path) or str_or_uni is None: return str_or_uni
    if not str_or_uni: return empty_path # needed, os.path.normpath('') = '.'!
    if str_or_uni in _gpaths: return _gpaths[str_or_uni]
    return _gpaths.setdefault(str_or_uni, Path(os.path.normpath(str_or_uni)))

def GPath_no_norm(str_or_uni: str) -> Path:
    """Alternative to GPath that does not call normpath. It is up to the caller
    to ensure that the precondition name == os.path.normpath(name) holds for
    all values passed into this method. Only str instances accepted!"""
    if str_or_uni in _gpaths: return _gpaths[str_or_uni]
    return _gpaths.setdefault(str_or_uni, Path(str_or_uni))

def GPathPurge():
    """Cleans out the _gpaths dictionary of any unused paths.Path objects.
       We cannot use a weakref.WeakValueDictionary in this case for 2 reasons:
        1) paths.Path, due to its class structure, cannot be made into weak
           references
        2) the objects would be deleted as soon as the last reference goes
           out of scope (not the behavior we want).  We want the object to
           stay alive as long as we will possibly be needing it, IE: as long
           as we're still on the same tab.
       So instead, we'll manually call our flushing function a few times:
        1) When switching tabs
        2) Prior to building a bashed patch
        3) Prior to saving settings files
    """
    for key in list(_gpaths):
        # Using list() allows us to modify the dictionary while iterating
        if sys.getrefcount(_gpaths[key]) == 2:
            # 1 for the reference in the _gpaths dictionary,
            # 1 for the temp reference passed to sys.getrefcount
            # meanin the object is not reference anywhere else
            del _gpaths[key]

#------------------------------------------------------------------------------
_conv_seps = None
class Path(os.PathLike):
    """Paths are immutable objects that represent file directory paths.
     May be just a directory, filename or full path."""

    #--Class Vars/Methods -------------------------------------------
    sys_fs_enc = sys.getfilesystemencoding() or 'mbcs'
    invalid_chars_re = re.compile(r'(.*)([/\\:*?"<>|]+)(.*)', re.I) # \\ needed

    @staticmethod
    def getNorm(str_or_path: str | Path) -> str:
        """Return the normpath for specified basename/Path object."""
        if isinstance(str_or_path, Path): return str_or_path._s
        elif not str_or_path: return ''
        return os.path.normpath(str_or_path)

    @staticmethod
    def getcwd():
        return GPath_no_norm(os.getcwd())

    @staticmethod
    def has_invalid_chars(path_str):
        ma_invalid_chars = Path.invalid_chars_re.match(path_str)
        if not ma_invalid_chars: return None
        return ma_invalid_chars.groups()[1]

    #--Instance stuff --------------------------------------------------
    #--Slots: _s is normalized path. All other slots are just pre-calced
    #  variations of it.
    __slots__ = ('_s', '_cs', '_sroot', '_shead', '_stail', '_ext',
                 '_cext', '_sbody', '_hash')
    # Since these are made on-the-fly, most type-checkers / IDEs will not
    # be able to infer the correct return type from .s, .cs, etc without these
    # hints.
    _cs: str
    _sroot: str
    _shead: str
    _stail: str
    _ext: str
    _cext: str
    _sbody: str
    _hash: int

    def __init__(self, norm_str: str):
        """Initialize with unicode - call only in GPath."""
        self._s = norm_str # path must be normalized
        self._cs = norm_str.lower()

    def __getstate__(self):
        """Used by pickler. _cs is redundant,so don't include."""
        return self._s

    def __setstate__(self, norm):
        """Used by unpickler. Reconstruct _cs."""
        # Older pickle files stored filename in bytes, not unicode
        norm = decoder(norm)  # decoder will check for unicode
        global _conv_seps
        try:
            self._s = _conv_seps(norm)
            self._cs = _conv_seps(norm.lower())
        except TypeError:
            from .env import convert_separators
            _conv_seps = convert_separators
            self._s = _conv_seps(norm)
            self._cs = _conv_seps(norm.lower())

    def __len__(self):
        return len(self._s)

    def __repr__(self):
        return f'paths.Path({self._s!r})'

    def __str__(self):
        return self._s

    def __fspath__(self):
        return self._s

    #--Properties--------------------------------------------------------
    #--String/unicode versions.
    @property
    def s(self):
        """Returns this path as a string."""
        return self._s
    @property
    def cs(self):
        """Returns this path as a string in lowercase."""
        return self._cs
    @property
    def sroot(self):
        """For alpha/beta.gamma returns alpha/beta as a string."""
        try:
            return self._sroot
        except AttributeError:
            self._sroot, self._ext = os.path.splitext(self._s)
            return self._sroot
    @property
    def shead(self):
        """For alpha/beta.gamma, returns alpha as a string."""
        try:
            return self._shead
        except AttributeError:
            self._shead, self._stail = os.path.split(self._s)
            return self._shead
    @property
    def stail(self):
        """For alpha/beta.gamma, returns beta.gamma as a string."""
        try:
            return self._stail
        except AttributeError:
            self._shead, self._stail = os.path.split(self._s)
            return self._stail
    @property
    def sbody(self):
        """For alpha/beta.gamma returns beta as a string."""
        try:
            return self._sbody
        except AttributeError:
            self._sbody = os.path.basename(self.sroot)
            return self._sbody

    #--Head, tail
    @property
    def headTail(self):
        """For alpha/beta.gamma, returns (alpha, beta.gamma)"""
        return GPath(self.shead), GPath(self.stail)
    @property
    def head(self):
        """For alpha/beta.gamma, returns alpha."""
        return GPath(self.shead)
    @property
    def tail(self):
        """For alpha/beta.gamma, returns beta.gamma."""
        return GPath_no_norm(self.stail)
    @property
    def body(self):
        """For alpha/beta.gamma, returns beta."""
        return GPath_no_norm(self.sbody)

    #--Root, ext
    @property
    def root(self):
        """For alpha/beta.gamma, returns alpha/beta."""
        return GPath(self.sroot)
    @property
    def ext(self):
        """For alpha/beta.gamma, returns .gamma as a string (including leading
        period, e.g. '.txt')."""
        try:
            return self._ext
        except AttributeError:
            self._sroot, self._ext = os.path.splitext(self._s)
            return self._ext
    @property
    def cext(self):
        """For alpha/beta.gamma, returns .gamma as a lowercase string (e.g.
        foo.TxT becomes '.txt')."""
        try:
            return self._cext
        except AttributeError:
            self._cext = self.ext.lower()
            return self._cext

    def replace_with_temp(self, temp_path: str | os.PathLike):
        """Replace this file with a temporary version created via TempFile or
        new_temp_file, optionally making a backup of this file first. Note that
        this *does not work for directories!* It is only intended for files.

        This also does not remove the temporary file from the internal caches
        so as to work with TempFile."""
        try:
            shutil.move(temp_path, self._s)
        except PermissionError:
            self.clearRO()
            shutil.move(temp_path, self._s)
        # Do *not* call cleanup_temp_file here! This method needs to work with
        # TempFile, which will already call cleanup_temp_file for us

    @property
    def backup(self):
        """Returns a copy of this path with .bak appended to the end."""
        return self + '.bak' # Path.__add__ !

    @property
    def ghost(self):
        """Returns a copy of this path with .ghost appended to the end."""
        return self + '.ghost' # Path.__add__ !

    #--size, atime
    @property
    def psize(self):
        """Size of file or directory."""
        if self.is_dir():
            join = os.path.join
            op_size = os.path.getsize
            try:
                return sum(sum(op_size(join(x, f)) for f in files)
                           for x, _y, files in os.walk(self._s))
            except ValueError:
                return 0
        else:
            return os.path.getsize(self._s)

    @property
    def atime(self):
        return os.path.getatime(self._s)

    #--Mtime
    def _getmtime(self):
        """Return mtime for path."""
        return os.path.getmtime(self._s)
    def _setmtime(self, new_time):
        os.utime(self._s, (self.atime, new_time))
    mtime = property(_getmtime, _setmtime, doc='Time file was last modified.')

    def size_mtime(self):
        lstat = os.lstat(self._s)
        return lstat.st_size, lstat.st_mtime

    def size_mtime_ctime(self):
        lstat = os.lstat(self._s)
        return lstat.st_size, lstat.st_mtime, lstat.st_ctime

    @property
    def stat(self):
        """File stats"""
        return os.stat(self._s)

    #--crc
    @property
    def crc(self):
        """Calculates and returns crc value for self."""
        crc = 0
        with self.open('rb') as ins:
            while block := ins.read(2097152): # 2MB at a time
                crc = crc32(block, crc)
        return crc

    #--Path stuff -------------------------------------------------------
    #--New Paths, subpaths
    def __add__(self,other):
        # you can't add to None: AttributeError - that's good
        return GPath(self._s + (other if isinstance(other, str) else other.s))
    def join(*args: str | os.PathLike[str]) -> Path:
        # join(.., None, ..) drops the None - getNorm returns '' for it
        return GPath(os.path.join(*map(Path.getNorm, args)))

    def ilist(self) -> Iterator[FName] | list[FName]:
        """For directory: Return list of files - bit weird this returns
        FName but let's say Path and FName are friend classes."""
        try:
            return map(FName, os.listdir(self._s))
        except FileNotFoundError:
            return []

    def walk(self, topdown=True, onerror=None, *, relative=False):
        """Like os.walk."""
        if relative:
            start = len(self._s) + 1 # + 1 for the os.sep
            for root_dir,dirs,files in os.walk(self._s, topdown, onerror):
                yield (GPath(root_dir[start:]), [*map(GPath_no_norm, dirs)],
                       [*map(GPath_no_norm, files)])
        else:
            for root_dir,dirs,files in os.walk(self._s, topdown, onerror):
                yield (GPath(root_dir), ##: leaves the leading path separator?
                    [*map(GPath_no_norm, dirs)], [*map(GPath_no_norm, files)])

    def relpath(self, path): # only accept Path
        return GPath(os.path.relpath(self._s, path.s))

    def drive(self):
        """Returns the drive part of the path string."""
        return GPath(os.path.splitdrive(self._s)[0])

    #--File system info
    def exists(self):
        return os.path.exists(self._s)
    def is_dir(self):
        return os.path.isdir(self._s)
    def is_file(self):
        return os.path.isfile(self._s)
    def is_absolute(self):
        return os.path.isabs(self._s)

    #--File system manipulation
    @staticmethod
    def _onerror(func,path,exc_info):
        """shutil error handler: remove RO flag"""
        if not os.access(path,os.W_OK):
            os.chmod(path,stat.S_IWUSR|stat.S_IWOTH)
            func(path)
        else:
            raise

    def clearRO(self): ##: we need an (env) decorator for this one
        """Clears RO flag on self"""
        if not self.is_dir():
            os.chmod(self._s,stat.S_IWUSR|stat.S_IWOTH)
        else:
            clearReadOnly(self)

    def open(self, *args, **kwdargs): # use regular open() where possible
        try:
            return open(self._s, *args, **kwdargs)
        except FileNotFoundError:
            # We rarely need to do this, so avoid the stat call from
            # os.path.exists unless it's unavoidable
            if self.shead and not os.path.exists(self.shead):
                os.makedirs(self.shead)
                return open(self._s, *args, **kwdargs)
            raise

    def open_bom(self, mode='r', **kwargs):
        if mode == 'w':
            return self.open(mode, encoding='utf-8-sig', **kwargs)
        with self.open('rb') as ins:
            contents = ins.read()
        # WB versions before 309 wrote a BOM into some files - drop it
        if contents.startswith(b'\xef\xbb\xbf'):
            contents = contents[3:]
        return io.StringIO(contents.decode('utf-8'))

    def makedirs(self):
        os.makedirs(self._s, exist_ok=True)

    def remove(self):
        try:
            os.remove(self._s)
        except FileNotFoundError:
            pass # does not exist
        except OSError:
            self.clearRO()
            os.remove(self._s)
    def removedirs(self, raise_error=True):
        try:
            os.removedirs(self._s)
        except FileNotFoundError:
            pass # does not exist
        except OSError:
            try:
                self.clearRO()
                os.removedirs(self._s)
            except OSError:
                if raise_error: raise

    def rmtree(self,safety='PART OF DIRECTORY NAME'):
        """Removes directory tree. As a safety factor, a part of the directory name must be supplied."""
        if self.is_dir() and safety and safety.lower() in self._cs:
            shutil.rmtree(self._s,onerror=Path._onerror)

    #--start, move, copy
    def start(self, exe_cli=None):
        """Starts file as if it had been doubleclicked in file explorer."""
        if self.cext == '.exe':
            if not exe_cli:
                subprocess.Popen([self._s], close_fds=True)
            else:
                subprocess.Popen(exe_cli, executable=self._s, close_fds=True)
        else:
            if sys.platform == 'darwin':
                webbrowser.open(f'file://{self._s}')
            elif platform.system() == 'Windows':
                os.startfile(self._s)
            else: ##: TTT linux - WIP move this switch to env launch_file
                subprocess.call(['xdg-open', f'{self._s}'])
    def copyTo(self, dest_path, set_time=None):
        """Copy self to dest_path make dirs if necessary and preserve ftime."""
        dest_path = GPath(dest_path)
        if self.is_dir():
            ##: Does not preserve mtimes - is that a problem?
            shutil.copytree(self._s, dest_path._s,
                copy_function=copy_or_reflink2)
            return
        try:
            _copy_or_reflink(self._s, dest_path._s)
            dest_path.mtime = set_time or self.mtime
        except FileNotFoundError:
            if not (dest_par := dest_path.shead) or os.path.exists(dest_par):
                raise
            os.makedirs(dest_par)
            self.copyTo(dest_path, set_time)
    def moveTo(self, destName, *, check_exist=True):
        if check_exist and not self.exists():
            raise exception.StateError(f'{self._s} cannot be moved because it '
                                       f'does not exist.')
        destPath = GPath(destName)
        if destPath._cs == self._cs: return
        if destPath.exists(): ##: needed for dirs? (files will just replace)
            destPath.remove()
        try:
            shutil.move(self._s,destPath._s)
        except FileNotFoundError:
            if not (dest_par := destPath.shead) or os.path.exists(dest_par):
                raise
            os.makedirs(dest_par)
            shutil.move(self._s,destPath._s)
        except OSError:
            self.clearRO()
            shutil.move(self._s,destPath._s)

    #--Hash/Compare, based on the _cs attribute so case insensitive. NB: Paths
    # directly compare to str|Path|None and will blow for anything else
    def __hash__(self):
        try:
            return self._hash
        except AttributeError:
            self._hash = hash(self._cs)
            return self._hash
    def __eq__(self, other):
        try:
            return self._cs == other._cs
        except AttributeError:
            # Only compare with unicode or None - will blow on other types -
            # similar code in rest of the methods below
            if (typ := type(other)) is str:
                other = os.path.normpath(other).lower() if other else other
            elif other is not None:
                raise TypeError(
                    f'Comparing Path with {typ} not supported: {other!r}')
        return self._cs == other
    def __ne__(self, other):
        try:
            return self._cs != other._cs
        except AttributeError:
            if (typ := type(other)) is str:
                other = os.path.normpath(other).lower() if other else other
            elif other is not None:
                raise TypeError(
                    f'Comparing Path with {typ} not supported: {other!r}')
        return self._cs != other
    def __lt__(self, other):
        try:
            return self._cs < other._cs
        except AttributeError:
            if (typ := type(other)) is str:
                other = os.path.normpath(other).lower() if other else other
            else: raise TypeError(f'Comparing Path with {typ} not supported: '
                                  f'{other!r}')
        return self._cs < other
    def __ge__(self, other):
        try:
            return self._cs >= other._cs
        except AttributeError:
            if (typ := type(other)) is str:
                other = os.path.normpath(other).lower() if other else other
            else: raise TypeError(f'Comparing Path with {typ} not supported: '
                                  f'{other!r}')
        return self._cs >= other
    def __gt__(self, other):
        try:
            return self._cs > other._cs
        except AttributeError:
            if (typ := type(other)) is str:
                other = os.path.normpath(other).lower() if other else other
            else: raise TypeError(f'Comparing Path with {typ} not supported: '
                                  f'{other!r}')
        return self._cs > other
    def __le__(self, other):
        try:
            return self._cs <= other._cs
        except AttributeError:
            if (typ := type(other)) is str:
                other = os.path.normpath(other).lower() if other else other
            else: raise TypeError(f'Comparing Path with {typ} not supported: '
                                  f'{other!r}')
        return self._cs <= other

    # avoid setstate/getstate round trip
    def __deepcopy__(self, memodict={}):
        return self # immutable

    def __copy__(self):
        return self # immutable

Path.__module__ = 'bash.bolt' #734: backwards compat, Path used to be in bolt

undefinedPath = GPath(r'C:\not\a\valid\path.exe')
empty_path = GPath_no_norm('') # evaluates to False in boolean expressions

def clearReadOnly(dirPath):
    """Recursively (/S) clear ReadOnly flag if set - include folders (/D)."""
    if os_name == 'nt':
        cmd = fr'attrib -R "{dirPath}\*" /S /D'
        subprocess.call(cmd, startupinfo=startupinfo)
        return
    # elif platform.system() == 'Darwin':
    #     cmd = f'chflags -R nouchg {dirPath}'
    else: # https://stackoverflow.com/a/36285142/281545 - last & needed on mac
        cmds = (
            fr'find "{dirPath}" -not -executable -exec chmod a=rw {{}} \; &',
            fr'find "{dirPath}" -executable -exec chmod a=rwx {{}} \; &')
    for cmd in cmds: os.system(cmd) # returns 0 with the final &, 256 otherwise

def popen_common(popen_cmd, **kwargs):
    """Wrapper around subprocess.Popen with commonly needed parameters."""
    return subprocess.Popen(popen_cmd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            startupinfo=startupinfo, **kwargs)

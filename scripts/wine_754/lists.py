"""Issue 754 under Wine: do the list controls keep pixels of rows they no
longer show? lists.py MOPY WX_DIR LABEL OUT_DIR

Runs under the Windows Python of Wine. For a plain wx.ListCtrl, our ListCtrl
and our _DragListCtrl (the Masters lists) of the Mopy given, each in its own
notebook: fill 14 rows with an icon, refill with 2 - one with another icon,
one with none - then show a page full of rows and the list again. Counts the
pixels below the last row far from the background of the list, and those of
the refilled list far from the ones of the list shown again."""
import builtins
import ctypes
import os
import sys
import traceback

mopy, wx_dir, label, out_dir = sys.argv[1:5]
sys.path[:0] = [os.path.abspath(wx_dir), os.path.abspath(mopy)]
os.makedirs(out_dir, exist_ok=True)
builtins._ = lambda s: s
import wx

app = wx.App()
try:
    from bash import env
    from bash.gui.list_ctrl import ListCtrl, _DragListCtrl
except Exception:
    traceback.print_exc()
    os._exit(2)

def log(*a): print(label, '|', *a, flush=True)
try:
    comctl32 = wx.App.GetComCtl32Version()
except Exception as e:
    comctl32 = repr(e)
log('wx', wx.VERSION_STRING, '| on Wine', env.on_wine(), '| comctl32 for wx',
    comctl32)

def double_buffered(lc):
    if sys.platform != 'win32': return None
    send = ctypes.windll.user32.SendMessageW
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
                     ctypes.c_ssize_t]
    send.restype = ctypes.c_ssize_t
    # LVM_GETEXTENDEDLISTVIEWSTYLE, LVS_EX_DOUBLEBUFFER
    return bool(send(lc.GetHandle(), 0x1037, 0, 0) & 0x10000)

def icon(colour, full):
    """A full square, or a dot on a transparent ground."""
    bmp = wx.Bitmap(16, 16)
    dc = wx.MemoryDC(bmp)
    dc.SetBackground(wx.Brush(wx.Colour(255, 0, 255)))
    dc.Clear()
    dc.SetPen(wx.TRANSPARENT_PEN)
    dc.SetBrush(wx.Brush(colour))
    if full: dc.DrawRectangle(0, 0, 16, 16)
    else: dc.DrawCircle(8, 8, 3)
    dc.SelectObject(wx.NullBitmap)
    bmp.SetMask(wx.Mask(bmp, wx.Colour(255, 0, 255)))
    return bmp

frame = wx.Frame(None, title=label, pos=(10, 10), size=(1060, 460))
panel = wx.Panel(frame)
sizer = wx.BoxSizer(wx.HORIZONTAL)
focus = wx.Button(panel, label='Focus') # keeps the focus off the lists
sizer.Add(focus, 0, wx.ALL, 6)
kinds = {'wx.ListCtrl': lambda p: wx.ListCtrl(p, style=wx.LC_REPORT),
         'ListCtrl': lambda p: ListCtrl(p, style=wx.LC_REPORT),
         '_DragListCtrl': lambda p: _DragListCtrl(p, lambda: False,
                                                  style=wx.LC_REPORT)}
tests = {}
for kind, make in kinds.items():
    nb = wx.Notebook(panel)
    full = wx.ListCtrl(nb, style=wx.LC_REPORT) # another tab, full of rows
    test = make(nb)
    images = wx.ImageList(16, 16)
    images.Add(icon(wx.RED, True))
    images.Add(icon(wx.Colour(0, 160, 0), False))
    test.AssignImageList(images, wx.IMAGE_LIST_SMALL)
    for lc in (full, test):
        lc.InsertColumn(0, 'File', width=200)
        lc.InsertColumn(1, 'Index', width=60)
    for i in range(14):
        full.InsertItem(i, f'Row {i:02d} of another tab, a long name.esp')
    nb.AddPage(full, 'Full')
    nb.AddPage(test, 'Test')
    nb.SetSelection(1)
    sizer.Add(nb, 1, wx.EXPAND | wx.ALL, 6)
    tests[kind] = nb, test
panel.SetSizer(sizer)
frame.Show()
focus.SetFocus()
log('background style, double buffered', {
    k: (t.GetBackgroundStyle(), double_buffered(t))
    for k, (_nb, t) in tests.items()})

FIRST = [(f'First master {i:02d}, a long name.esp', 0) for i in range(14)]
SECOND = [('Second master 00, a long name.esp', 1),
          ('Second master 01, a long name.esp', -1)]
def fill(rows):
    focus.SetFocus()
    for _nb, lc in tests.values():
        lc.DeleteAllItems()
        for i, (text, image) in enumerate(rows):
            lc.InsertItem(i, text, image)
            lc.SetItem(i, 1, f'{i:02X}')

def select(page):
    for nb, _lc in tests.values():
        nb.SetSelection(page)
    focus.SetFocus()

def grab(lc):
    """The client area of the list as on screen: width, height, RGB bytes."""
    x, y = lc.ClientToScreen((0, 0))
    w, h = lc.GetClientSize()
    bmp = wx.Bitmap(w, h)
    mem = wx.MemoryDC(bmp)
    mem.Blit(0, 0, w, h, wx.ScreenDC(), x, y)
    mem.SelectObject(wx.NullBitmap)
    return w, h, bytes(bmp.ConvertToImage().GetData())

def far(p, q): return max(abs(a - b) for a, b in zip(p, q)) > 64
def at(data, w, i, j):
    k = 3 * (j * w + i)
    return data[k:k + 3]

def stale_below(lc, shot):
    """Pixels below the last row far from the list background."""
    w, h, data = shot
    last = wx.ListCtrl.GetItemRect(lc, lc.GetItemCount() - 1)
    bg = bytes(lc.GetBackgroundColour().Get(includeAlpha=False))
    return sum(far(at(data, w, i, j), bg)
               for j in range(last.GetBottom() + 3, h) for i in range(0, w, 2))

def differ(shot, other):
    """Pixels far from the ones of the other shot, rows included."""
    (w, h, data), (w2, h2, data2) = shot, other
    return sum(far(at(data, w, i, j), at(data2, w2, i, j))
               for j in range(min(h, h2)) for i in range(0, min(w, w2), 2))

def save(name):
    x, y = frame.GetPosition()
    w, h = frame.GetSize()
    bmp = wx.Bitmap(w, h)
    mem = wx.MemoryDC(bmp)
    mem.Blit(0, 0, w, h, wx.ScreenDC(), x, y)
    mem.SelectObject(wx.NullBitmap)
    png = f'{label} {name}.png'.replace(' ', '_')
    bmp.SaveFile(os.path.join(out_dir, png), wx.BITMAP_TYPE_PNG)

shots = {k: {} for k in tests}
results = {k: [] for k in tests}
def measure(what):
    try:
        save(what)
        for kind, (_nb, lc) in tests.items():
            shots[kind][what] = shot = grab(lc)
            results[kind].append(f'{what}: {stale_below(lc, shot)} below')
    except Exception:
        traceback.print_exc()

def report():
    try:
        for kind, res in results.items():
            refilled = shots[kind]['refilled']
            again = shots[kind]['tab shown again']
            res.append(f'refilled vs shown again: {differ(refilled, again)}')
    except Exception:
        traceback.print_exc()
    for kind, res in results.items():
        log(f'{kind:14}', ' | '.join(res))
    sys.stdout.flush()
    os._exit(0)

steps = [(800, fill, FIRST), (1800, fill, SECOND), (3000, measure, 'refilled'),
         (3400, select, 0), (4400, select, 1),
         (5600, measure, 'tab shown again'), (6000, report)]
for ms, func, *args in steps:
    wx.CallLater(ms, func, *args)
wx.CallLater(60000, lambda: (log('TIMEOUT'), os._exit(3)))
app.MainLoop()

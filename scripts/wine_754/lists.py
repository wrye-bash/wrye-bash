"""Issue 754 under Wine: do the list controls leave stale rows below their
last row? lists.py MOPY WX_DIR LABEL OUT_DIR

Runs under the Windows Python of Wine. For a plain wx.ListCtrl, our ListCtrl
and our _DragListCtrl (the Masters lists) of the Mopy given, each in its own
notebook: fill 14 rows, refill with 2 - then show a page full of rows and
the list again. Each time it counts the pixels below the last row that are
far from the background of the list - text left there."""
import builtins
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
log('wx', wx.VERSION_STRING, '| on Wine', env.on_wine())

frame = wx.Frame(None, title=label, pos=(10, 10), size=(1000, 460))
panel = wx.Panel(frame)
sizer = wx.BoxSizer(wx.HORIZONTAL)
kinds = {'wx.ListCtrl': lambda p: wx.ListCtrl(p, style=wx.LC_REPORT),
         'ListCtrl': lambda p: ListCtrl(p, style=wx.LC_REPORT),
         '_DragListCtrl': lambda p: _DragListCtrl(p, lambda: False,
                                                  style=wx.LC_REPORT)}
tests = {}
for kind, make in kinds.items():
    nb = wx.Notebook(panel)
    full = wx.ListCtrl(nb, style=wx.LC_REPORT) # another tab, full of rows
    test = make(nb)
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
log('background styles', {k: t.GetBackgroundStyle()
                          for k, (_nb, t) in tests.items()})

def fill(n, tag):
    for _nb, lc in tests.values():
        lc.DeleteAllItems()
        for i in range(n):
            lc.InsertItem(i, f'{tag} master {i:02d} with a long name.esp')
            lc.SetItem(i, 1, f'{i:02X}')

def select(page):
    for nb, _lc in tests.values():
        nb.SetSelection(page)

def stale_pixels(lc):
    """Pixels below the last row far from the list background."""
    x, y = lc.ClientToScreen((0, 0))
    w, h = lc.GetClientSize()
    bmp = wx.Bitmap(w, h)
    mem = wx.MemoryDC(bmp)
    mem.Blit(0, 0, w, h, wx.ScreenDC(), x, y)
    mem.SelectObject(wx.NullBitmap)
    img = bmp.ConvertToImage()
    last = wx.ListCtrl.GetItemRect(lc, lc.GetItemCount() - 1)
    bg = lc.GetBackgroundColour().Get(includeAlpha=False)
    def far(i, j):
        rgb = img.GetRed(i, j), img.GetGreen(i, j), img.GetBlue(i, j)
        return max(abs(c - b) for c, b in zip(rgb, bg)) > 64
    return sum(far(i, j) for j in range(last.GetBottom() + 3, h)
               for i in range(0, w, 2))

def shot(name):
    x, y = frame.GetPosition()
    w, h = frame.GetSize()
    bmp = wx.Bitmap(w, h)
    mem = wx.MemoryDC(bmp)
    mem.Blit(0, 0, w, h, wx.ScreenDC(), x, y)
    mem.SelectObject(wx.NullBitmap)
    png = f'{label} {name}.png'.replace(' ', '_')
    bmp.SaveFile(os.path.join(out_dir, png), wx.BITMAP_TYPE_PNG)

results = {k: {} for k in tests}
def measure(what):
    try:
        shot(what)
        for kind, (_nb, lc) in tests.items():
            results[kind][what] = stale_pixels(lc)
    except Exception:
        traceback.print_exc()

def report():
    for kind, res in results.items():
        log(f'{kind:14}', ' | '.join(f'{w}: {n} stale pixels'
                                     for w, n in res.items()))
    sys.stdout.flush()
    os._exit(0)

steps = [(800, fill, 14, 'First'), (1800, fill, 2, 'Second'),
         (3000, measure, 'refilled'), (3400, select, 0), (4400, select, 1),
         (5600, measure, 'tab shown again'), (6000, report)]
for ms, func, *args in steps:
    wx.CallLater(ms, func, *args)
wx.CallLater(60000, lambda: (log('TIMEOUT'), os._exit(3)))
app.MainLoop()

"""Button.show_uac_shield: wx reports the shield as set (on Windows) and the button still clicks."""
import sys, os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import *
host = wx.Frame(None, size=(300, 120)); clicks = []
btn = gui.OkButton(host, btn_label='Build Patch', on_click=lambda: clicks.append(1))
host.Show(); pump(5)
if not hasattr(btn, 'show_uac_shield'):
    print('no show_uac_shield on this tree')
else:
    size0 = tuple(btn._native_widget.GetBestSize())
    btn.show_uac_shield(True); pump(3)
    on = btn._native_widget.GetAuthNeeded()
    print('shield on: wx says', on, '(True on Windows only) | best size grew or same:', tuple(btn._native_widget.GetBestSize()) >= size0)
    btn.show_uac_shield(False); pump(3)
    print('shield off: wx says', btn._native_widget.GetAuthNeeded())
ev = wx.CommandEvent(wx.wxEVT_BUTTON, btn._native_widget.GetId()); ev.SetEventObject(btn._native_widget)
btn._native_widget.GetEventHandler().ProcessEvent(ev)
print('button clicks:', len(clicks))
host.Destroy(); pump(3); print('done')

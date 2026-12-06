"""Tk 9 native-event routing and legacy Tk compatibility without a display."""
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import Mock, patch

import gui_scroll_support as scroll
from gui_app_shell import PageIndex


class Widget:
    def __init__(self, master=None):
        self.master = master


def canvas_with_region():
    canvas = Widget()
    canvas.tk = Mock()
    canvas.tk.splitlist.return_value = (0, 0, 100, 1000)
    canvas.cget = Mock(return_value="0 0 100 1000")
    canvas.yview = Mock(return_value=(0.25, 0.50))
    canvas.yview_moveto = Mock()
    canvas.yview_scroll = Mock()
    return canvas


def test_touchpad_decodes_signed_vertical_without_horizontal_interference():
    decode = scroll.ScrollSupport._touchpad_vertical_delta
    assert decode(0x0001FFFF) == -1
    assert decode(0xFFFF0001) == 1
    assert decode(-65535) == 1
    assert decode(0x00008000) == -32768
    assert decode(0xAAAA0000) == 0
    assert decode("invalid") == 0 and decode(None) == 0


def test_touchpad_routes_only_owning_canvas_and_preserves_precise_movement():
    canvas = canvas_with_region()
    other = canvas_with_region()
    host = SimpleNamespace(api_canvas=canvas, config_canvas=other, current_page_index=PageIndex.CONFIG)
    support = scroll.ScrollSupport(host)
    child = Widget(canvas)
    assert support.on_touchpad_scroll(SimpleNamespace(widget=child, delta=0x0001FFF6)) == "break"
    canvas.yview_moveto.assert_called_once_with(0.26)
    other.yview_moveto.assert_not_called()
    canvas.yview_moveto.reset_mock()
    assert support.on_touchpad_scroll(SimpleNamespace(widget=child, delta=10)) == "break"
    canvas.yview_moveto.assert_called_once_with(0.24)
    canvas.yview_moveto.reset_mock()
    assert support.on_touchpad_scroll(SimpleNamespace(widget=child, delta=0x10000)) is None
    assert support.on_touchpad_scroll(SimpleNamespace(widget=Widget(), delta=0xFFFF)) is None
    canvas.yview_moveto.assert_not_called()
    other.yview_moveto.assert_not_called()


def test_touchpad_respects_modal_boundary_and_native_widgets():
    canvas = canvas_with_region()
    host = SimpleNamespace(api_canvas=canvas)
    support = scroll.ScrollSupport(host)
    popup = object.__new__(tk.Toplevel)
    popup.master = canvas
    text = object.__new__(tk.Text)
    text.master = canvas
    tree = object.__new__(ttk.Treeview)
    tree.master = canvas
    for widget in (Widget(popup), popup, text, tree):
        assert support.on_touchpad_scroll(SimpleNamespace(widget=widget, delta=0xFFFF)) is None
    canvas.yview_moveto.assert_not_called()


def test_tk9_touchpad_binding_is_native_and_tk86_keeps_legacy_behavior():
    root = Mock()
    support = scroll.ScrollSupport(SimpleNamespace(root=root))
    with patch.object(tk, "TkVersion", 8.6):
        support.bind_global_touchpad()
    root.bind_all.assert_not_called()
    with patch.object(tk, "TkVersion", 9.0):
        support.bind_global_touchpad()
        root.bind_all.assert_called_once_with("<TouchpadScroll>", support.on_touchpad_scroll, add="+")
        root.bind_all.side_effect = tk.TclError("unsupported")
        support.bind_global_touchpad()
    with patch.object(scroll.sys, "platform", "win32"):
        assert support.delta_to_units(120) == -1
        assert support.delta_to_units(-120) == 1


def test_touchpad_no_native_objc_swizzle_remains():
    from pathlib import Path
    source = (Path(scroll.__file__).resolve()).read_text(encoding="utf-8")
    assert "ctypes" not in source and "method_setImplementation" not in source

"""Real Tk 8.6/9 scrolling smoke; does not import business data or the app."""
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from gui_app_shell import PageIndex
from gui_scroll_support import ScrollSupport


def main():
    root = tk.Tk()
    root.geometry("500x320")
    errors = []
    root.report_callback_exception = lambda kind, value, trace: errors.append(str(value))
    host = SimpleNamespace(root=root, current_page_index=PageIndex.SETTINGS)
    support = ScrollSupport(host)
    canvas, frame = support.create_scroll_container(root, "white")
    host.api_canvas = canvas
    for i in range(40):
        ttk.Label(frame, text=f"synthetic row {i}").pack(anchor="w")
    label = frame.winfo_children()[0]
    support.bind_mousewheel(canvas, frame)
    root.bind_all("<MouseWheel>", support.on_mousewheel)
    support.bind_global_touchpad()
    root.update()
    initial_view = canvas.yview()
    assert initial_view[1] < 1
    # Exercise ordinary mouse wheel regardless of the loaded Tk.
    canvas.event_generate("<MouseWheel>", delta=-120)
    assert canvas.yview()[0] > initial_view[0]
    canvas.yview_moveto(0)
    if tk.TkVersion >= 9.0:
        # Existing bound descendant and a dynamically created descendant use
        # the same ordinary Tk event path, never an underlying unrelated page.
        for widget in (label, canvas):
            canvas.yview_moveto(0)
            widget.event_generate("<TouchpadScroll>", delta=0x0001FFEC)
            down = canvas.yview()
            assert 0 < down[0] < 0.1, down
            widget.event_generate("<TouchpadScroll>", delta=0x00010000)
            assert canvas.yview() == down
            widget.event_generate("<TouchpadScroll>", delta=20)
            assert canvas.yview()[0] < down[0]
        dynamic = ttk.Label(frame, text="dynamic")
        dynamic.pack(anchor="w")
        root.update()
        canvas.yview_moveto(0)
        dynamic.event_generate("<TouchpadScroll>", delta=0xFFEC)
        assert 0 < canvas.yview()[0] < 0.1
        before_popup = canvas.yview()
        popup = tk.Toplevel(frame)
        popup_label = ttk.Label(popup, text="synthetic modal")
        popup_label.pack()
        text = tk.Text(popup, height=4, width=40)
        text.pack()
        text.insert("1.0", "synthetic line\n" * 50)
        text.config(state="disabled")
        root.update()
        popup_label.event_generate("<TouchpadScroll>", delta=0xFFEC)
        assert canvas.yview() == before_popup
        text.event_generate("<TouchpadScroll>", delta=0xFFEC)
        assert text.yview()[0] > 0
        assert canvas.yview() == before_popup
        popup.destroy()
        print("PASS Tk9 precise signed deltas, dynamic descendant, modal Text and owner isolation")
    else:
        assert "<TouchpadScroll>" not in root.bind_all()
        print("PASS Tk8.6 ordinary wheel with no unsupported touchpad registration")
    assert not errors, errors
    print("PASS", root.tk.call("package", "provide", "Tk"), root.tk.call("tk", "windowingsystem"))
    root.destroy()


if __name__ == "__main__":
    main()

"""Cross-platform Canvas scrolling through Tk wheel and touchpad events."""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk
from typing import Any, Protocol

from gui_app_shell import PageIndex


class ScrollSupportHost(Protocol):
    """Explicit GUI surface used by cross-platform scroll routing."""

    root: tk.Misc
    current_page_index: int
    config_canvas: tk.Canvas
    run_canvas: tk.Canvas
    education_canvas: tk.Canvas
    api_canvas: tk.Canvas


class ScrollSupport:
    """Own generic scroll containers, wheel binding and Tk event routing."""

    def __init__(self, host: ScrollSupportHost) -> None:
        self.host = host

    @staticmethod
    def delta_to_units(delta: int | float) -> int:
        """Normalize ordinary Windows/macOS wheel deltas to Canvas units."""
        if sys.platform == "darwin":
            return -1 if delta > 0 else 1
        return int(-1 * (delta / 120))

    @staticmethod
    def bind_bounded_spinbox_mousewheel(
        spinbox: tk.Misc,
        variable: Any,
        minimum: int,
        maximum: int,
    ) -> None:
        """Adjust a numeric Spinbox by one step without scrolling its page."""

        def on_wheel(event: tk.Event) -> str:
            delta = getattr(event, "delta", 0)
            button = getattr(event, "num", None)
            if delta > 0 or button == 4:
                direction = 1
            elif delta < 0 or button == 5:
                direction = -1
            else:
                return "break"
            try:
                current = int(variable.get())
            except (TypeError, ValueError):
                current = minimum
            variable.set(str(max(minimum, min(maximum, current + direction))))
            return "break"

        spinbox.bind("<MouseWheel>", on_wheel)
        if sys.platform != "win32":
            spinbox.bind("<Button-4>", on_wheel)
            spinbox.bind("<Button-5>", on_wheel)

    @staticmethod
    def create_scroll_container(
        parent: tk.Misc,
        bg_color: str,
        *,
        auto_hide_scrollbar: bool = False,
        content_style: str = "TFrame",
    ) -> tuple[tk.Canvas, ttk.Frame]:
        """Create a Canvas-backed scrolling container and its content frame."""
        canvas = tk.Canvas(parent, bg=bg_color, highlightthickness=0)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        container = ttk.Frame(canvas, style=content_style)
        canvas_window = canvas.create_window((0, 0), window=container, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        sync_after_id = None

        if auto_hide_scrollbar:

            def sync_layout() -> None:
                nonlocal sync_after_id
                sync_after_id = None
                try:
                    viewport_height = max(1, canvas.winfo_height())
                    requested_height = max(1, container.winfo_reqheight())
                    content_height = max(requested_height, viewport_height)
                    canvas.itemconfig(canvas_window, height=content_height)
                    canvas.configure(
                        scrollregion=(0, 0, canvas.winfo_width(), content_height)
                    )
                    has_overflow = requested_height > viewport_height + 8
                    if has_overflow and not scrollbar.winfo_manager():
                        scrollbar.pack(side="right", fill="y")
                    elif not has_overflow:
                        if scrollbar.winfo_manager():
                            scrollbar.pack_forget()
                        canvas.yview_moveto(0)
                except tk.TclError:
                    return

            def schedule_sync(_event: tk.Event | None = None) -> None:
                nonlocal sync_after_id
                if sync_after_id is not None:
                    try:
                        canvas.after_cancel(sync_after_id)
                    except tk.TclError:
                        return
                sync_after_id = canvas.after_idle(sync_layout)

            container.bind("<Configure>", schedule_sync)
            canvas._schedule_overflow_sync = schedule_sync
        else:
            container.bind(
                "<Configure>",
                lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
            )

        def on_canvas_configure(event: tk.Event) -> None:
            canvas.itemconfig(canvas_window, width=event.width)
            if auto_hide_scrollbar:
                schedule_sync()

        canvas.bind("<Configure>", on_canvas_configure)
        canvas.pack(side="left", fill="both", expand=True)
        if not auto_hide_scrollbar:
            scrollbar.pack(side="right", fill="y")
        return canvas, container

    def bind_mousewheel(self, canvas: tk.Canvas, parent_frame: tk.Misc) -> None:
        """Bind a Canvas wheel handler to its non-scrollable descendants once."""
        if getattr(canvas, "_mousewheel_bound", False):
            return

        def on_wheel(event: tk.Event) -> str | None:
            delta = getattr(event, "delta", 0)
            if delta:
                units = self.delta_to_units(delta)
            else:
                button = getattr(event, "num", None)
                if button == 4:
                    units = -1
                elif button == 5:
                    units = 1
                else:
                    return None
            if units:
                canvas.yview_scroll(units, "units")
            return "break"

        skip_types = (
            ttk.Spinbox,
            ttk.Combobox,
            ttk.Scrollbar,
            tk.Text,
            tk.Entry,
            tk.Listbox,
        )

        def on_touchpad(event: tk.Event) -> str | None:
            return self._scroll_touchpad_canvas(event, canvas)

        def bind_recursive(widget: tk.Misc) -> None:
            if isinstance(widget, (tk.Toplevel, *skip_types)) or hasattr(widget, "identify_region"):
                return
            widget.bind("<MouseWheel>", on_wheel)
            if not self._uses_native_scroll(widget):
                self._bind_touchpad(widget, on_touchpad)
            if sys.platform != "win32":
                widget.bind("<Button-4>", on_wheel)
                widget.bind("<Button-5>", on_wheel)
            for child in widget.winfo_children():
                bind_recursive(child)

        canvas.bind("<MouseWheel>", on_wheel)
        self._bind_touchpad(canvas, on_touchpad)
        if sys.platform != "win32":
            canvas.bind("<Button-4>", on_wheel)
            canvas.bind("<Button-5>", on_wheel)
        bind_recursive(parent_frame)
        canvas._mousewheel_bound = True

    @staticmethod
    def _touchpad_vertical_delta(raw_delta: Any) -> int:
        """Tk 9 packs signed X/Y 16-bit deltas into a single %D integer."""
        try:
            vertical = int(raw_delta) & 0xFFFF
        except (ValueError, TypeError, OverflowError):
            return 0
        return vertical - 0x10000 if vertical >= 0x8000 else vertical

    @staticmethod
    def _bind_touchpad(widget: tk.Misc, callback: Any, *, global_binding: bool = False) -> None:
        """Use Tk's native event loop; never call Tk from a foreign native callback."""
        if tk.TkVersion < 9.0:
            return
        try:
            if global_binding:
                widget.bind_all("<TouchpadScroll>", callback, add="+")
            else:
                widget.bind("<TouchpadScroll>", callback, add="+")
        except tk.TclError:
            # Some Tk builds do not implement this event. Keep wheel/scrollbars.
            return

    def bind_global_touchpad(self) -> None:
        self._bind_touchpad(self.host.root, self.on_touchpad_scroll, global_binding=True)

    @staticmethod
    def _uses_native_scroll(widget: tk.Misc) -> bool:
        return isinstance(widget, (
            tk.Text, tk.Entry, ttk.Entry, tk.Listbox, tk.Scrollbar,
            ttk.Scrollbar, tk.Spinbox, ttk.Spinbox, ttk.Combobox, ttk.Treeview,
        )) or hasattr(widget, "identify_region")

    def _scroll_touchpad_canvas(self, event: tk.Event, canvas: tk.Canvas) -> str | None:
        # Keep native Text, Treeview, etc. class handlers and horizontal gestures.
        widget = getattr(event, "widget", None)
        if widget is None or self._uses_native_scroll(widget):
            return None
        vertical = self._touchpad_vertical_delta(getattr(event, "delta", 0))
        if not vertical:
            return None
        try:
            # Canvas only supports units/pages. A precise event is not a
            # whole wheel notch: move by its fraction of the scroll region.
            region = canvas.tk.splitlist(canvas.cget("scrollregion"))
            if len(region) == 4:
                span = float(region[3]) - float(region[1])
                first, last = canvas.yview()
                if span > 0 and last - first < 1:
                    canvas.yview_moveto(first - vertical / span)
        except (tk.TclError, ValueError, TypeError):
            return None
        return "break"

    def on_touchpad_scroll(self, event: tk.Event) -> str | None:
        """Route only the event's owning Canvas; never an underlying modal page."""
        widget = getattr(event, "widget", None)
        if widget is None or self._uses_native_scroll(widget):
            return None
        target = self._canvas_for_widget(widget, stop_at_toplevel=True)
        if target is None:
            return None
        return self._scroll_touchpad_canvas(event, target)

    def on_mousewheel(self, event: tk.Event) -> str | None:
        """Route a global wheel event to its owning or current page Canvas."""
        widget = event.widget
        if isinstance(
            widget,
            (
                tk.Text,
                tk.Entry,
                tk.Listbox,
                ttk.Scrollbar,
                ttk.Combobox,
                ttk.Spinbox,
            ),
        ) or hasattr(widget, "identify_region"):
            return None

        delta = getattr(event, "delta", 0)
        if delta:
            units = self.delta_to_units(delta)
        else:
            button = getattr(event, "num", None)
            if button == 4:
                units = -1
            elif button == 5:
                units = 1
            else:
                return None
        if not units:
            return None

        target_canvas = self._canvas_for_widget(widget)
        if target_canvas is None:
            target_canvas = self._current_page_canvas(include_settings=False)
        if target_canvas is None:
            return None
        target_canvas.yview_scroll(units, "units")
        return "break"

    def _known_canvases(self) -> tuple[tk.Canvas, ...]:
        """Return only page canvases that have already been created."""
        canvases = (
            getattr(self.host, "config_canvas", None),
            getattr(self.host, "api_canvas", None),
            getattr(self.host, "run_canvas", None),
            getattr(self.host, "education_canvas", None),
        )
        return tuple(canvas for canvas in canvases if canvas is not None)

    def _canvas_for_widget(self, widget: tk.Misc, *, stop_at_toplevel: bool = False) -> tk.Canvas | None:
        """Walk a widget's parents to find its owning page Canvas."""
        canvases = self._known_canvases()
        if widget in canvases:
            return widget
        try:
            current: tk.Misc | None = widget
            while current is not None:
                if stop_at_toplevel and isinstance(current, tk.Toplevel):
                    return None
                parent = current.master
                if parent in canvases:
                    return parent
                current = parent
        except Exception:
            return None
        return None

    def _current_page_canvas(self, *, include_settings: bool) -> tk.Canvas | None:
        """Resolve the lazily-created Canvas associated with the current page."""
        page_canvases = {
            PageIndex.CONFIG: getattr(self.host, "config_canvas", None),
            PageIndex.RUN: getattr(self.host, "run_canvas", None),
            PageIndex.EDUCATION: getattr(self.host, "education_canvas", None),
        }
        if include_settings:
            page_canvases[PageIndex.SETTINGS] = getattr(
                self.host,
                "api_canvas",
                None,
            )
        return page_canvases.get(getattr(self.host, "current_page_index", -1))

"""Theme palettes, GTK3 CSS and small preference storage for Time the Task.

Pure standard library + GTK3; no extra runtime dependencies.
The theme preference lives in prefs.json in the per-user data folder, so
state.json (the running timer) keeps exactly the format it had before.
"""
import json
import os

from .core import atomic_write

PALETTE = ["#10b981", "#38bdf8", "#a78bfa", "#f59e0b", "#fb7185", "#2dd4bf", "#818cf8"]

THEMES = {
    "dark": {
        "bg": "#0f172a", "card": "#1e293b", "card2": "#243247", "border": "#334155",
        "text": "#f8fafc", "muted": "#94a3b8", "accent": "#10b981", "accent_hover": "#34d399",
        "accent_text": "#052e1f", "danger": "#ef4444", "danger_hover": "#f87171",
        "track": "#334155", "hover": "#273449", "selected": "#1f3b3a", "input": "#0b1220",
        "pill": "#162033", "scroll": "#475569", "shadow": "rgba(0,0,0,0.35)",
    },
    "light": {
        "bg": "#f1f5f9", "card": "#ffffff", "card2": "#f8fafc", "border": "#e2e8f0",
        "text": "#0f172a", "muted": "#64748b", "accent": "#059669", "accent_hover": "#10b981",
        "accent_text": "#ffffff", "danger": "#dc2626", "danger_hover": "#ef4444",
        "track": "#e2e8f0", "hover": "#f1f5f9", "selected": "#d1fae5", "input": "#ffffff",
        "pill": "#e2e8f0", "scroll": "#cbd5e1", "shadow": "rgba(15,23,42,0.08)",
    },
}


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def task_color(name, order):
    """Stable colour per task: based on its position in the task list."""
    try:
        i = list(order).index(name)
    except ValueError:
        i = sum(ord(c) for c in name)
    return PALETTE[i % len(PALETTE)]


def prefs_path(directory):
    return os.path.join(directory, "prefs.json")


def load_prefs(directory):
    try:
        with open(prefs_path(directory), encoding="utf-8") as f:
            p = json.load(f)
        return p if isinstance(p, dict) else {}
    except Exception:
        return {}


def save_prefs(directory, prefs):
    try:
        atomic_write(prefs_path(directory), json.dumps(prefs, indent=2))
        return True
    except OSError:
        return False


def load_theme(directory):
    t = load_prefs(directory).get("theme")
    return t if t in THEMES else "dark"


_CSS = """
/* ---------- base ---------- */
.ttt-root {{ background-color: {bg}; color: {text}; }}
.ttt-root label {{ color: {text}; }}
.ttt-root label.muted, .ttt-root label.muted {{ color: {muted}; }}
.ttt-root .ttt-title {{ font-size: 17px; font-weight: 800; color: {text}; }}
.ttt-root .ttt-subtitle {{ font-size: 11px; color: {muted}; }}

/* ---------- header ---------- */
.ttt-root .ttt-header {{ background-color: {card}; border-bottom: 1px solid {border}; padding: 10px 16px; }}
.ttt-root .ttt-status {{ background-color: {pill}; border: 1px solid {border}; border-radius: 999px; padding: 5px 14px; }}
.ttt-root .ttt-status.running {{ border-color: {accent}; background-color: {selected}; }}
.ttt-root .ttt-status label {{ font-size: 13px; }}
.ttt-root .ttt-status label.mono {{ font-family: monospace; font-weight: 700; color: {accent}; }}
.ttt-root .ttt-status label.idle {{ color: {muted}; }}

/* ---------- buttons ---------- */
.ttt-root button {{
  background-image: none; background-color: {card2}; color: {text};
  border: 1px solid {border}; border-radius: 9px; padding: 6px 14px;
  box-shadow: none; text-shadow: none; transition: all 120ms ease;
}}
.ttt-root button:hover {{ background-color: {hover}; border-color: {muted}; }}
.ttt-root button:active {{ background-color: {border}; }}
.ttt-root button:disabled {{ color: {muted}; opacity: 0.6; }}
.ttt-root button label {{ color: inherit; }}
.ttt-root button.primary {{ background-color: {accent}; border-color: {accent}; color: {accent_text}; font-weight: 700; }}
.ttt-root button.primary:hover {{ background-color: {accent_hover}; border-color: {accent_hover}; }}
.ttt-root button.primary label {{ color: {accent_text}; }}
.ttt-root button.danger {{ color: {danger}; border-color: {danger}; background-color: transparent; font-weight: 600; }}
.ttt-root button.danger:hover {{ background-color: {danger}; color: #ffffff; }}
.ttt-root button.danger:hover label {{ color: #ffffff; }}
.ttt-root button.danger-solid {{ background-color: {danger}; border-color: {danger}; color: #ffffff; font-weight: 700; }}
.ttt-root button.danger-solid:hover {{ background-color: {danger_hover}; }}
.ttt-root button.danger-solid label {{ color: #ffffff; }}
.ttt-root button.ghost {{ background-color: transparent; border-color: {border}; }}
.ttt-root button.theme-toggle {{ border-radius: 999px; padding: 5px 12px; background-color: {pill}; }}
.ttt-root button.side {{ padding: 8px 14px; }}

/* ---------- pill tabs ---------- */
.ttt-root .ttt-tabs {{ background-color: {pill}; border: 1px solid {border}; border-radius: 999px; padding: 3px; }}
.ttt-root .ttt-tabs button {{ background-color: transparent; border: none; border-radius: 999px; padding: 6px 18px; color: {muted}; font-weight: 600; }}
.ttt-root .ttt-tabs button:hover {{ background-color: {hover}; color: {text}; }}
.ttt-root .ttt-tabs button:checked {{ background-color: {card}; color: {text}; box-shadow: 0 1px 3px {shadow}; }}
.ttt-root .ttt-tabs button:checked label {{ color: {text}; }}

/* ---------- segmented range filter ---------- */
.ttt-root .ttt-seg {{ background-color: {pill}; border: 1px solid {border}; border-radius: 999px; padding: 3px; }}
.ttt-root .ttt-seg radiobutton {{ background-image: none; background-color: transparent; border: none; border-radius: 999px;
  padding: 5px 16px; color: {muted}; font-weight: 600; box-shadow: none; }}
.ttt-root .ttt-seg radiobutton:hover {{ background-color: {hover}; color: {text}; }}
.ttt-root .ttt-seg radiobutton:checked {{ background-color: {accent}; color: {accent_text}; }}
.ttt-root .ttt-seg radiobutton:checked label {{ color: {accent_text}; }}
.ttt-root .ttt-seg radiobutton label {{ color: inherit; }}
.ttt-root .range-total {{ font-size: 13px; color: {muted}; }}

/* ---------- cards ---------- */
.ttt-root .ttt-card {{ background-color: {card}; border: 1px solid {border}; border-radius: 12px; }}
.ttt-root .ttt-card-title {{ font-size: 12px; font-weight: 700; color: {muted}; letter-spacing: 0.5px; }}
.ttt-root .ttt-kpi {{ background-color: {card}; border: 1px solid {border}; border-radius: 12px; padding: 12px 16px; }}
.ttt-root .ttt-kpi .kpi-label {{ font-size: 11px; font-weight: 700; color: {muted}; }}
.ttt-root .ttt-kpi .kpi-value {{ font-size: 22px; font-weight: 800; color: {text}; }}
.ttt-root .ttt-kpi .kpi-sub {{ font-size: 11px; color: {muted}; }}
.ttt-root .ttt-kpi.accent .kpi-value {{ color: {accent}; }}

/* ---------- entries ---------- */
.ttt-root entry {{
  background-image: none; background-color: {input}; color: {text}; caret-color: {accent};
  border: 1px solid {border}; border-radius: 10px; padding: 8px 12px; box-shadow: none;
}}
.ttt-root entry:focus {{ border-color: {accent}; box-shadow: 0 0 0 2px alpha({accent}, 0.25); }}
.ttt-root entry placeholder, .ttt-root entry > placeholder {{ color: {muted}; }}

/* ---------- tables ---------- */
.ttt-root treeview {{ background-color: {card}; color: {text}; border-radius: 10px; }}
.ttt-root treeview.view {{ background-color: {card}; color: {text}; }}
.ttt-root treeview.view:hover {{ background-color: {hover}; }}
.ttt-root treeview.view:selected {{ background-color: {selected}; color: {text}; }}
.ttt-root treeview.view:selected:focus {{ background-color: {selected}; }}
.ttt-root treeview header button {{
  background-color: {card}; color: {muted}; border: none; border-bottom: 1px solid {border};
  border-radius: 0; padding: 8px 10px; font-size: 11px; font-weight: 700; box-shadow: none;
}}
.ttt-root treeview header button:hover {{ background-color: {card}; }}
.ttt-root treeview.dnd {{ border-top: 2px solid {accent}; }}
.ttt-root progressbar trough {{ background-color: {track}; border: none; border-radius: 999px; min-height: 8px; }}
.ttt-root progressbar progress {{ background-color: {accent}; border: none; border-radius: 999px; min-height: 8px; }}
.ttt-root progressbar text {{ color: {text}; font-size: 11px; }}

/* ---------- scrollbars ---------- */
.ttt-root scrollbar {{ background-color: transparent; border: none; }}
.ttt-root scrollbar slider {{ background-color: {scroll}; border-radius: 999px; min-width: 6px; min-height: 6px; margin: 2px; border: none; }}
.ttt-root scrollbar slider:hover {{ background-color: {muted}; }}
.ttt-root scrollbar trough {{ background-color: transparent; border: none; }}
.ttt-root scrolledwindow {{ border: none; background-color: transparent; }}

/* ---------- status text ---------- */
.ttt-root .status-ok {{ color: {accent}; }}
.ttt-root .ttt-hint {{ color: {muted}; font-size: 11px; }}
/* ---------- snap client-side title bar (window controls) ---------- */
headerbar.ttt-titlebar {{
  background-image: none; background-color: {card}; color: {text};
  border: none; border-bottom: 1px solid {border}; box-shadow: none;
  min-height: 36px; padding: 2px 8px;
}}
headerbar.ttt-titlebar .title {{ color: {text}; font-weight: 600; }}
.ttt-titlebar button.winbtn {{
  background-image: none; background-color: {pill}; color: {text};
  border: 1px solid {border}; border-radius: 999px;
  min-width: 28px; min-height: 28px; padding: 0 2px; margin: 0;
  font-size: 14px; font-weight: 700; box-shadow: none; text-shadow: none;
}}
.ttt-titlebar button.winbtn label {{ color: {text}; }}
.ttt-titlebar button.winbtn:hover {{ background-color: {hover}; border-color: {muted}; }}
.ttt-titlebar button.winbtn-close:hover {{ background-color: {danger}; border-color: {danger}; }}
.ttt-titlebar button.winbtn-close:hover label {{ color: #ffffff; }}

tooltip {{ background-color: {card2}; }}
tooltip label {{ color: {text}; }}
"""


def css_for(theme):
    return _CSS.format(**THEMES.get(theme, THEMES["dark"])).encode("utf-8")

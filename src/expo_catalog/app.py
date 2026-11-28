"""Textual TUI for browsing the EVE exploration-site catalog."""

from __future__ import annotations

import argparse
import sqlite3
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from importlib import metadata
from os import PathLike
from pathlib import Path

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import DataTable, Footer, Header, Input, Static

from expo_catalog import config, db
from expo_catalog.config import DEFAULT_DETAIL_RATIO, MAX_DETAIL_RATIO, MIN_DETAIL_RATIO, clamp_detail_ratio
from expo_catalog.db import Site
from expo_catalog.fuzzy import rank
from expo_catalog.labels import SPACE_WIDTH, TYPE_WIDTH, clip, space_label, type_label
from expo_catalog.query import parse_query

__all__ = [
    "COLUMNS",
    "DEFAULT_DETAIL_RATIO",
    "HIDDEN_STATUSES",
    "MAX_DETAIL_RATIO",
    "MIN_DETAIL_RATIO",
    "PLACEHOLDER",
    "Catalog",
    "CatalogApp",
    "ColumnWidths",
    "PaneSplitter",
    "build_parser",
    "compute_detail_height",
    "compute_widths",
    "danger_cell",
    "load_catalog",
    "main",
    "refresh_catalog",
    "render_detail",
    "run",
    "space_label",
    "type_label",
]

PLACEHOLDER = "Type to filter… (fzf-style: space = AND, 'exact, !exclude; fields: space:c3 type:relic danger:<=3)"
COLUMNS: tuple[str, ...] = ("Name", "Type", "Space", "Danger", "Enemies", "Min ship")
BUILD_COMMAND = "uv run python -m scraper.build"
REFRESH_COMMAND: tuple[str, ...] = ("-m", "scraper", "refresh")
"""Arguments passed to ``sys.executable`` by ``--refresh`` (fetch → parse → build)."""

HIDDEN_STATUSES: frozenset[str] = frozenset({"removed", "unverified"})
"""Sites with one of these statuses are hidden until ctrl+r, ``--all`` or a ``status:`` term."""

HELP_TEXT = (
    "Type to filter (fzf syntax: space = AND, 'exact, !exclude, ^prefix, suffix$).\n"
    "Field terms narrow first: space:c3 type:relic danger:<=3 danger:2-4 ship:frig\n"
    "faction:angel name:den ewar:web status:removed · !space:null negates\n"
    "↑/↓ or ctrl+k/ctrl+j move · PgUp/PgDn page · Enter toggles details\n"
    "Shift+↑/↓ or alt+k/j scroll details · ctrl+b/f or alt+u/d page details\n"
    "alt+↑/↓ or ctrl+↑/↓ resize panes (or drag divider) · alt+0 resets split\n"
    "ctrl+r shows/hides removed + unverified sites (hidden by default)\n"
    "Esc clears the filter (or quits when empty) · ctrl+q quits · F1 / ? help\n"
    "Data: EVE University wiki (CC BY-SA 4.0) · unofficial, not affiliated with CCP"
)

# danger 1..5 → green → red
_DANGER_STYLES: dict[int, str] = {
    1: "#3fb950",
    2: "#9ccc3c",
    3: "#e3b341",
    4: "#f0883e",
    5: "bold #f85149",
}

_STATUS_STYLES: dict[str, str] = {
    "removed": "bold red",
    "unverified": "bold yellow",
    "event": "bold magenta",
}

_SHIP_CLASS_STYLES: dict[str, str] = {
    "frigate": "green",
    "destroyer": "green",
    "drone": "green",
    "fighter": "green",
    "industrial": "green",
    "cruiser": "yellow",
    "battlecruiser": "yellow",
    "battleship": "red",
    "sentry": "red",
    "carrier": "bold magenta",
    "dreadnought": "bold magenta",
    "supercarrier": "bold magenta",
    "titan": "bold magenta",
}

_TIER_STYLES: dict[str, str] = {
    "elite": "cyan",
    "commander": "bold magenta",
    "overseer": "bold magenta",
    "officer": "bold magenta",
}

_HIGH_THREAT_EWAR: tuple[str, ...] = ("scram", "point", "disrupt", "neut", "ecm")
_JUNK_EWAR_TOKENS: frozenset[str] = frozenset({"no", "none", "-", "n/a"})
_MAX_NAME_ALIGN_WIDTH = 42

_CATEGORY_LABELS: dict[str, str] = {
    "combat_ded": "Combat (DED rated)",
    "combat_unrated": "Combat (unrated complex)",
    "combat_anomaly": "Combat anomaly",
    "data": "Data site",
    "relic": "Relic site",
    "gas": "Gas site",
    "chemical_lab": "Chemical lab (gas / booster)",
    "ghost": "Ghost site",
    "sleeper_cache": "Sleeper cache",
    "wormhole_combat": "Wormhole combat",
    "wormhole_data": "Wormhole data",
    "wormhole_relic": "Wormhole relic",
    "wormhole_gas": "Wormhole gas",
    "wormhole_ore": "Wormhole ore",
    "ore": "Ore site",
    "ice": "Ice belt",
    "fw_complex": "Faction Warfare complex",
    "insurgency": "Insurgency site",
    "homefront": "Homefront operation",
    "pochven": "Pochven site",
    "drifter": "Drifter site",
    "cosmos": "COSMOS site",
    "event": "Event site",
    "wormhole_connection": "Wormhole connection",
    "other": "Other",
}

_DANGER_WIDTH = 12  # "▮▮▮▮▮ Medium"
_CELL_PADDING = 2  # DataTable default cell_padding=1 on both sides
_TABLE_CHROME = 4  # 1-col margin on each side + vertical scrollbar
_NAME_MIN = 34
_NAME_MAX = 49  # longest in-game site name
_DETAIL_SCROLL_STEP = 3  # lines per shift+up/down or alt+k/j press
_DETAIL_RATIO_STEP = 0.05  # pane resize step per keypress
_MIN_TABLE_HEIGHT = 5
_MIN_DETAIL_HEIGHT = 6
_PANE_CHROME_ROWS = 7  # Header (1) + Input (3) + status (1) + splitter (1) + Footer (1)


def _detail_height_bounds(available_height: int) -> tuple[int, int]:
    """Return ``(min_detail, max_detail)`` row bounds for ``available_height`` shared rows."""
    if available_height <= 0:
        return _MIN_DETAIL_HEIGHT, _MIN_DETAIL_HEIGHT
    if available_height < _MIN_TABLE_HEIGHT + _MIN_DETAIL_HEIGHT:
        half = max(3, available_height // 2)
        return half, half
    return _MIN_DETAIL_HEIGHT, available_height - _MIN_TABLE_HEIGHT


def compute_detail_height(available_height: int, ratio: float) -> int:
    """Compute the detail pane row height for ``available_height`` rows shared with the table."""
    min_h, max_h = _detail_height_bounds(available_height)
    if min_h == max_h:
        return min_h
    desired = round(available_height * clamp_detail_ratio(ratio))
    return max(min_h, min(max_h, desired))


class PaneSplitter(Widget):
    """Draggable horizontal divider between the site table and the detail panel."""

    can_focus = False

    DEFAULT_CSS = """
    PaneSplitter {
        height: 1;
        width: 1fr;
        color: $primary;
        background: $surface;
    }
    PaneSplitter:hover {
        color: $accent;
        background: $panel;
    }
    PaneSplitter.-dragging {
        color: $accent;
        background: $primary-muted;
    }
    """

    class DragStarted(Message):
        """Sent when the user presses the mouse button on the splitter."""

        def __init__(self, screen_y: int) -> None:
            super().__init__()
            self.screen_y = screen_y

    class DragMoved(Message):
        """Sent as the user drags the splitter vertically."""

        def __init__(self, screen_y: int) -> None:
            super().__init__()
            self.screen_y = screen_y

    class DragEnded(Message):
        """Sent when the user releases the splitter after dragging."""

    class Reset(Message):
        """Sent on double-click to restore the default pane split."""

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self._dragging = False
        self.tooltip = "Drag to resize panes (double-click to reset · alt+↑/↓)"

    def render(self) -> Text:
        width = max(self.size.width, 1)
        grip = " ⋯ "
        if width <= len(grip) + 2:
            return Text("─" * width)
        side = width - len(grip)
        left = side // 2
        right = side - left
        return Text("─" * left + grip + "─" * right)

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button != 1:
            return
        event.stop()
        self._dragging = True
        self.add_class("-dragging")
        self.capture_mouse()
        self.post_message(self.DragStarted(event.screen_y))

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if not self._dragging:
            return
        event.stop()
        self.post_message(self.DragMoved(event.screen_y))

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if not self._dragging:
            return
        event.stop()
        self._dragging = False
        self.remove_class("-dragging")
        self.release_mouse()
        self.post_message(self.DragEnded())

    def on_click(self, event: events.Click) -> None:
        if event.button == 1 and event.chain >= 2:
            event.stop()
            self.post_message(self.Reset())


@dataclass(frozen=True, slots=True)
class ColumnWidths:
    """Clip widths for the content-sized columns at the current terminal width."""

    name: int
    enemies: int
    min_ship: int


def compute_widths(terminal_width: int) -> ColumnWidths:
    """Split the terminal width between Name, Enemies and Min ship.

    Type, Space and Danger are fixed; Name takes ~42% of what is left but
    never fewer than 34 columns, Enemies gets a bit more of the rest than
    Min ship. Below ~120 columns the table scrolls horizontally rather than
    squeezing Name further.
    """
    fixed = TYPE_WIDTH + SPACE_WIDTH + _DANGER_WIDTH + _CELL_PADDING * len(COLUMNS) + _TABLE_CHROME
    usable = terminal_width - fixed
    name = max(_NAME_MIN, min(_NAME_MAX, round(usable * 0.42)))
    rest = max(usable - name, 24)
    enemies = max(12, round(rest * 0.55))
    min_ship = max(10, rest - enemies)
    return ColumnWidths(name, enemies, min_ship)


def _cell(text: str, style: str = "") -> Text:
    """Plain (markup-free) single-line cell."""
    return Text(text, style=style, no_wrap=True, overflow="ellipsis", end="")


def danger_cell(danger: int, label: str) -> Text:
    """Render ``▮▮▮▯▯ Medium`` coloured green→red; 0 renders as dim ``n/a``."""
    if danger <= 0:
        return Text("n/a", style="dim")
    level = min(5, danger)
    bar = "▮" * level + "▯" * (5 - level)
    return Text(f"{bar} {label}", style=_DANGER_STYLES[level])


def _count(row: sqlite3.Row) -> str:
    lo, hi = row["count_min"], row["count_max"]
    if lo is None and hi is None:
        return ""
    if lo is None:
        return f"≤{hi}"
    if hi is None or hi == lo:
        return str(lo)
    return f"{lo}-{hi}"


def _clean_ewar(raw: str | None) -> str:
    """Normalise an EWAR note and drop scraped placeholder tokens such as ``no``."""
    if not raw:
        return ""
    tokens = [tok.strip() for tok in raw.split(",")]
    cleaned = [tok for tok in tokens if tok and tok.lower() not in _JUNK_EWAR_TOKENS]
    return ", ".join(cleaned)


def _ewar_style(ewar: str) -> str:
    """Highlight tackle, neut and ECM warnings more strongly than softer EWAR."""
    lower = ewar.lower()
    if any(threat in lower for threat in _HIGH_THREAT_EWAR):
        return "bold red"
    return "yellow"


def _split_wave(wave: str | None) -> tuple[str | None, str | None]:
    """Split ``'Section / Wave'`` labels into ``(section, subwave)``."""
    if not wave or not wave.strip():
        return None, None
    text = wave.strip()
    if " / " in text:
        section, subwave = text.split(" / ", 1)
        return section.strip() or None, subwave.strip() or None
    return None, text


def _group_enemy_waves(
    enemies: Sequence[sqlite3.Row],
) -> list[tuple[str | None, str | None, list[sqlite3.Row]]]:
    """Group consecutive enemy rows sharing the same ``(section, subwave)`` header."""
    groups: list[tuple[str | None, str | None, list[sqlite3.Row]]] = []
    for row in enemies:
        section, subwave = _split_wave(row["wave"])
        if groups and groups[-1][0] == section and groups[-1][1] == subwave:
            groups[-1][2].append(row)
        else:
            groups.append((section, subwave, [row]))
    return groups


def _enemy_label_width(row: sqlite3.Row) -> int:
    width = len(row["name"]) if row["name"] else 0
    if row["tier"]:
        width += (1 if row["name"] else 0) + len(row["tier"]) + 2  # "[tier]"
    return width


def render_detail(site: Site, enemies: list[sqlite3.Row]) -> Text:
    """Full record for the detail panel with grouped sections, aligned waves and semantic colours."""
    out = Text()
    out.append(site.name, style="bold cyan")
    if site.status in _STATUS_STYLES:
        out.append(f"  [{site.status}]", style=_STATUS_STYLES[site.status])
    out.append("\n\n")

    def field(label: str, value: object, *, style: str | None = None, optional: bool = False) -> None:
        empty = value in (None, "")
        if empty and optional:
            return
        shown = "—" if empty else str(value)
        out.append(f"{label:<12}", style="bold dim")
        out.append(shown, style="dim" if empty else style)
        out.append("\n")

    # -- identity & location ----------------------------------------------
    kind = _CATEGORY_LABELS.get(site.category, site.category.replace("_", " ").title())
    probe = "Signature (must be probed down)" if site.is_signature else "Anomaly / beacon (shows on scanner)"
    field("Type", kind)
    out.append(f"{'Scanner':<12}", style="bold dim")
    out.append(site.scan_group)
    out.append(f" · {probe}", style="dim")
    out.append("\n")
    field("Space", site.space, style="cyan")
    field("Faction", site.faction, optional=True)
    field("Rating", site.rating, optional=True)
    if site.status != "active":
        field("Status", site.status, style=_STATUS_STYLES.get(site.status))

    # -- threat & ship requirements ---------------------------------------
    out.append("\n")
    out.append(f"{'Danger':<12}", style="bold dim")
    out.append_text(danger_cell(site.danger, site.danger_label))
    out.append("\n")
    field("Min ship", site.min_ship, style="bold cyan")
    field("Ship limit", site.ship_limit, style="yellow", optional=True)
    site_ewar = _clean_ewar(site.ewar)
    if site_ewar:
        field("EWAR", site_ewar, style=_ewar_style(site_ewar))
    enemies_style = "dim" if site.enemies.strip().lower() == "none" else None
    field("Enemies", site.enemies, style=enemies_style)

    # -- escalation & loot ------------------------------------------------
    if site.escalation or site.loot_note:
        out.append("\n")
        field("Escalation", site.escalation, style="magenta", optional=True)
        field("Loot", site.loot_note, style="green", optional=True)

    # -- description & source ---------------------------------------------
    if site.description:
        out.append("\n")
        out.append(site.description.strip())
        out.append("\n")
    if site.source_url:
        out.append("\n")
        out.append(f"{'Source':<12}", style="bold dim")
        out.append(site.source_url, style="blue underline")
        out.append("\n")

    # -- grouped & aligned enemy waves ------------------------------------
    if enemies:
        out.append("\n")
        out.append("Enemy waves\n", style="bold")
        out.append("───────────\n", style="dim")
        count_w = max((len(_count(row)) for row in enemies), default=0)
        class_w = max((len(row["ship_class"]) for row in enemies), default=0)
        has_any_ewar = any(_clean_ewar(row["ewar"]) for row in enemies)
        name_w = (
            min(max((_enemy_label_width(row) for row in enemies), default=0), _MAX_NAME_ALIGN_WIDTH)
            if has_any_ewar
            else 0
        )

        current_section: str | None = None
        for section, subwave, group_rows in _group_enemy_waves(enemies):
            just_printed_section = False
            if section is not None and section != current_section:
                out.append("\n")
                out.append(section, style="bold cyan")
                out.append("\n")
                current_section = section
                just_printed_section = True
            elif section is None:
                current_section = None

            if subwave is not None:
                if not just_printed_section:
                    out.append("\n")
                wave_indent = "  " if section is not None else ""
                wave_style = "dim" if subwave.lower().startswith("table ") else "bold"
                out.append(f"{wave_indent}{subwave}\n", style=wave_style)

            row_indent = "    " if (section is not None and subwave is not None) else "  "
            for row in group_rows:
                row_ewar = _clean_ewar(row["ewar"])
                has_tail = bool(row["name"] or row["tier"] or row_ewar)
                out.append(row_indent)
                if count_w > 0:
                    cnt = _count(row)
                    out.append(f"{cnt:>{count_w}}", style="bold" if cnt else "dim")
                    out.append("  ")
                ship_class = row["ship_class"]
                cls_style = _SHIP_CLASS_STYLES.get(ship_class, "")
                out.append(f"{ship_class:<{class_w}}" if has_tail else ship_class, style=cls_style)
                label_chars = 0
                if row["name"]:
                    out.append("  ")
                    out.append(row["name"])
                    label_chars += len(row["name"])
                if row["tier"]:
                    out.append(" " if row["name"] else "  ")
                    badge = f"[{row['tier']}]"
                    out.append(badge, style=_TIER_STYLES.get(row["tier"].lower(), "cyan"))
                    label_chars += (1 if row["name"] else 0) + len(badge)
                if row_ewar:
                    if row["name"] or row["tier"]:
                        pad = max(2, name_w - label_chars + 2)
                    else:
                        pad = (name_w + 4) if name_w > 0 else 2
                    out.append(" " * pad)
                    out.append("EWAR: ", style="dim")
                    out.append(row_ewar, style=_ewar_style(row_ewar))
                out.append("\n")

    out.rstrip()
    return out


@dataclass(slots=True)
class Catalog:
    """Everything the TUI needs, loaded once at startup."""

    sites: list[Site]
    enemies: dict[int, list[sqlite3.Row]]
    meta: dict[str, str]


def load_catalog(path: str | PathLike[str] | None = None) -> Catalog:
    """Read all sites, enemies and meta from the database at ``path``."""
    conn = db.connect(path)
    try:
        return Catalog(
            sites=db.load_sites(conn),
            enemies=db.load_all_enemies(conn),
            meta=db.load_meta(conn),
        )
    finally:
        conn.close()


class CatalogApp(App[None]):
    """fzf-style browser over the catalog."""

    TITLE = "EVE Exploration Catalog"

    CSS = """
    Screen {
        layout: vertical;
    }
    #filter {
        margin: 0 1;
    }
    #table {
        height: 1fr;
        min-height: 5;
        margin: 0 1;
    }
    #status {
        height: 1;
        padding: 0 2;
        background: $panel;
        color: $text-muted;
    }
    #detail-pane {
        height: 50%;
        min-height: 3;
        padding: 0 2;
        background: $surface;
    }
    #detail {
        width: 1fr;
    }
    """

    BINDINGS = [
        Binding("ctrl+q", "quit", "Quit", priority=True),
        Binding("escape", "clear_or_quit", "Clear / quit"),
        Binding("enter", "toggle_detail", "Details", priority=True),
        Binding("up", "cursor_up", "Up", show=False),
        Binding("down", "cursor_down", "Down", show=False),
        Binding("ctrl+k", "cursor_up", "Up", show=False, priority=True),
        Binding("ctrl+j", "cursor_down", "Down", show=False, priority=True),
        Binding("pageup", "page_up", "Page up", show=False),
        Binding("pagedown", "page_down", "Page down", show=False),
        Binding("shift+up,alt+k", "detail_scroll_up", "Scroll detail up", show=False, priority=True),
        Binding("shift+down,alt+j", "detail_scroll_down", "Scroll detail", key_display="⇧↑/↓", priority=True),
        Binding("ctrl+b,alt+u", "detail_page_up", "Detail page up", show=False, priority=True),
        Binding("ctrl+f,alt+d", "detail_page_down", "Detail page down", show=False, priority=True),
        Binding("alt+up,ctrl+up", "grow_detail", "Resize panes", key_display="alt+↑/↓", priority=True),
        Binding("alt+down,ctrl+down", "shrink_detail", "Shrink detail pane", show=False, priority=True),
        Binding("alt+0", "reset_pane_split", "Reset pane split", show=False, priority=True),
        Binding("f1,question_mark", "help", "Help", key_display="F1", priority=True),
        Binding(
            "ctrl+r",
            "toggle_hidden",
            "Hidden",
            tooltip="Show or hide removed and unverified sites",
            priority=True,
        ),
    ]

    _MAIN_SCREEN_ACTIONS: frozenset[str] = frozenset(
        {
            "clear_or_quit",
            "cursor_down",
            "cursor_up",
            "detail_page_down",
            "detail_page_up",
            "detail_scroll_down",
            "detail_scroll_up",
            "grow_detail",
            "help",
            "page_down",
            "page_up",
            "reset_pane_split",
            "shrink_detail",
            "toggle_detail",
            "toggle_hidden",
        }
    )

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Disable main-screen shortcuts while a modal (such as the command palette) is open."""
        if self.screen_stack and isinstance(self.screen, ModalScreen) and action in self._MAIN_SCREEN_ACTIONS:
            return False
        return True

    def __init__(
        self,
        catalog: Catalog,
        *,
        show_hidden: bool = False,
        config_path: str | PathLike[str] | None = None,
    ) -> None:
        self._persist_config = False
        self._config_path = Path(config_path) if config_path is not None else None
        self._user_config = config.load_config(self._config_path)
        super().__init__()
        saved_theme = self._user_config.theme
        if saved_theme and saved_theme in self.available_themes:
            self.theme = saved_theme
        self._persist_config = True
        self.catalog = catalog
        self.sites: list[Site] = catalog.sites
        self.filtered: list[Site] = list(catalog.sites)
        self.show_hidden = show_hidden
        """Whether sites with a status in :data:`HIDDEN_STATUSES` are listed (toggled by ctrl+r)."""
        self._table_built = False
        self._shown_site_id: int | None = None
        self.detail_ratio: float = (
            self._user_config.detail_ratio if self._user_config.detail_ratio is not None else DEFAULT_DETAIL_RATIO
        )
        self._drag_origin_y: int = 0
        self._drag_origin_height: int = 0
        self._widths = compute_widths(120)
        self._resize_timer: Timer | None = None
        self._row_cache: dict[int, tuple[Text, ...]] = {}
        self._danger_cache: dict[tuple[int, str], Text] = {}
        self._type_cache: dict[str, Text] = {}
        built = catalog.meta.get("built_at") or catalog.meta.get("generated_at")
        self.sub_title = f"{len(self.sites)} sites" + (f" · built {built}" if built else "")

    def watch_theme(self, _old_theme: str, new_theme: str) -> None:
        """Persist theme selections made during the session."""
        if not self._persist_config or new_theme == self._user_config.theme:
            return
        self._user_config.theme = new_theme
        config.save_config(self._user_config, self._config_path)

    def get_system_commands(self, screen: Screen) -> Iterable[SystemCommand]:
        yield from super().get_system_commands(screen)
        yield SystemCommand(
            "Grow detail pane",
            "Make the bottom detail panel taller (alt+up / ctrl+up)",
            self.action_grow_detail,
        )
        yield SystemCommand(
            "Shrink detail pane",
            "Make the bottom detail panel shorter (alt+down / ctrl+down)",
            self.action_shrink_detail,
        )
        yield SystemCommand(
            "Reset pane split",
            "Restore the default 50/50 split between table and detail panel (alt+0)",
            self.action_reset_pane_split,
        )
        yield SystemCommand(
            "Toggle detail pane",
            "Show or hide the bottom detail panel (Enter)",
            self.action_toggle_detail,
        )

    # -- layout -----------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder=PLACEHOLDER, id="filter")
        yield DataTable(id="table", cursor_type="row", zebra_stripes=True)
        yield Static("", id="status")
        yield PaneSplitter(id="splitter")
        with VerticalScroll(id="detail-pane"):
            yield Static("", id="detail", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#table", DataTable)
        table.add_column("Name", key="name")
        table.add_column("Type", width=TYPE_WIDTH, key="type")
        table.add_column("Space", width=SPACE_WIDTH, key="space")
        table.add_column("Danger", key="danger")
        table.add_column("Enemies", key="enemies")
        table.add_column("Min ship", key="min_ship")
        self._widths = compute_widths(self.size.width or 120)
        self._apply_pane_layout()
        self._apply_filter("")
        self.query_one("#filter", Input).focus()

    def _available_pane_height(self) -> int:
        height = self.size.height or 40
        return max(0, height - _PANE_CHROME_ROWS)

    def _apply_pane_layout(self) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        if not pane.display:
            return
        pane.styles.height = compute_detail_height(self._available_pane_height(), self.detail_ratio)

    def _save_detail_ratio(self) -> None:
        if not self._persist_config:
            return
        self._user_config.detail_ratio = round(clamp_detail_ratio(self.detail_ratio), 3)
        config.save_config(self._user_config, self._config_path)

    # -- data -------------------------------------------------------------

    def _row_for(self, site: Site) -> tuple[Text, ...]:
        cached = self._row_cache.get(site.id)
        if cached is None:
            key = (site.danger, site.danger_label)
            danger = self._danger_cache.get(key)
            if danger is None:
                danger = self._danger_cache[key] = danger_cell(*key)
            kind = type_label(site)
            kind_cell = self._type_cache.get(kind)
            if kind_cell is None:
                kind_cell = self._type_cache[kind] = _cell(kind, "dim")
            widths = self._widths
            cached = self._row_cache[site.id] = (
                _cell(clip(site.name, widths.name)),
                kind_cell,
                _cell(space_label(site.space), "dim"),
                danger,
                _cell(clip(site.enemies, widths.enemies)),
                _cell(clip(site.min_ship, widths.min_ship)),
            )
        return cached

    def _apply_filter(self, text: str, *, force: bool = False) -> None:
        query = parse_query(text)
        candidates = [site for site in self.sites if query.matches(site)] if query.filters else self.sites
        ranked = [site for _score, site in rank(query.plain, candidates, key=_search_key)]
        if self.show_hidden or query.has_field("status"):
            # An explicit status: term overrides the default hiding.
            filtered, hidden = ranked, 0
        else:
            filtered = [site for site in ranked if site.status not in HIDDEN_STATUSES]
            hidden = len(ranked) - len(filtered)
        status = f"{len(filtered)} / {len(self.sites)} sites"
        if hidden:
            status += f" · {hidden} hidden (ctrl+r)"
        self.query_one("#status", Static).update(status)
        if not force and filtered == self.filtered and self._table_built:
            # Same rows in the same order (e.g. an operator-only token was
            # typed): skip the costly DataTable rebuild.
            return
        self.filtered = filtered
        table = self.query_one("#table", DataTable)
        table.clear()
        for site in filtered:
            table.add_row(*self._row_for(site), key=str(site.id))
        self._table_built = True
        table.move_cursor(row=0, column=0, scroll=True)
        self._show_detail(0)

    def _show_detail(self, row_index: int) -> None:
        detail = self.query_one("#detail", Static)
        pane = self.query_one("#detail-pane", VerticalScroll)
        if 0 <= row_index < len(self.filtered):
            site = self.filtered[row_index]
            detail.update(render_detail(site, self.catalog.enemies.get(site.id, [])))
            if site.id != self._shown_site_id:
                self._shown_site_id = site.id
                pane.scroll_home(animate=False)
        elif self.filtered:
            self._shown_site_id = None
            detail.update("")
            pane.scroll_home(animate=False)
        else:
            self._shown_site_id = None
            detail.update(Text("No sites match the filter.", style="dim italic"))
            pane.scroll_home(animate=False)

    # -- events -----------------------------------------------------------

    def on_input_changed(self, event: Input.Changed) -> None:
        self._apply_filter(event.value)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._show_detail(event.cursor_row)

    def on_resize(self, event: events.Resize) -> None:
        self._apply_pane_layout()
        # Debounce: terminals emit a burst of resizes while dragging.
        if self._resize_timer is not None:
            self._resize_timer.stop()
        self._resize_timer = self.set_timer(0.15, self._fit_columns)

    def on_pane_splitter_drag_started(self, event: PaneSplitter.DragStarted) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        self._drag_origin_y = event.screen_y
        self._drag_origin_height = pane.size.height or compute_detail_height(
            self._available_pane_height(), self.detail_ratio
        )

    def on_pane_splitter_drag_moved(self, event: PaneSplitter.DragMoved) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        if not pane.display:
            return
        available = self._available_pane_height()
        if available <= 0:
            return
        min_h, max_h = _detail_height_bounds(available)
        target = self._drag_origin_height + (self._drag_origin_y - event.screen_y)
        clamped = max(min_h, min(max_h, target))
        self.detail_ratio = clamp_detail_ratio(clamped / available)
        pane.styles.height = clamped

    def on_pane_splitter_drag_ended(self, event: PaneSplitter.DragEnded) -> None:
        self._save_detail_ratio()

    def on_pane_splitter_reset(self, event: PaneSplitter.Reset) -> None:
        self.action_reset_pane_split()

    def _fit_columns(self) -> None:
        """Re-clip the content columns if the terminal width changed."""
        self._resize_timer = None
        widths = compute_widths(self.size.width or 120)
        if widths == self._widths or not self._table_built:
            return
        self._widths = widths
        self._row_cache.clear()
        table = self.query_one("#table", DataTable)
        row = table.cursor_row
        self._apply_filter(self.query_one("#filter", Input).value, force=True)
        table.move_cursor(row=row, column=0)

    # -- actions ----------------------------------------------------------

    def action_cursor_up(self) -> None:
        self.query_one("#table", DataTable).action_cursor_up()

    def action_cursor_down(self) -> None:
        self.query_one("#table", DataTable).action_cursor_down()

    def action_page_up(self) -> None:
        self.query_one("#table", DataTable).action_page_up()

    def action_page_down(self) -> None:
        self.query_one("#table", DataTable).action_page_down()

    def action_detail_scroll_up(self) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        if pane.display:
            pane.scroll_relative(y=-_DETAIL_SCROLL_STEP, animate=False)

    def action_detail_scroll_down(self) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        if pane.display:
            pane.scroll_relative(y=_DETAIL_SCROLL_STEP, animate=False)

    def action_detail_page_up(self) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        if pane.display:
            pane.scroll_page_up(animate=False)

    def action_detail_page_down(self) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        if pane.display:
            pane.scroll_page_down(animate=False)

    def _resize_detail_by(self, direction: int) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        if not pane.display:
            return
        available = self._available_pane_height()
        if available <= 0:
            return
        min_h, max_h = _detail_height_bounds(available)
        current = compute_detail_height(available, self.detail_ratio)
        step = max(1, round(available * _DETAIL_RATIO_STEP))
        updated = max(min_h, min(max_h, current + direction * step))
        if updated == current:
            return
        self.detail_ratio = clamp_detail_ratio(updated / available)
        pane.styles.height = updated
        self._save_detail_ratio()

    def action_grow_detail(self) -> None:
        self._resize_detail_by(1)

    def action_shrink_detail(self) -> None:
        self._resize_detail_by(-1)

    def action_reset_pane_split(self) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        if not pane.display:
            return
        self.detail_ratio = DEFAULT_DETAIL_RATIO
        self._apply_pane_layout()
        self._save_detail_ratio()

    def action_toggle_detail(self) -> None:
        pane = self.query_one("#detail-pane", VerticalScroll)
        splitter = self.query_one("#splitter", PaneSplitter)
        pane.display = not pane.display
        splitter.display = pane.display
        if pane.display:
            self._apply_pane_layout()

    def action_toggle_hidden(self) -> None:
        self.show_hidden = not self.show_hidden
        self._apply_filter(self.query_one("#filter", Input).value)

    def action_clear_or_quit(self) -> None:
        filter_input = self.query_one("#filter", Input)
        if filter_input.value:
            filter_input.clear()
            filter_input.focus()
        else:
            self.exit()

    def action_help(self) -> None:
        self.notify(HELP_TEXT, title="Help", timeout=10, markup=False)


def _search_key(site: Site) -> str:
    return site.search_text


def run(db_path: str | PathLike[str] | None = None, *, show_hidden: bool = False) -> None:
    """Load the database and run the TUI.

    ``db_path`` falls back to ``$EXPO_CATALOG_DB`` and then the catalog bundled
    with the package (:data:`expo_catalog.db.PACKAGE_DB_PATH`). Exits with
    status 1 and a hint on stderr when the database is missing. ``show_hidden``
    starts with removed and unverified sites listed (the ``--all`` flag).
    """
    path = db.resolve_db_path(db_path)
    if not path.is_file():
        print(
            f"Database not found at {path} — run: {BUILD_COMMAND}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    CatalogApp(load_catalog(path), show_hidden=show_hidden).run()


# -- command line -------------------------------------------------------------


def _package_version() -> str:
    try:
        return metadata.version("expo-catalog")
    except metadata.PackageNotFoundError:
        return "unknown"


def build_parser() -> argparse.ArgumentParser:
    """Argument parser for the ``expo-catalog`` entry point."""
    parser = argparse.ArgumentParser(
        prog="expo-catalog",
        description="Browse every EVE Online cosmic signature and anomaly with fzf-style filtering.",
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        help=f"SQLite catalog to open (default: ${db.ENV_VAR} if set, else {db.DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="start with removed and unverified sites listed (ctrl+r toggles them in the TUI)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help=(
            "rebuild the catalog first: runs `python -m scraper refresh` (fetch → parse → build) "
            "in the source checkout; needs an editable install or `uv run`, exits 2 otherwise"
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_package_version()}")
    return parser


def refresh_catalog(repo_root: str | PathLike[str] | None = None) -> None:
    """Run the scraper pipeline in ``repo_root`` (default: :data:`expo_catalog.db.REPO_ROOT`).

    Only works from a source checkout (``uv run`` or an editable install): the
    pipeline writes the bundled database in place. Exits 2 when there is no
    ``scraper/`` package to run and 1 when the pipeline itself fails.
    """
    root = Path(repo_root) if repo_root is not None else db.REPO_ROOT
    if not (root / "scraper" / "__init__.py").is_file():
        print(
            f"Cannot refresh: {root} is not a source checkout (no scraper/ package). "
            "Installed copies pick up new data when reinstalled: uv tool upgrade expo-catalog",
            file=sys.stderr,
        )
        raise SystemExit(2)
    print("Refreshing catalog (fetch → parse → build)…", file=sys.stderr)
    result = subprocess.run([sys.executable, *REFRESH_COMMAND], cwd=root)
    if result.returncode != 0:
        print(f"Refresh failed: scraper exited with code {result.returncode}", file=sys.stderr)
        raise SystemExit(1)


def main(argv: Sequence[str] | None = None) -> None:
    """Entry point: parse flags, optionally refresh, then launch the TUI."""
    args = build_parser().parse_args(argv)
    if args.refresh:
        refresh_catalog()
    run(args.db, show_hidden=args.all)

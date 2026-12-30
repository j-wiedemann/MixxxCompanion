import copy
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QCursor, QImage, QPainter, QPalette
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QButtonGroup,
    QGroupBox,
    QLabel,
    QPushButton,
    QRadioButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

import automixxx_harmonic as harmonic
import automixxx_themes as themes
from automixxx_i18n import N_, _

HARMONIC_WHEEL_PATH = Path(__file__).resolve().parent / "assets" / "camelot-wheel.svg"
HARMONIC_COLOR_THEME = themes.THEMES["latenight"]
HARMONIC_MODE_LABELS = {
    "main": N_("Main (rel, dom, sub-dom)"),
    "compatible": N_("Compatible"),
    "energyBoost": N_("Energy Boost"),
    "compatibleAndEnergyBoost": N_("Compatible + Energy Boost"),
    "closeEnough": N_("Close Enough"),
    "semitone": N_("Semi-tone"),
    "wholeTone": N_("Whole Tone"),
}
HARMONIC_ARTWORK_ERROR = N_(
    "The harmonic wheel artwork could not be loaded. Other activities are still available."
)
SVG_NS = "http://www.w3.org/2000/svg"
HARMONIC_MASK_SIZE = 512
ET.register_namespace("", SVG_NS)


class HarmonicWheelWidget(QWidget):
    keyActivated = Signal(str)
    cleared = Signal()

    def __init__(self, path=None):
        super().__init__()
        self.path = Path(path) if path is not None else HARMONIC_WHEEL_PATH
        self.selected_key: Optional[str] = None
        self.focused_key: Optional[str] = None
        self.highlighted: set[str] = set()
        self.asset_error = False
        self._renderer: Optional[QSvgRenderer] = None
        self._svg_bytes = b""
        self._segments: dict[str, ET.Element] = {}
        self._viewbox = (0.0, 0.0, 1838.0, 1838.0)
        self._hit_masks: Optional[dict[str, QImage]] = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(280, 280)
        try:
            self._load_artwork()
        except (OSError, ET.ParseError, ValueError):
            self.asset_error = True
            self._renderer = None
            self._segments = {}

    @property
    def is_valid(self):
        return not self.asset_error and self._renderer is not None

    def _load_artwork(self):
        self._svg_bytes = self.path.read_bytes()
        root = ET.fromstring(self._svg_bytes)
        values = root.get("viewBox", "").replace(",", " ").split()
        if len(values) != 4:
            raise ValueError("Invalid SVG viewBox")
        self._viewbox = tuple(float(value) for value in values)
        if self._viewbox[2] <= 0 or self._viewbox[3] <= 0:
            raise ValueError("Invalid SVG viewBox")
        segments = {}
        for group in root.findall(f"{{{SVG_NS}}}g"):
            key = group.get("data-name")
            if key not in harmonic.CAMELOT_KEYS:
                continue
            path = group.find(f"{{{SVG_NS}}}path")
            if path is None or not path.get("d"):
                raise ValueError("Missing SVG segment")
            segments[key] = path
        if set(segments) != set(harmonic.CAMELOT_KEYS):
            raise ValueError("Incomplete SVG wheel")
        renderer = QSvgRenderer(QByteArray(self._svg_bytes))
        if not renderer.isValid():
            raise ValueError("Invalid SVG wheel")
        self._segments = segments
        self._renderer = renderer
        self.asset_error = False

    def sizeHint(self):
        return QSize(640, 640)

    def minimumSizeHint(self):
        return QSize(280, 280)

    def _target_rect(self):
        side = max(0.0, min(self.width(), self.height()) - 16.0)
        return QRectF((self.width() - side) / 2.0, (self.height() - side) / 2.0, side, side)

    def _render_state(self):
        if not self.is_valid:
            return
        root = ET.fromstring(self._svg_bytes)
        paths: dict[str, ET.Element] = {}
        for group in root.findall(f"{{{SVG_NS}}}g"):
            key = group.get("data-name")
            path = group.find(f"{{{SVG_NS}}}path")
            if key is not None and key in self._segments and path is not None:
                paths[key] = path
        selected_color = HARMONIC_COLOR_THEME.selection
        related_color = HARMONIC_COLOR_THEME.focus
        focus_color = HARMONIC_COLOR_THEME.selection_text
        for key, path in paths.items():
            styles = []
            if key in self.highlighted:
                selected = key == self.selected_key
                styles.append(f"fill:{selected_color if selected else related_color}")
                if not selected:
                    styles.append("fill-opacity:0.68")
            if key == self.focused_key and self.hasFocus():
                styles.extend((f"stroke:{focus_color}", "stroke-width:12"))
            if styles:
                path.set("style", ";".join(styles))
        renderer = QSvgRenderer(QByteArray(ET.tostring(root, encoding="utf-8")))
        if renderer.isValid():
            self._renderer = renderer
        self.update()

    def set_highlights(self, selected_key, keys):
        if selected_key not in harmonic.CAMELOT_KEYS:
            raise ValueError("Unknown Camelot key")
        self.selected_key = selected_key
        self.focused_key = selected_key
        self.highlighted = set(keys)
        self._render_state()

    def clear(self):
        self.selected_key = None
        self.focused_key = None
        self.highlighted = set()
        self._render_state()

    def set_focused_key(self, key):
        if key is not None and key not in harmonic.CAMELOT_KEYS:
            raise ValueError("Unknown Camelot key")
        self.focused_key = key
        self._render_state()

    def theme_changed(self):
        self._render_state()

    def refresh_translation(self):
        self.setAccessibleName(_("Harmonic wheel"))
        self.setAccessibleDescription(_(
            "Use the arrow keys to choose a key, Enter or Space to select it, "
            "and Escape to clear the selection."))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer = self._renderer
        if not self.asset_error and renderer is not None:
            renderer.render(painter, self._target_rect())
        else:
            painter.fillRect(
                self.rect(), self.palette().color(QPalette.ColorRole.Window))
        painter.end()
        super().paintEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._render_state()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._render_state()

    def _ensure_hit_masks(self):
        if self._hit_masks is not None or not self.is_valid:
            return
        viewbox = "{:g} {:g} {:g} {:g}".format(*self._viewbox)
        masks = {}
        for key in harmonic.CAMELOT_KEYS:
            path = copy.deepcopy(self._segments[key])
            path.attrib.pop("class", None)
            path.attrib.pop("style", None)
            path.set("fill", "#ffffff")
            root = ET.Element(f"{{{SVG_NS}}}svg", {"viewBox": viewbox})
            root.append(path)
            renderer = QSvgRenderer(QByteArray(ET.tostring(root, encoding="utf-8")))
            if not renderer.isValid():
                raise ValueError("Invalid SVG segment")
            image = QImage(
                HARMONIC_MASK_SIZE, HARMONIC_MASK_SIZE,
                QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            renderer.render(
                painter, QRectF(0, 0, HARMONIC_MASK_SIZE, HARMONIC_MASK_SIZE))
            painter.end()
            masks[key] = image
        self._hit_masks = masks

    def hit_key(self, position):
        target = self._target_rect()
        if not self.is_valid or not target.contains(position):
            return None
        try:
            self._ensure_hit_masks()
        except (ET.ParseError, ValueError):
            return None
        x = min(HARMONIC_MASK_SIZE - 1, max(0, int(
            (position.x() - target.x()) / target.width() * HARMONIC_MASK_SIZE)))
        y = min(HARMONIC_MASK_SIZE - 1, max(0, int(
            (position.y() - target.y()) / target.height() * HARMONIC_MASK_SIZE)))
        hit_masks = self._hit_masks
        if hit_masks is None:
            return None
        for key in harmonic.WHEEL_KEYS:
            if hit_masks[key].pixelColor(x, y).alpha() > 32:
                return key
        return None

    def key_center(self, key):
        renderer = self._renderer
        if key not in harmonic.CAMELOT_KEYS or self.asset_error or renderer is None:
            raise ValueError("Unknown Camelot key")
        bounds = renderer.boundsOnElement(f"_{key}")
        if bounds.isEmpty():
            raise ValueError("Unknown SVG segment")
        return bounds.center()

    def widget_point(self, point):
        target = self._target_rect()
        x, y, width, height = self._viewbox
        return QPointF(
            target.x() + (point.x() - x) / width * target.width(),
            target.y() + (point.y() - y) / height * target.height())

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            key = self.hit_key(event.position())
            if key is not None:
                self.set_focused_key(key)
                self.keyActivated.emit(key)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and self.hit_key(event.position()) is not None):
            self.clear()
            self.cleared.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        key = self.hit_key(event.position())
        self.setCursor(QCursor(
            Qt.CursorShape.PointingHandCursor if key is not None
            else Qt.CursorShape.ArrowCursor))
        self.setToolTip(key or "")
        event.accept()

    def leaveEvent(self, event):
        self.unsetCursor()
        self.setToolTip("")
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if not self.is_valid:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Down,
                   Qt.Key.Key_Left, Qt.Key.Key_Up):
            delta = 1 if key in (Qt.Key.Key_Right, Qt.Key.Key_Down) else -1
            if self.focused_key is None:
                index = 0 if delta > 0 else len(harmonic.WHEEL_KEYS) - 1
            else:
                index = (harmonic.WHEEL_KEYS.index(self.focused_key) + delta) % len(
                    harmonic.WHEEL_KEYS)
            self.set_focused_key(harmonic.WHEEL_KEYS[index])
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            selected = self.focused_key or self.selected_key or harmonic.WHEEL_KEYS[0]
            self.set_focused_key(selected)
            self.keyActivated.emit(selected)
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            self.clear()
            self.cleared.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class HarmonicWheelPage(QWidget):
    def __init__(self):
        super().__init__()
        self.selected_key: Optional[str] = None
        self.mode = harmonic.DEFAULT_MODE
        self.highlighted_keys: tuple[str, ...] = ()
        self.description = QLabel()
        self.description.setWordWrap(True)
        self.clear_button = QPushButton()
        self.wheel = HarmonicWheelWidget()

        self.mode_box = QGroupBox()
        mode_layout = QVBoxLayout(self.mode_box)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons = {}
        for index, mode in enumerate(harmonic.MODES):
            button = QRadioButton()
            self.mode_group.addButton(button, index)
            self.mode_buttons[mode] = button
            mode_layout.addWidget(button)
        mode_layout.addStretch(1)
        self.mode_group.button(
            harmonic.MODES.index(harmonic.DEFAULT_MODE)).setChecked(True)

        self.details_box = QGroupBox()
        details_layout = QVBoxLayout(self.details_box)
        self.selected_label = QLabel()
        self.selected_label.setWordWrap(True)
        self.selected_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.highlighted_label = QLabel()
        self.highlighted_label.setWordWrap(True)
        self.highlighted_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        details_layout.addWidget(self.selected_label)
        details_layout.addWidget(self.highlighted_label)
        details_layout.addWidget(
            self.clear_button, 0, Qt.AlignmentFlag.AlignRight)
        details_layout.addStretch(1)

        self.right_panel = QSplitter(Qt.Orientation.Vertical)
        self.right_panel.addWidget(self.mode_box)
        self.right_panel.addWidget(self.details_box)
        self.right_panel.setStretchFactor(0, 1)
        self.right_panel.setStretchFactor(1, 1)
        self.right_panel.setSizes([320, 320])
        content = QSplitter(Qt.Orientation.Horizontal)
        content.addWidget(self.wheel)
        content.addWidget(self.right_panel)
        content.setStretchFactor(0, 1)
        content.setSizes([760, 360])
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.description)
        layout.addWidget(self.error_label)
        layout.addWidget(content, 1)
        self.retranslate()

    def set_mode_index(self, index):
        self.set_mode(harmonic.MODES[index])

    def set_mode(self, mode):
        if mode not in harmonic.MODES:
            raise ValueError("Unknown harmonic mode")
        self.mode = mode
        self.mode_group.button(harmonic.MODES.index(mode)).setChecked(True)
        if self.selected_key is not None:
            self._update_highlights()
        self.render_details()

    def _update_highlights(self):
        selected_key = self.selected_key
        if selected_key is None:
            return
        self.highlighted_keys = harmonic.relationships.highlighted_keys(
            selected_key, self.mode)
        self.wheel.set_highlights(selected_key, self.highlighted_keys)

    def select_key(self, key):
        if not self.wheel.is_valid:
            return
        keys = harmonic.relationships.highlighted_keys(key, self.mode)
        self.selected_key = key
        self.highlighted_keys = keys
        self.wheel.set_highlights(key, keys)
        self.render_details()

    def clear_selection(self):
        self.selected_key = None
        self.highlighted_keys = ()
        self.wheel.clear()
        self.render_details()

    def render_details(self):
        valid = self.wheel.is_valid
        self.mode_box.setEnabled(valid)
        self.wheel.setEnabled(valid)
        self.clear_button.setEnabled(valid and self.selected_key is not None)
        self.error_label.setVisible(not valid)
        self.error_label.setText("" if valid else _(HARMONIC_ARTWORK_ERROR))
        if self.selected_key is None:
            self.selected_label.setText(_("No key selected."))
            self.highlighted_label.setText(_(
                "Click a key on the wheel, or use the arrow keys and Enter."))
            return
        quality = (_("minor") if harmonic.relationships.is_minor(self.selected_key)
                   else _("major"))
        self.selected_label.setText(_("{camelot} — {pitch} {quality}").format(
            camelot=self.selected_key,
            pitch=harmonic.relationships.pitch_name(self.selected_key),
            quality=quality))
        self.highlighted_label.setText(_("Highlighted keys: {keys}").format(
            keys=", ".join(self.highlighted_keys)))

    def retranslate(self):
        self.description.setText(_(
            "Explore harmonic mixing offline. Click a key to highlight relationships "
            "for the selected mode. This reference is independent of the playlist "
            "optimizer's cost model."))
        self.mode_box.setTitle(_("Relationship mode"))
        self.clear_button.setText(_("Clear"))
        self.details_box.setTitle(_("Key details"))
        for mode, button in self.mode_buttons.items():
            button.setText(_(HARMONIC_MODE_LABELS[mode]))
        self.wheel.refresh_translation()
        self.render_details()

    def theme_changed(self, _name):
        self.wheel.theme_changed()

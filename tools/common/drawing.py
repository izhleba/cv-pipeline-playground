"""Shared drawing helpers for the visualization tools."""

from typing import Sequence, Tuple

import cv2
import numpy as np
from numpy.typing import NDArray


Color = Tuple[int, int, int]

FONT = cv2.FONT_HERSHEY_SIMPLEX
FONT_SCALE = 0.45
FONT_THICKNESS = 1
LABEL_PADDING = 3
BOX_THICKNESS = 2
WHITE = (255, 255, 255)

# Fixed-point bits for sub-pixel drawing in OpenCV.
SHIFT_BITS = 4

# Golden ratio step spreads the hues of neighbor IDs far apart.
HUE_STEP = 0.618033988749895


def draw_labeled_box(frame: NDArray[np.uint8], bbox: Sequence[int],
                     label: str, color: Color,
                     text_color: Color = WHITE) -> None:
    """Draw a box [x, y, w, h] with a filled label above it."""
    x, y, w, h = (int(value) for value in bbox)
    cv2.rectangle(frame, (x, y), (x + w - 1, y + h - 1), color,
                  BOX_THICKNESS)

    (text_w, text_h), baseline = cv2.getTextSize(label, FONT, FONT_SCALE,
                                                 FONT_THICKNESS)
    label_h = text_h + baseline + 2 * LABEL_PADDING
    # Put the label above the box, or inside it at the top of the frame.
    top = y - label_h if y >= label_h else y
    cv2.rectangle(frame, (x, top),
                  (x + text_w + 2 * LABEL_PADDING, top + label_h),
                  color, cv2.FILLED)
    cv2.putText(frame, label,
                (x + LABEL_PADDING, top + LABEL_PADDING + text_h),
                FONT, FONT_SCALE, text_color, FONT_THICKNESS, cv2.LINE_AA)


def draw_text_block(frame: NDArray[np.uint8], lines: Sequence[str],
                    x: int, y: int, color: Color,
                    text_color: Color = WHITE,
                    align_right: bool = False) -> None:
    """Draw lines of text on a filled box with its top corner at (x, y).

    With align_right, (x, y) is the top-right corner of the box.
    """
    sizes = [cv2.getTextSize(line, FONT, FONT_SCALE, FONT_THICKNESS)
             for line in lines]
    line_h = max(h + baseline for (_, h), baseline in sizes)
    box_w = max(w for (w, _), _ in sizes) + 2 * LABEL_PADDING
    box_h = len(lines) * (line_h + LABEL_PADDING) + LABEL_PADDING
    left = x - box_w if align_right else x
    cv2.rectangle(frame, (left, y), (left + box_w, y + box_h), color,
                  cv2.FILLED)
    for number, line in enumerate(lines):
        baseline_y = y + (number + 1) * (line_h + LABEL_PADDING) - 2
        cv2.putText(frame, line, (left + LABEL_PADDING, baseline_y), FONT,
                    FONT_SCALE, text_color, FONT_THICKNESS, cv2.LINE_AA)


def id_color(object_id: int) -> Color:
    """Return a stable, bright BGR color for an ID."""
    hue = int((object_id * HUE_STEP % 1.0) * 180)
    hsv = np.array([[[hue, 220, 255]]], dtype=np.uint8)
    b, g, r = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)[0, 0]
    return int(b), int(g), int(r)


def to_fixed(value: float) -> int:
    return int(round(value * (1 << SHIFT_BITS)))


class FadeLayer:
    """Collects semi-transparent lines and blends them into a frame once.

    Each pixel keeps the color and alpha of the last line drawn over it,
    so joints between line segments do not get darker. Draw old lines
    first and new lines last.
    """

    def __init__(self, frame: NDArray[np.uint8]) -> None:
        self.frame = frame
        self.colors = np.zeros_like(frame)
        self.alpha = np.zeros(frame.shape[:2], dtype=np.uint8)

    def line(self, start: Tuple[float, float], end: Tuple[float, float],
             color: Color, thickness: int, alpha: float) -> None:
        """Add a line. alpha 1.0 is solid, 0.0 is invisible."""
        p1 = (to_fixed(start[0]), to_fixed(start[1]))
        p2 = (to_fixed(end[0]), to_fixed(end[1]))
        cv2.line(self.colors, p1, p2, color, thickness, cv2.LINE_8,
                 SHIFT_BITS)
        cv2.line(self.alpha, p1, p2, int(round(alpha * 255)), thickness,
                 cv2.LINE_AA, SHIFT_BITS)

    def apply(self) -> None:
        alpha = self.alpha[:, :, None].astype(np.float32) / 255.0
        blended = self.frame * (1.0 - alpha) + self.colors * alpha
        self.frame[:] = blended.astype(np.uint8)

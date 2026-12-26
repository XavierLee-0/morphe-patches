#!/usr/bin/env python3
"""Apply this fork's custom changes onto a vanilla upstream tree.

Instead of replaying a text diff (git apply --3way), each custom change is
declared as a semantic edit (insert after an anchor line / replace a line)
that is applied to the vanilla upstream file. This survives upstream drift:
an anchored insert keeps working even when surrounding lines change, and a
failed edit is reported explicitly instead of producing conflict markers.

Every edit must apply exactly once. The script is idempotent: if the change
marker is already present the edit is skipped, so it can run on an already
customized tree without duplicating anything.

Usage:
    python scripts/apply_custom_changes.py            # apply edits
    python scripts/apply_custom_changes.py --check    # verify edits are present, change nothing

Exit codes: 0 = all edits applied (or already present), 1 = one or more edits failed.
"""

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


class Edit:
    def __init__(self, path, marker, edits):
        self.path = path
        self.marker = marker  # substring that proves the change is already applied
        self.edits = edits    # list of ("insert_after"|"insert_before"|"replace", anchor, payload)
        self.payload = edits  # alias


def load(path):
    p = REPO / path
    # newline='' keeps the file's own line endings inside the returned string.
    with p.open("r", encoding="utf-8", errors="strict", newline="") as f:
        return f.read(), p


def detect_eol(text):
    return "\r\n" if "\r\n" in text[:4096] else "\n"


def join_lines(lines, eol):
    return "".join(line + eol for line in lines)


def apply_edit(text, kind, anchor, payload, edit_id):
    """Apply one edit to text. anchor is a regex matched per line;
    payload is a list of full lines (without trailing newline)."""
    eol = detect_eol(text)
    lines = text.split(eol)
    # A trailing newline produces a final empty element; remember and restore it.
    had_trailing_newline = lines and lines[-1] == ""
    if had_trailing_newline:
        lines = lines[:-1]

    flags = 0
    hits = [i for i, line in enumerate(lines) if re.search(anchor, line, flags)]
    if len(hits) != 1:
        return None, f"{edit_id}: anchor matched {len(hits)} lines (need exactly 1): /{anchor}/"

    i = hits[0]
    matched_trimmed = lines[i].strip()
    if kind == "insert_after":
        lines[i + 1:i + 1] = payload
    elif kind == "insert_before":
        lines[i:i] = payload
    elif kind == "replace":
        # "{ANCHOR}" placeholder in the payload is replaced by the matched
        # line — keeps upstream's evolving signature instead of hardcoding it.
        lines[i:i + 1] = [line.replace("{ANCHOR}", matched_trimmed) for line in payload]
    elif kind == "insert_switch_prefs_after":
        # Insert SwitchPreference entries after the anchor line, mirroring the
        # anchor line's style: standalone statements (v2.6.0-:
        # `preferences += SwitchPreference(...)`) or elements of a
        # PreferenceCategory setOf(...) (v2.7.0+: `SwitchPreference(...),`).
        indent = lines[i][: len(lines[i]) - len(lines[i].lstrip())]
        if matched_trimmed.startswith("preferences += SwitchPreference("):
            new_lines = [f'{indent}preferences += SwitchPreference("{key}", summary = true)' for key in payload]
        elif matched_trimmed.startswith("SwitchPreference("):
            new_lines = [f'{indent}SwitchPreference("{key}", summary = true),' for key in payload]
        else:
            return None, f"{edit_id}: unrecognized SwitchPreference line style: {matched_trimmed!r}"
        lines[i + 1:i + 1] = new_lines
    else:
        return None, f"{edit_id}: unknown edit kind {kind}"

    if had_trailing_newline:
        lines.append("")
    return eol.join(lines), None


# ---------------------------------------------------------------------------
# Custom changes, one Edit per file. Anchors are regexes matched per line;
# keep them as narrow as possible while still being stable across versions.
# ---------------------------------------------------------------------------

SWIPE_KEY = "morphe_miniplayer_minimal_disable_swipe_gestures"
DRAG_KEY = "morphe_miniplayer_minimal_disable_drag"

EDITS = [
    Edit(
        path="extensions/youtube/src/main/java/app/morphe/extension/youtube/patches/MinimalMiniplayerPatch.java",
        marker="SWIPE_GESTURES_ENABLED",
        edits=[
            (
                "insert_after",
                r"^\s*private static boolean barAtTop;",
                [
                    "",
                    "    /**",
                    "     * Whether the bar answers vertical swipes: moving it between the bottom and the top of",
                    "     * the screen, and closing it with a swipe down. The close button always stays available.",
                    "     */",
                    "    private static final boolean SWIPE_GESTURES_ENABLED =",
                    "            !Settings.MINIPLAYER_MINIMAL_DISABLE_SWIPE_GESTURES.get();",
                ],
            ),
            (
                "insert_after",
                r"final float draggedUp = downY - event\.getRawY\(\);",
                [
                    "                            final boolean draggedVertically = Math.abs(draggedUp) > slop;",
                ],
            ),
            (
                "replace",
                r"^\s*if \(-draggedUp > slop && !barAtTop\) \{$",
                [
                    "                            if (draggedVertically && !SWIPE_GESTURES_ENABLED) {",
                    "                                // Swipe gestures are turned off, a vertical drag does nothing.",
                    "                                // The bar is dismissed with its close button instead.",
                    "                            } else if (-draggedUp > slop && !barAtTop) {",
                ],
            ),
            (
                "replace",
                r"^\s*\} else if \(Math\.abs\(draggedUp\) > slop\) \{$",
                [
                    "                            } else if (draggedVertically && !Settings.MINIPLAYER_MINIMAL_DISABLE_DRAG.get()) {",
                ],
            ),
        ],
    ),
    Edit(
        path="extensions/youtube/src/main/java/app/morphe/extension/youtube/settings/Settings.java",
        marker=SWIPE_KEY,
        edits=[
            (
                "replace",
                r"^\s*public static final BooleanSetting MINIPLAYER_SWIPE_UP_EXPAND = .*\);$",
                [
                    "{ANCHOR}",
                    "    public static final BooleanSetting MINIPLAYER_MINIMAL_DISABLE_SWIPE_GESTURES = new BooleanSetting(\"" + SWIPE_KEY + "\", FALSE, true, new MiniplayerMinimalBarAvailability());",
                    "    public static final BooleanSetting MINIPLAYER_MINIMAL_DISABLE_DRAG = new BooleanSetting(\"" + DRAG_KEY + "\", FALSE, true, new MiniplayerMinimalBarAvailability());",
                ],
            ),
        ],
    ),
    Edit(
        path="patches/src/main/kotlin/app/morphe/patches/youtube/layout/miniplayer/MiniplayerPatch.kt",
        marker=SWIPE_KEY,
        edits=[
            (
                "insert_switch_prefs_after",
                r'SwitchPreference\("morphe_miniplayer_disable_drag_and_drop"',
                [SWIPE_KEY, DRAG_KEY],
            ),
        ],
    ),
]

STRINGS_BLOCK = {
    "patches/src/main/resources/addresources/values/youtube/strings.xml": [
        '    <string name="morphe_miniplayer_minimal_disable_swipe_gestures_title">Disable swipe gestures</string>',
        '    <string name="morphe_miniplayer_minimal_disable_swipe_gestures_summary">Disables swiping the minimal bar between the bottom and the top of the screen, and dismissing it by swiping down</string>',
    ],
    "patches/src/main/resources/addresources/values-zh-rCN/youtube/strings.xml": [
        '  <string name="morphe_miniplayer_minimal_disable_swipe_gestures_title">禁用滑动手势</string>',
        '  <string name="morphe_miniplayer_minimal_disable_swipe_gestures_summary">禁用在屏幕底部和顶部之间滑动调整 Minimal 迷你播放器的位置，以及下滑关闭</string>',
    ],
    "patches/src/main/resources/addresources/values-zh-rTW/youtube/strings.xml": [
        '  <string name="morphe_miniplayer_minimal_disable_swipe_gestures_title">停用滑動手勢</string>',
        '  <string name="morphe_miniplayer_minimal_disable_swipe_gestures_summary">停用在螢幕底部和頂部之間滑動調整 Minimal 迷你播放器的位置，以及下滑關閉</string>',
    ],
}
DRAG_STRINGS_BLOCK = {
    "patches/src/main/resources/addresources/values/youtube/strings.xml": [
        '    <string name="morphe_miniplayer_minimal_disable_drag_title">Disable dragging the miniplayer bar</string>',
        '    <string name="morphe_miniplayer_minimal_disable_drag_summary">The bar no longer follows vertical drags between the bottom and the top of the screen. Swipe up to expand and swipe down to dismiss still work.</string>',
    ],
    "patches/src/main/resources/addresources/values-zh-rCN/youtube/strings.xml": [
        '  <string name="morphe_miniplayer_minimal_disable_drag_title">禁用拖动迷你播放器栏</string>',
        '  <string name="morphe_miniplayer_minimal_disable_drag_summary">栏不再跟随手指在屏幕底部与顶部之间拖动。上滑展开和下滑收起仍然可用。</string>',
    ],
    "patches/src/main/resources/addresources/values-zh-rTW/youtube/strings.xml": [
        '  <string name="morphe_miniplayer_minimal_disable_drag_title">禁用拖動迷你播放器欄</string>',
        '  <string name="morphe_miniplayer_minimal_disable_drag_summary">欄不再跟隨手指在螢幕底部與頂部之間拖動。上滑展開和下滑收起仍然可用。</string>',
    ],
}
for path, block in STRINGS_BLOCK.items():
    EDITS.append(Edit(
        path=path,
        marker="morphe_miniplayer_minimal_disable_swipe_gestures_title",
        edits=[("insert_after", r'morphe_miniplayer_disable_drag_and_drop_summary"', block)],
    ))
for path, block in DRAG_STRINGS_BLOCK.items():
    EDITS.append(Edit(
        path=path,
        marker="morphe_miniplayer_minimal_disable_drag_title",
        edits=[("insert_after", r'morphe_miniplayer_disable_horizontal_drag_title"', block)],
    ))

README_BLOCK = [
    "&nbsp;",
    "## 🔧 Custom changes (this fork)",
    "",
    "This repository tracks upstream [MorpheApp/morphe-patches](https://github.com/MorpheApp/morphe-patches) releases and adds custom features on top. The history is organized as upstream baseline commits followed by our custom commits, so diffing against the latest `Upstream MorpheApp/morphe-patches ...` commit always shows exactly what differs from vanilla.",
    "",
    "Current custom features:",
    "",
    "- **Disable swipe gestures for the Minimal / Minimal 2 miniplayer** — vertical swipe handling (drag the bar, swipe-to-expand, swipe-to-dismiss) can be turned off entirely.",
    "- **Disable dragging the miniplayer bar** — finer-grained option: the bar no longer follows vertical drags between the bottom and the top of the screen, while swipe-up-to-expand and swipe-down-to-dismiss keep working.",
    "",
    "Releases are built by GitHub Actions and can be added as a custom patch source in Morphe Manager. A daily *Sync upstream* workflow re-applies our custom changes onto each new upstream stable release; if the merge conflicts, it fails on purpose and opens an issue for a manual merge.",
    "",
]
EDITS.append(Edit(
    path="README.md",
    marker="Custom changes (this fork)",
    edits=[("insert_after", r"dates, can be found in the Git history\.", README_BLOCK)],
))


def main():
    check_only = "--check" in sys.argv
    failures = []
    for edit in EDITS:
        text, p = load(edit.path)
        if edit.marker in text:
            print(f"  SKIP (already applied): {edit.path}")
            continue
        if check_only:
            failures.append(f"{edit.path}: marker '{edit.marker}' not found")
            continue
        for n, (kind, anchor, payload) in enumerate(edit.edits):
            edit_id = f"{edit.path} [edit {n + 1}/{len(edit.edits)}]"
            new_text, error = apply_edit(text, kind, anchor, payload, edit_id)
            if error:
                failures.append(error)
                break
            text = new_text
        else:
            with p.open("w", encoding="utf-8", newline="") as f:
                f.write(text)
            print(f"  APPLIED: {edit.path} ({len(edit.edits)} edits)")

    if failures:
        print("\nFAILED edits:", file=sys.stderr)
        for f in failures:
            print(f"  - {f}", file=sys.stderr)
        print("\nCustom changes did NOT apply cleanly. Upstream probably restructured "
              "the anchored code; update the anchors in scripts/apply_custom_changes.py.",
              file=sys.stderr)
        return 1
    if not check_only:
        print("\nAll custom changes applied.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

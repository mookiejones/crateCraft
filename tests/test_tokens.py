"""Checks that the page uses the token sheet and that text pairs are measured.

The cases read static files. They do not start a server or open a library.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "static" / "index.html"
APP_CSS = ROOT / "static" / "app.css"
APP_JS = ROOT / "static" / "app.js"
TOKENS = ROOT / "static" / "tokens.css"

# A CSS hex color. The digits must include a decimal digit so an id such
# as #reload is not treated as a color. The match must not continue into
# a longer identifier.
HEX_COLOR = re.compile(
    r"#(?=[0-9a-fA-F]*[0-9])(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})(?![0-9a-fA-F])"
)
QUOTED_HEX = re.compile(
    r"""['"](#(?=[0-9a-fA-F]*[0-9])(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8}))['"]"""
)
TOKEN_DECL = re.compile(r"(--[A-Za-z0-9-]+)\s*:\s*(#[0-9A-Fa-f]{6})\b")
SRC = ROOT / "src"
MUI_THEME = SRC / "lib" / "ui" / "mui-theme.ts"
# Serato cue/loop data on the waveform fixture, not page chrome.
SERATO_MARKER_HEX = {
    "#CC0000",
    "#27AAE1",
    # Serato DJ Pro GUI pads 1–8 (tokens.css --cue-slot-N).
    "#C02626",
    "#F8821A",
    "#173BA2",
    "#FAC313",
    "#1FAD26",
    "#CE359E",
    "#1DBEBD",
    "#6823B6",
}
THEME_TO_TOKEN = {
    "bg": "--color-bg",
    "paper": "--color-card",
    "text": "--color-text",
    "muted": "--color-text-muted",
    "border": "--color-border",
    "primary": "--color-primary",
    "danger": "--color-danger",
    "onPrimary": "--color-on-primary",
}


def src_page_text() -> str:
    """Join the page TypeScript that esbuild bundles.

    Test files and Storybook stories stay out. React's production
    runtime still names ``innerHTML`` and ``marginTop``, so XSS and
    color contracts are checked here instead of in ``static/app.js``.

    Returns:
        Concatenated ``src/**/*.ts`` and ``src/**/*.tsx`` that are not
        tests or stories.
    """
    chunks: list[str] = []
    for path in sorted(SRC.rglob("*")):
        if path.suffix not in {".ts", ".tsx"}:
            continue
        if ".test." in path.name or ".stories." in path.name:
            continue
        if path.relative_to(SRC).parts[0] == "tests":
            continue
        chunks.append(path.read_text(encoding="utf-8"))
    return "\n".join(chunks)

def _channel(value: float) -> float:
    """Convert one sRGB channel to linear light.

    Args:
        value: Channel from 0 to 255.

    Returns:
        The linearized channel used by the WCAG luminance formula.
    """
    unit = value / 255
    if unit <= 0.04045:
        return unit / 12.92
    return ((unit + 0.055) / 1.055) ** 2.4


def _rgb(color: str) -> tuple[int, int, int]:
    """Parse a #rrggbb color.

    Args:
        color: Six-digit hex color with a leading hash.

    Returns:
        Red, green, and blue from 0 to 255.
    """
    return (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16))


def contrast(foreground: str | tuple[float, float, float], background: str | tuple[float, float, float]) -> float:
    """Return the WCAG contrast ratio of two colors.

    The ratio is not rounded. Callers that print it round for display.

    Args:
        foreground: ``#rrggbb`` or a red/green/blue triple in 0..255.
        background: ``#rrggbb`` or a red/green/blue triple in 0..255.

    Returns:
        The ratio, from 1 to 21. Higher is easier to read.
    """
    def luminance(color: str | tuple[float, float, float]) -> float:
        red, green, blue = _rgb(color) if isinstance(color, str) else color
        return 0.2126 * _channel(red) + 0.7152 * _channel(green) + 0.0722 * _channel(blue)

    lighter = max(luminance(foreground), luminance(background))
    darker = min(luminance(foreground), luminance(background))
    return (lighter + 0.05) / (darker + 0.05)


def token_colors(text: str) -> dict[str, str]:
    """Return hex custom properties declared in a token sheet.

    Args:
        text: CSS source.

    Returns:
        Map of custom property name to lowercase #rrggbb. Later
        declarations replace earlier ones of the same name.
    """
    found: dict[str, str] = {}
    for name, value in TOKEN_DECL.findall(text):
        found[name] = value.lower()
    return found


def colorway_tokens(text: str, colorway: str) -> dict[str, str]:
    """Return hex tokens for one colorway.

    ``:root`` is Serato-like. A later ``html[data-colorway]`` block
    overrides those names.

    Args:
        text: CSS source.
        colorway: Saved colorway id.

    Returns:
        Map of custom property name to lowercase #rrggbb.
    """
    merged: dict[str, str] = {}
    stripped = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    for selector, body in re.findall(r"([^{]+)\{([^}]+)\}", stripped):
        if selector.strip() == ":root" or f'data-colorway="{colorway}"' in selector:
            merged.update(token_colors(body))
    return merged


def theme_palettes(text: str) -> dict[str, dict[str, str]]:
    """Return COLORWAY_PALETTES hex fields from the theme map.

    Args:
        text: ``mui-theme.ts`` source.

    Returns:
        Colorway id to field name to lowercase #rrggbb.
    """
    found: dict[str, dict[str, str]] = {}
    for name in ("serato-like", "dark-club", "light", "classic"):
        match = re.search(
            rf'(?:"{re.escape(name)}"|{re.escape(name)}): \{{([^}}]+)\}}',
            text,
        )
        if match is None:
            continue
        fields: dict[str, str] = {}
        for field, value in re.findall(r'(\w+): "(#[0-9A-Fa-f]+)"', match.group(1)):
            if field in THEME_TO_TOKEN:
                fields[field] = value.lower()
        found[name] = fields
    return found


class TokenSheetTests(unittest.TestCase):
    """Check the link order and that stylesheets do not keep raw colors."""

    def test_page_links_tokens_before_app_css(self) -> None:
        """Load tokens.css before app.css.

        The alias block in app.css reads the tokens. A later link would
        leave the aliases unset on the first paint. The check is the
        source order of the two link tags.

        Returns:
            None. The test fails if either link is missing or app.css is first.
        """
        page = INDEX.read_text(encoding="utf-8")
        tokens_at = page.index('href="/tokens.css"')
        app_at = page.index('href="/app.css"')
        self.assertLess(tokens_at, app_at)

    def test_short_viewport_hides_the_wizard_art(self) -> None:
        """Hide the setup illustration below a 600px-tall window.

        The query is ``max-height: 599px``, so 600px still shows the art.
        ``display: none`` is the hide. Removing the query, or changing
        599px, fails this test.

        Returns:
            None. The test fails if the media rule or its threshold changes.
        """
        text = APP_CSS.read_text(encoding="utf-8")
        rule = (
            "@media (max-height: 599px) {\n"
            "  .wizard-art:not([hidden]) {\n"
            "    display: none;\n"
            "  }\n"
            "}"
        )
        self.assertIn(rule, text)
        self.assertEqual(text.count("max-height: 599px"), 1)

    def test_app_css_has_no_raw_hex_colors(self) -> None:
        """Keep every color in app.css on a token or a color-mix.

        A raw #rrggbb or an rgba() value would bypass the sheet. A
        color-mix of a token is allowed. Id selectors such as #reload
        are not colors.

        Returns:
            None. The test fails if a hex color or rgb() function remains.
        """
        text = APP_CSS.read_text(encoding="utf-8")
        self.assertEqual(HEX_COLOR.findall(text), [])
        self.assertNotIn("rgba(", text)
        self.assertNotIn("rgb(", text)

    def test_serato_cue_slot_colors(self) -> None:
        """Keep Mixxx Serato DJ Pro GUI pad colors on --cue-slot-1..8.

        Hex stays in tokens.css. Page chrome does not paint those pads
        with a quoted #rrggbb in ``src/``.
        The assignment is Mixxx kSeratoDJProHotcueColorPalette at
        {0, 2, 12, 3, 6, 15, 9, 14}.

        Returns:
            None. The test fails if a pad color drifts from that palette.
        """
        colors = token_colors(TOKENS.read_text(encoding="utf-8"))
        self.assertEqual(
            [colors[f"--cue-slot-{n}"] for n in range(1, 9)],
            [
                "#c02626",
                "#f8821a",
                "#173ba2",
                "#fac313",
                "#1fad26",
                "#ce359e",
                "#1dbebd",
                "#6823b6",
            ],
        )

    def test_app_js_has_no_hex_colors(self) -> None:
        """Keep page paints in tokens.css.

        Serato color integers such as 0xffffff stay. They are data, not
        paints. MUI's bundle ships its own greys, so ``static/app.js``
        is no longer empty of hex. Quoted #rrggbb in ``src/`` still
        belongs in the stylesheet, except the theme map (a copy of
        those tokens) and Serato cue/loop marker data. The detail
        swatch is a class. BPM in the sticky header is text, not a paint.

        Returns:
            None. The test fails if a paint hex, marginTop, or inline BPM color remains.
        """
        source = src_page_text()
        text = APP_JS.read_text(encoding="utf-8")
        paints: list[str] = []
        for path in sorted(SRC.rglob("*")):
            if path.suffix not in {".ts", ".tsx"}:
                continue
            if ".test." in path.name or ".stories." in path.name:
                continue
            if path.relative_to(SRC).parts[0] == "tests":
                continue
            if path == MUI_THEME:
                continue
            for color in QUOTED_HEX.findall(path.read_text(encoding="utf-8")):
                if color not in SERATO_MARKER_HEX:
                    paints.append(f"{path.relative_to(ROOT)}:{color}")
        self.assertEqual(paints, [])
        self.assertNotIn("marginTop", source)
        self.assertNotIn("style.color", source)
        self.assertIn(
            'className={color ? "detail-swatch" : "detail-swatch detail-swatch-empty"}',
            source,
        )
        self.assertIn('["column.bpm", bpm]', source)
        self.assertIn('"detail-swatch detail-swatch-empty"', text)
        self.assertIn("track-grid", text)
        self.assertIn("rowHeight: 36", text)
        self.assertIn("paddingLeft", source)
        self.assertIn("row.depth * 14", source)

    def test_mui_theme_hex_matches_tokens(self) -> None:
        """Keep COLORWAY_PALETTES in lockstep with tokens.css.

        The theme map copies --color-bg, --color-card, --color-text,
        --color-text-muted, --color-border, --color-primary,
        --color-danger, and --color-on-primary for each colorway.

        Returns:
            None. The test fails if a mapped hex drifts from the sheet.
        """
        css = TOKENS.read_text(encoding="utf-8")
        palettes = theme_palettes(MUI_THEME.read_text(encoding="utf-8"))
        self.assertEqual(set(palettes), {"serato-like", "dark-club", "light", "classic"})
        for colorway, fields in palettes.items():
            tokens = colorway_tokens(css, colorway)
            self.assertEqual(set(fields), set(THEME_TO_TOKEN))
            for field, token in THEME_TO_TOKEN.items():
                self.assertEqual(fields[field], tokens[token], f"{colorway}.{field}")

    def test_palette_aliases_point_at_tokens(self) -> None:
        """Point the old palette names at the token roles.

        app.css no longer stores the hex values. The row height stays a
        literal because Data Grid inlines ROW as 36.

        Returns:
            None. The test fails if an alias or the row comment is missing.
        """
        text = APP_CSS.read_text(encoding="utf-8")
        aliases = {
            "--walnut": "--color-bg",
            "--walnut-lift": "--color-panel",
            "--manila": "--color-card",
            "--manila-deep": "--color-button",
            "--ink": "--color-text",
            "--quiet": "--color-text-muted",
            "--cadmium": "--color-primary",
            "--missing": "--color-danger",
            "--rule": "--color-border",
            "--font": "--font-family",
        }
        for name, token in aliases.items():
            self.assertIn(f"{name}: var({token})", text)
        self.assertIn("--row: 36px; /* must match ROW in app.js */", text)
        source = (ROOT / "src" / "lib" / "state.ts").read_text(encoding="utf-8")
        self.assertIn("export const ROW = 36", source)
        script = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("rowHeight: 36", script)
        self.assertIn("columnHeaderHeight: 36", script)

    def test_react_dce_probe_is_stripped(self) -> None:
        """Strip React's DevTools dead-code probe from the committed bundles.

        React's production entry still contains ``throw new Error("^_^")``
        behind ``process.env.NODE_ENV !== "production"``. React DevTools
        reads that string on ``checkDCE.toString()`` and throws if it
        remains. esbuild ``minifySyntax`` must drop that branch.

        Returns:
            None. The test fails if either bundle still contains the probe.
        """
        for name in ("app.js", "wizard.js"):
            with self.subTest(name=name):
                text = (ROOT / "static" / name).read_text(encoding="utf-8")
                self.assertFalse("^_^" in text, f"{name} still contains React's DCE probe")


def _rules(css: str) -> list[tuple[str, dict[str, str]]]:
    """Split a stylesheet into selector and declaration pairs.

    Args:
        css: Stylesheet text. Comments are ignored. Rules inside an
            at-rule are returned too.

    Returns:
        One entry per selector. Declarations are lower-case property
        names and collapsed values.
    """
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    found: list[tuple[str, dict[str, str]]] = []

    def walk(text: str) -> None:
        index = 0
        while True:
            start = text.find("{", index)
            if start < 0:
                return
            selector = " ".join(text[index:start].split())
            depth = 1
            cursor = start + 1
            while cursor < len(text) and depth:
                if text[cursor] == "{":
                    depth += 1
                elif text[cursor] == "}":
                    depth -= 1
                cursor += 1
            body = text[start + 1 : cursor - 1]
            if selector.startswith("@"):
                walk(body)
            else:
                props: dict[str, str] = {}
                for chunk in body.split(";"):
                    if ":" not in chunk:
                        continue
                    key, value = chunk.split(":", 1)
                    props[key.strip().lower()] = " ".join(value.split())
                for part in selector.split(","):
                    found.append((" ".join(part.split()), props))
            index = cursor

    walk(css)
    return found


_HEX_VALUE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_VAR_VALUE = re.compile(r"^var\(\s*(--[A-Za-z0-9-]+)\s*\)$")
_ALIASES = {
    "--walnut": "--color-bg",
    "--walnut-lift": "--color-panel",
    "--manila": "--color-card",
    "--manila-deep": "--color-button",
    "--ink": "--color-text",
    "--quiet": "--color-text-muted",
    "--cadmium": "--color-primary",
    "--missing": "--color-danger",
    "--rule": "--color-border",
}


def _hex_props(props: dict[str, str]) -> dict[str, str]:
    """Return hex custom properties from one rule.

    Args:
        props: Declaration map from :func:`_rules`.

    Returns:
        Custom property name to lowercase ``#rrggbb``.
    """
    return {name: value.lower() for name, value in props.items() if _HEX_VALUE.match(value)}


def _take_tokens(props: dict[str, str], colors: dict[str, str], pending: dict[str, str]) -> None:
    """Copy custom properties from one rule into resolved or pending maps.

    Args:
        props: Declaration map from :func:`_rules`.
        colors: Hex values already resolved.
        pending: ``var()`` values still to resolve.

    Returns:
        None. Hex overwrites a pending name. A ``var()`` overwrites a hex
        name so a theme can retarget ``--colorway-accent``.
    """
    for name, value in props.items():
        if not name.startswith("--"):
            continue
        value = value.strip()
        if _HEX_VALUE.match(value):
            colors[name] = value.lower()
            pending.pop(name, None)
        else:
            pending[name] = value


def _resolve_pending(colors: dict[str, str], pending: dict[str, str]) -> None:
    """Resolve ``var(--token)`` custom properties against known hex values.

    Args:
        colors: Hex map to extend.
        pending: Names still pointing at another custom property.

    Returns:
        None.
    """
    changed = True
    while changed and pending:
        changed = False
        for name, value in list(pending.items()):
            match = _VAR_VALUE.match(value)
            if match and match.group(1) in colors:
                colors[name] = colors[match.group(1)]
                del pending[name]
                changed = True


def _theme_colors(theme: str | None = None) -> dict[str, str]:
    """Resolve token and alias colors to ``#rrggbb`` for one theme.

    Args:
        theme: A ``data-colorway`` id. None uses ``:root`` only, which is
            Serato-like.

    Returns:
        Custom property name to lowercase hex. Aliases in ``app.css``
        point at the token sheet. Theme blocks overlay ``:root``.
        ``var()`` retargets such as ``--colorway-accent`` are resolved.
    """
    colors: dict[str, str] = {}
    pending: dict[str, str] = {}
    target = f'html[data-colorway="{theme}"]' if theme else ""
    rules = _rules(TOKENS.read_text(encoding="utf-8"))
    for selector, props in rules:
        if selector == ":root":
            _take_tokens(props, colors, pending)
    if target:
        for selector, props in rules:
            if selector == target:
                _take_tokens(props, colors, pending)
    _resolve_pending(colors, pending)
    colors.update(token_colors(APP_CSS.read_text(encoding="utf-8")))
    for name, mapped in _ALIASES.items():
        colors[name] = colors[mapped]
    return colors


def _sheet_colors() -> dict[str, str]:
    """Resolve the default theme tokens to ``#rrggbb``.

    Returns:
        Custom property name to lowercase hex for ``:root``.
    """
    return _theme_colors()


def _paint(value: str, colors: dict[str, str]) -> tuple[float, float, float]:
    """Resolve a CSS color expression to red, green, and blue.

    Args:
        value: A ``var()``, hex color, or ``color-mix`` with transparent.
        colors: Resolved custom properties.

    Returns:
        Channels from 0 to 255. A mix with transparent returns the solid
        color; the caller applies the percentage over a surface.
    """
    value = value.strip()
    mixed = re.search(r"var\(\s*(--[A-Za-z0-9-]+)\)\s*(\d+(?:\.\d+)?)%", value)
    if mixed:
        return _rgb(colors[mixed.group(1)])
    named = re.search(r"var\(\s*(--[A-Za-z0-9-]+)", value)
    if named:
        return _rgb(colors[named.group(1)])
    return _rgb(value)


def _mix_amount(value: str) -> float | None:
    """Return the color-mix percentage as a fraction.

    Args:
        value: Declaration value.

    Returns:
        The fraction, or None when the value is not a mix.
    """
    mixed = re.search(r"(\d+(?:\.\d+)?)%", value)
    if "color-mix" not in value or mixed is None:
        return None
    return float(mixed.group(1)) / 100


def _over(foreground: tuple[float, float, float], background: tuple[float, float, float], alpha: float) -> tuple[float, float, float]:
    """Composite a color over a surface.

    Args:
        foreground: Solid color.
        background: Surface.
        alpha: Fraction of the foreground.

    Returns:
        The painted color.
    """
    return tuple(alpha * foreground[index] + (1 - alpha) * background[index] for index in range(3))


def _length(value: str, colors: dict[str, str]) -> float:
    """Resolve a font size to pixels.

    Args:
        value: A ``px`` length or ``var(--font-…)``.
        colors: Unused except to read the token sheet sizes.

    Returns:
        The size in pixels.
    """
    named = re.search(r"var\(\s*(--[A-Za-z0-9-]+)", value)
    if named:
        token = {
            "--font-display": 56,
            "--font-title": 20,
            "--font-heading": 14,
            "--font-body": 13,
            "--font-caption": 11,
        }[named.group(1)]
        return float(token)
    return float(value.replace("px", "").strip())


def _minimum(size: float, weight: int) -> float:
    """Return the contrast bar for a font size and weight.

    Args:
        size: Font size in pixels.
        weight: CSS font-weight.

    Returns:
        3 for large or bold text, otherwise 4.5. Large text is 24px or
        more, or 18.66px or more at weight 700.
    """
    if size >= 24 or (size >= 18.66 and weight >= 700):
        return 3.0
    return 4.5


# Text painted by app.css. The size and weight are the inherited values
# when the rule itself does not set them. Background names are custom
# properties, plus "hover" for the track-row wash.
_TEXT: tuple[tuple[str, tuple[str, ...], float, int], ...] = (
    ("html", ("--color-card", "--color-selection", "hover", "--color-button"), 15, 400),
    ("body", ("--color-card", "--color-selection", "hover", "--color-button"), 15, 400),
    (".skip-link", ("--color-card",), 15, 400),
    (".rail", ("--color-bg",), 15, 400),
    (".brand p", ("--color-bg",), 14, 400),
    (".generation", ("--color-bg",), 15, 400),
    (".brand .generation-note", ("--color-bg",), 13, 400),
    (".app-bar-generation .generation-note", ("--color-card",), 13, 400),
    (".app-bar-lock", ("--color-warn-bg",), 15, 400),
    (".verdict", ("--color-card",), 13, 400),
    ('.verdict[data-verdict="wont_play"]', ("--color-card",), 13, 400),
    (".stick-dying", ("--color-card",), 13, 700),
    (".rail select", ("--color-bg",), 15, 400),
    (".rail-field input", ("--color-bg",), 15, 400),
    ('#importstick-panel .stats-field input[type="text"]', ("--color-card",), 15, 400),
    ("#importstick-panel .stats-field select", ("--color-card",), 15, 400),
    (".venue-tag", ("--color-bg",), 15, 400),
    (".venue-tag input", ("--color-bg",), 15, 400),
    (".venue-tag select", ("--color-bg",), 15, 400),
    (".venue-tag-actions button", ("--color-bg",), 15, 400),
    (".venue-repeat-field input", ("--color-card",), 15, 400),
    (".view-group-label", ("--color-bg",), 13, 600),
    (".view-switch button", ("--color-bg",), 15, 400),
    (".view-children button", ("--color-card",), 15, 400),
    (".sheet-title", ("--color-card",), 15, 600),
    ('.drawer-nav .view-switch button[aria-selected="true"]', ("--color-selection",), 15, 600),
    ('.drawer-nav .view-children button[aria-selected="true"]', ("--color-selection",), 15, 600),
    (".search-field select", ("--color-card",), 15, 400),
    (".field-edit-count", ("--color-card",), 15, 400),
    (".field-edit select", ("--color-card",), 15, 400),
    ('.field-edit input[type="text"]', ("--color-card",), 15, 400),
    (".field-edit-status", ("--color-card",), 15, 400),
    (".sheet-scope", ("--color-card",), 13, 400),
    (".sort-crates button", ("--color-bg",), 15, 400),
    (".crate-actions button", ("--color-bg",), 15, 400),
    ('.view-switch button[aria-selected="true"]', ("--color-bg",), 15, 400),
    ('.view-children button[aria-selected="true"]', ("--color-card",), 15, 400),
    ('.sort-crates button[aria-pressed="true"]', ("--color-bg",), 15, 400),
    (".rail-foot button", ("--color-bg",), 15, 400),
    (".app-tooltip", ("--color-bg",), 13, 400),
    (".app-tooltip:popover-open", ("--color-bg",), 13, 400),
    (".mode-note", ("--color-bg",), 13, 400),
    (".crate-foot", ("--color-bg",), 13, 400),
    (".crate-row", ("--color-bg", "--color-panel"), 15, 400),
    (".twist", ("--color-bg", "--color-panel"), 15, 400),
    (".twist:hover", ("--color-bg", "--color-panel"), 15, 400),
    (".crate .meta", ("--color-bg", "--color-panel"), 12, 400),
    (".crate .smart", ("--color-bg", "--color-panel"), 12, 400),
    (".pinned-heading", ("--color-bg",), 11, 600),
    (".pinned-row", ("--color-bg", "--color-panel"), 15, 400),
    (".pinned-crate .meta", ("--color-bg", "--color-panel"), 12, 400),
    (".pinned-unpin", ("--color-bg", "--color-panel"), 15, 400),
    (".pinned-unpin:hover", ("--color-bg", "--color-panel"), 15, 400),
    (".search input::placeholder", ("--color-card",), 15, 400),
    (".count", ("--color-card",), 15, 400),
    (".pane-label", ("--color-card",), 11, 400),
    ('.crate-pane[data-focused="true"] .pane-label', ("--color-card",), 11, 400),
    ("#reload", ("--color-card",), 15, 400),
    ("#crate-split", ("--color-card",), 15, 400),
    ("#crate-save-view", ("--color-card",), 15, 400),
    ("#export-m3u", ("--color-card",), 15, 400),
    ("#export-rekordbox", ("--color-card",), 15, 400),
    ("#import-m3u", ("--color-card",), 15, 400),
    ("#gig-refresh", ("--color-card",), 15, 400),
    (".text-button", ("--color-card",), 15, 400),
    (".actions button", ("--color-card",), 15, 400),
    (".rekordbox-option", ("--color-card",), 15, 400),
    (".rekordbox-previous", ("--color-card",), 15, 400),
    (".rekordbox-help", ("--color-card",), 11, 400),
    (".notice", ("--color-card",), 15, 400),
    (".list .MuiDataGrid-root", ("--color-card", "--color-selection", "hover"), 15, 400),
    (".list .MuiDataGrid-columnHeaders", ("--color-card",), 15, 400),
    (".list .MuiDataGrid-columnHeader--sorted", ("--color-card",), 15, 400),
    (".cell.num", ("--color-card", "--color-selection", "hover"), 15, 400),
    (".missing-word", ("--color-card", "--color-selection", "hover"), 15, 400),
    (".offline-word", ("--color-card", "--color-selection", "hover"), 15, 400),
    (".prepped-mark", ("--color-card", "--color-selection", "hover"), 12, 400),
    (".played-tonight-mark", ("--color-card", "--color-selection", "hover"), 12, 400),
    (".played-tonight-button", ("--color-card", "--color-selection", "hover"), 12, 400),
    (".unplayable-word", ("--color-card", "--color-selection", "hover"), 15, 400),
    (".empty-list", ("--color-card",), 15, 400),
    (".detail-empty", ("--color-card",), 15, 400),
    (".detail-error", ("--color-card",), 15, 400),
    (".gig-verdict.not-ready", ("--color-card",), 18, 600),
    (".gig-update-line.not-cleared", ("--color-card",), 15, 400),
    (".gig-update-fresh", ("--color-card",), 15, 400),
    (".gig-update-links a", ("--color-card",), 15, 400),
    ("a.gig-update-links", ("--color-card",), 15, 400),
    (".detail-kicker", ("--color-card",), 15, 400),
    (".detail-kicker.warn", ("--color-card",), 15, 400),
    (".deck .bpm", ("--color-card",), 28, 500),
    (".deck span", ("--color-card",), 13, 400),
    (".field .label", ("--color-card",), 15, 400),
    (".field .column", ("--color-card",), 12, 400),
    (".marker-slot", ("--color-card",), 13, 400),
    (".cue-diff-arrow", ("--color-card",), 13, 400),
    (".rules", ("--color-card",), 13, 400),
    (".rules strong", ("--color-card",), 13, 500),
    (".related-meta", ("--color-card",), 15, 400),
    (".related-note", ("--color-card",), 15, 400),
    (".lock-note", ("--color-card",), 15, 400),
    (".editor label", ("--color-card",), 13, 400),
    ("dialog", ("--color-card",), 15, 400),
    ("[data-shared-dialog] .MuiDialog-paper", ("--color-card",), 15, 400),
    (".shortcut-table thead th", ("--color-card",), 11, 600),
    (".stats-table thead th", ("--color-card",), 11, 600),
    ("#quick-open-query", ("--color-card",), 15, 400),
    (".quick-open-option", ("--color-card", "--color-selection"), 15, 400),
    (".update-banner", ("--color-selection",), 15, 400),
    (".quick-open-kind", ("--color-button",), 11, 600),
    (".quick-open-detail", ("--color-card", "--color-selection"), 11, 400),
    (".dialog-note", ("--color-card",), 15, 400),
    (".auto-cues-times", ("--color-card",), 15, 400),
    (".dialog-status", ("--color-card",), 15, 400),
    (".about-version", ("--color-card",), 13, 400),
    ("#consent-decline", ("--color-text",), 15, 400),
    ("#settings-close", ("--color-text",), 15, 400),
    ("#consent-accept", ("--color-card",), 15, 400),
    ("#open-logs", ("--color-card",), 15, 400),
    ("#copy-logs", ("--color-card",), 15, 400),
    ("#copy-version", ("--color-card",), 15, 400),
    ("#rekordbox-download", ("--color-text",), 15, 400),
    ("#rekordbox-download-changes", ("--color-text",), 15, 400),
    ("#rekordbox-cancel", ("--color-card",), 15, 400),
    (".merge-meta", ("--color-card",), 15, 400),
    (".merge-warning", ("--color-card",), 15, 400),
    ("#merge-cancel", ("--color-card",), 15, 400),
    ("#merge-confirm.danger", ("--color-danger",), 15, 400),
    (".log-fallback", ("--color-card",), 15, 400),
    (".files-match-detail", ("--color-card", "--color-selection"), 11, 400),
    (".files-badge", ("--color-card",), 13, 400),
    (".files-root-detail", ("--color-card",), 13, 400),
    (".files-row.is-missing .files-icon", ("--color-card", "--color-selection"), 20, 400),
    (".files-row.is-missing .files-root-label", ("--color-card", "--color-selection"), 15, 600),
    (".files-row.is-missing .files-root-detail", ("--color-card", "--color-selection"), 13, 400),
    (".files-kind", ("--color-card",), 13, 400),
    (".files-empty", ("--color-card",), 15, 400),
    (".files-empty-state p", ("--color-card",), 13, 400),
    (".files-elsewhere", ("--color-card",), 13, 400),
    (".files-sep", ("--color-card",), 15, 400),
    (".files-icon", ("--color-card", "--color-selection"), 20, 400),
    (".files-primary", ("--color-primary",), 20, 700),
    ("#files-confirm.danger", ("--color-danger",), 15, 400),
    (".wizard-step", ("--color-card",), 14, 500),
    (".wizard-status.is-blocked", ("--color-warn-bg",), 15, 400),
    (".operations-alert", ("--color-warn-bg",), 15, 400),
    (".wizard-status.is-saved", ("--color-safe-bg",), 15, 400),
    (".wizard-choice", ("--color-card",), 15, 400),
    (".wizard-quiet", ("--color-card",), 15, 400),
    ("#wizard-primary", ("--color-primary",), 20, 700),
    ("#wizard-folder-use", ("--color-text",), 15, 400),
    (".wizard-folder", ("--color-button",), 15, 400),
    (".player-title", ("--color-card",), 14, 600),
    (".player-artist", ("--color-card",), 13, 400),
    (".player-status", ("--color-card",), 13, 400),
    (".player-toggle", ("--color-card",), 13, 600),
    (".waveform-reading", ("--color-bg",), 11, 400),
    (".waveform-note", ("--color-card",), 13, 400),
    (".waveform-zoom-button", ("--color-card",), 14, 600),
    (".player-time", ("--color-card",), 13, 400),
    (".player-volume", ("--color-card",), 11, 400),
    (".detail-play", ("--color-card",), 13, 600),
    (".detail .detail-head .artist", ("--color-card",), 13, 400),
    (".detail-album", ("--color-card",), 13, 400),
    ('.detail-chip[aria-current="true"]', ("--color-primary",), 20, 700),
    (".detail-empty-line", ("--color-card",), 13, 400),
)

# Large or inherited text whose color comes from an ancestor rule.
_INHERITED: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (".brand h1", ".rail", ("--color-bg",)),
    (".detail h2", "body", ("--color-card",)),
    (".deck strong", "body", ("--color-card",)),
    ("dialog h2", "dialog", ("--color-card",)),
    (".group h3", "body", ("--color-card",)),
)

# Focus rings are offset by 2px, so they sit on the surface around the
# control: walnut, the crate row, the manila sheet, a selected row, and
# a hovered row. Filled buttons sit on the sheet, so their ring is on
# the card rather than on the fill.
_FOCUS_SURFACES = ("--color-bg", "--color-panel", "--color-card", "--color-selection", "hover")

# Decorative hairlines, exempt under WCAG 1.4.11. They are not the only
# thing that identifies a control. --color-border on the manila card stays
# as it is. Input and select underlines are not in this list: they are the
# only edge of those controls and use --color-control-edge.
#
# --color-border on --color-card:
#   .detail border-left, and border-top in the narrow layout
#   .list .MuiDataGrid-columnHeaders border-bottom
#   .list .MuiDataGrid-footerContainer border-top
#   .health-accordion.MuiAccordion-root border
#   .crate-panes.split #crate-pane-a border-right
#   .field border-top
#   .marker and .copy-row border-top
#   .related-row border-top
#   dialog border
#   #merge-dialog fieldset border
#   .log-fallback border
#   .files-row border-top
#   .files-actions border-top
# .swatch inset shadow: a 1px hairline of --color-shadow at 18% on a
# data-driven swatch, not a control boundary.
_DECORATIVE = {
    ".pinned-crates",
    ".app-bar-space select",
    ".drawer-foot .rail-foot",
    ".browser-actions button",
    ".browser-actions button:hover:not(:disabled)",
    '.browser-actions button[aria-pressed="true"]',
    ".detail",
    ".list .MuiDataGrid-columnHeaders",
    ".list .MuiDataGrid-footerContainer",
    ".health-accordion.MuiAccordion-root",
    ".crate-panes.split #crate-pane-a",
    ".field",
    ".marker",
    ".copy-row",
    ".related-row",
    "dialog",
    "[data-shared-dialog] .MuiDialog-paper",
    "#merge-dialog fieldset",
    ".log-fallback",
    ".files-row",
    ".files-actions",
    ".snapshot-card",
    ".shortcut-table th",
    ".shortcut-table td",
    ".stats-table th",
    ".stats-table td",
    ".swatch",
    ".player-bar",
    ".app-bar-generation .generation-note",
    ".operations",
    ".view-children",
    ".sheet-chrome",
    ".detail-card",
    ".detail-chip",
    ".detail-swatch-empty",
    ".cue-edit-row[data-swap=\"true\"]",
    ".cue-editor-pending",
    # The prepped chip border is a 1px frame. The words name the state.
    ".prepped-mark",
    # Played tonight uses that same 1px frame. The words name the mark.
    ".played-tonight-mark",
    ".played-tonight-button",
}

# The only visible edge of these fields. Card surfaces use the sheet.
# The rail fields sit on walnut.
_CONTROL_EDGE = (
    (".search input", "--color-card", "border"),
    (".search-field select", "--color-card", "border"),
    (".field-edit select", "--color-card", "border"),
    ('.field-edit input[type="text"]', "--color-card", "border"),
    (".rail select", "--color-bg", "border-bottom"),
    (".rail-field input", "--color-bg", "border-bottom"),
    ('#importstick-panel .stats-field input[type="text"]', "--color-card", "border"),
    ("#importstick-panel .stats-field select", "--color-card", "border"),
    ("#importstick-panel .browser-bar button", "--color-card", "border"),
    (".venue-tag input", "--color-bg", "border"),
    (".venue-tag select", "--color-bg", "border"),
    (".venue-tag-actions button", "--color-bg", "border"),
    (".venue-repeat-field input", "--color-card", "border"),
    (".rekordbox-option select", "--color-card", "border-bottom"),
    (".rekordbox-previous input", "--color-card", "border-bottom"),
    (".editor input", "--color-card", "border-bottom"),
    (".editor select", "--color-card", "border-bottom"),
    (".editor textarea", "--color-card", "border-bottom"),
    (".related-search input", "--color-card", "border-bottom"),
    (".related-form input", "--color-card", "border-bottom"),
    (".related-form select", "--color-card", "border-bottom"),
    (".files-field input", "--color-card", "border-bottom"),
    (".preset-field input", "--color-card", "border-bottom"),
    (".preset-field select", "--color-card", "border-bottom"),
    (".preset-rule-row select", "--color-card", "border-bottom"),
    (".preset-rule-row input", "--color-card", "border-bottom"),
    (".preset-rule-conjunction", "--color-card", "border-bottom"),
    (".preset-rule-group", "--color-card", "border-left"),
    ("#quick-open-query", "--color-card", "border"),
    (".shortcut-table kbd", "--color-card", "border"),
    (".row-play", "--color-card", "border"),
    ("dialog .settings-field select", "--color-card", "border"),
    (".rule-edit textarea", "--color-card", "border"),
    (".wizard-folder", "--color-card", "border"),
    (".app-tooltip", "--color-bg", "border"),
    (".app-tooltip:popover-open", "--color-bg", "border"),
)


_THEMES = ("serato-like", "dark-club", "light", "classic")


class ContrastTests(unittest.TestCase):
    """Measure every token pair the page paints."""

    def setUp(self) -> None:
        """Read the stylesheets and resolve their colors.

        Returns:
            None.
        """
        self.colors = _sheet_colors()
        self.app_rules = _rules(APP_CSS.read_text(encoding="utf-8"))
        self.token_rules = _rules(TOKENS.read_text(encoding="utf-8"))

    def _rule(self, selector: str, rules: list[tuple[str, dict[str, str]]] | None = None) -> dict[str, str]:
        """Return the declarations of one selector.

        Args:
            selector: A single selector, not a comma group.
            rules: Rules to search. Defaults to ``app.css``.

        Returns:
            The declaration map.

        Raises:
            AssertionError: If the selector is not in the stylesheet.
        """
        source = self.app_rules if rules is None else rules
        merged: dict[str, str] = {}
        found = False
        for name, props in source:
            if name == selector:
                merged.update(props)
                found = True
        if not found:
            raise AssertionError(f"{selector} is not in the stylesheet")
        return merged

    def _surface(self, name: str) -> tuple[float, float, float]:
        """Resolve a background name to channels.

        Args:
            name: A custom property, or ``hover`` for the track-row wash.

        Returns:
            Red, green, and blue.
        """
        if name == "hover":
            return _over(_paint("var(--cadmium)", self.colors), _rgb(self.colors["--color-card"]), 0.06)
        return _rgb(self.colors[name])

    def test_rendered_text_and_controls(self) -> None:
        """Require 4.5:1 for text and 3:1 for large text, borders, and focus.

        The pairs are the selectors in ``app.css`` plus the preview pill.
        Body text needs 4.5:1. Text at 24px or more, or at 18.66px or
        more and weight 700, needs 3:1. Focus rings and input or control
        borders need 3:1. The comparison uses the unrounded ratio.
        Decorative hairlines are listed above and are not measured.

        BPM is 28px at weight 500, so it is large text. Cadmium already
        clears 3:1 on the card and on the selection bar, so the accent
        is unchanged.

        Returns:
            None. The test fails if a painted pair misses its bar or a
            color in the stylesheet is not classified.
        """
        classified = {selector for selector, _, _, _ in _TEXT}
        painted = {
            selector
            for selector, props in self.app_rules
            if "color" in props and props["color"] not in {"inherit", "currentColor"}
        }
        self.assertEqual(painted - classified, set(), "text colors missing from the contrast list")
        self.assertEqual(classified - painted, set(), "contrast list names a selector that sets no color")

        for theme in _THEMES:
            with self.subTest(theme=theme):
                self.theme = theme
                self.colors = _theme_colors(theme)
                self._assert_painted_pairs()

        bordered = {
            selector
            for selector, props in self.app_rules
            if any(
                key in props and ("var(" in props[key] or "color-mix" in props[key])
                for key in ("border", "border-top", "border-bottom", "border-left", "border-right", "border-color", "box-shadow", "outline")
            )
        }
        checked_borders = _DECORATIVE | {
            "button:focus-visible",
            "input:focus-visible",
            "select:focus-visible",
            "textarea:focus-visible",
            "a:focus-visible",
            ".list:focus-visible",
            ".files-list:focus-visible",
            ".crate:focus-visible",
            ".twist:focus-visible",
            ".splitter:focus-visible",
            ".files-open:focus-visible",
            ".files-kind:focus-visible",
            ".files-file input:focus-visible",
            ".files-crumb:focus-visible",
            ".files-elsewhere:focus-visible",
            ".files-portable:focus-visible",
            '.crate-row:has(.crate[aria-selected="true"])',
            '.pinned-row:has(.pinned-crate[aria-current="true"])',
            ".list .MuiDataGrid-row.Mui-selected",
            '.list .MuiDataGrid-row[aria-selected="true"]',
            ".crate-row.holds-selection",
            ".rail",
            '.drawer-nav .view-switch button[aria-selected="true"]',
            '.drawer-nav .view-children button[aria-selected="true"]',
            "#consent-accept",
            "#open-logs",
            "#copy-logs",
            "#copy-version",
            "#rekordbox-cancel",
            "#merge-cancel",
            ".wizard-choice",
            ".quick-open-option.is-active",
            ".player-toggle",
            ".waveform-zoom-button",
            ".waveform-overview:focus-visible",
            ".prepped-mark:focus-visible",
            ".played-tonight-mark:focus-visible",
            ".played-tonight-button:focus-visible",
            ".unplayable-word:focus-visible",
            "#portable-view-verdict:focus-visible",
            ".detail-play",
            ".detail-chip:focus-visible",
            ".detail-card-toggle:focus-visible",
            ".operations-alert",
            ".app-bar-lock",
            ".player-cue-pad-lit",
            '.genre-family[data-drop="on"]',
        } | {selector for selector, _, _ in _CONTROL_EDGE}
        self.assertEqual(bordered - checked_borders, set(), "borders missing from the contrast list")
        self.assertEqual(checked_borders - bordered, set(), "contrast list names a border that is not painted")

    def _assert_painted_pairs(self) -> None:
        """Measure text, focus, control edges, and the lit cue pad.

        The lit pad's outer ring is ``--color-text`` on the MUI AppBar.
        ``self.theme`` names that colorway.

        Returns:
            None. The test fails if a painted pair misses its bar.
        """
        for selector, backgrounds, size, weight in _TEXT:
            props = self._rule(selector)
            if "font-size" in props:
                size = _length(props["font-size"], self.colors)
            if "font-weight" in props:
                weight = int(float(props["font-weight"]))
            foreground = _paint(props["color"], self.colors)
            bar = _minimum(size, weight)
            for background_name in backgrounds:
                ratio = contrast(foreground, self._surface(background_name))
                self.assertGreaterEqual(
                    ratio,
                    bar,
                    f"{selector} on {background_name} is {ratio:.2f}:1, needs {bar}:1",
                )

        for selector, color_selector, backgrounds in _INHERITED:
            props = self._rule(selector)
            size = _length(props["font-size"], self.colors)
            weight = int(float(props.get("font-weight", "400")))
            foreground = _paint(self._rule(color_selector)["color"], self.colors)
            bar = _minimum(size, weight)
            for background_name in backgrounds:
                ratio = contrast(foreground, self._surface(background_name))
                self.assertGreaterEqual(
                    ratio,
                    bar,
                    f"{selector} on {background_name} is {ratio:.2f}:1, needs {bar}:1",
                )

        outline = self._rule("button:focus-visible")
        ring = _paint(outline["outline"], self.colors)
        heading_focus = self._rule("#wizard-title:focus")
        self.assertEqual(heading_focus.get("outline"), "none")
        for background_name in _FOCUS_SURFACES:
            ratio = contrast(ring, self._surface(background_name))
            self.assertGreaterEqual(ratio, 3, f"focus on {background_name} is {ratio:.2f}:1")

        solid_bars = (
            (".crate-row:has(.crate[aria-selected=\"true\"])", "--color-panel"),
            ('.pinned-row:has(.pinned-crate[aria-current="true"])', "--color-panel"),
            ('.list .MuiDataGrid-row[aria-selected="true"]', "--color-selection"),
        )
        rail_mark = _paint(self._rule(".rail")["box-shadow"], self.colors)
        rail_ratio = contrast(rail_mark, self._surface("--color-bg"))
        self.assertGreaterEqual(rail_ratio, 3, f".rail colorway stripe is {rail_ratio:.2f}:1")

        for selector, background_name in solid_bars:
            ink = _paint(self._rule(selector)["box-shadow"], self.colors)
            ratio = contrast(ink, self._surface(background_name))
            self.assertGreaterEqual(ratio, 3, f"{selector} is {ratio:.2f}:1")

        holds = self._rule(".crate-row.holds-selection")["box-shadow"]
        alpha = _mix_amount(holds)
        self.assertIsNotNone(alpha)
        mark = _paint(holds, self.colors)
        for background_name in ("--color-bg", "--color-panel"):
            surface = self._surface(background_name)
            ratio = contrast(_over(mark, surface, alpha or 0), surface)
            self.assertGreaterEqual(ratio, 3, f"holds-selection on {background_name} is {ratio:.2f}:1")

        for selector in ("#consent-accept", "#open-logs", "#copy-logs", "#copy-version", "#rekordbox-cancel", "#merge-cancel", ".wizard-choice", ".player-toggle", ".waveform-zoom-button", ".detail-play"):
            border = _paint(self._rule(selector)["border"], self.colors)
            ratio = contrast(border, self._surface("--color-card"))
            self.assertGreaterEqual(ratio, 3, f"{selector} border is {ratio:.2f}:1")
        alert_border = _paint(self._rule(".operations-alert")["border"], self.colors)
        alert_ratio = contrast(alert_border, self._surface("--color-warn-bg"))
        self.assertGreaterEqual(alert_ratio, 3, f".operations-alert border is {alert_ratio:.2f}:1")
        lock_border = _paint(self._rule(".app-bar-lock")["border-bottom"], self.colors)
        lock_ratio = contrast(lock_border, self._surface("--color-warn-bg"))
        self.assertGreaterEqual(lock_ratio, 3, f".app-bar-lock border is {lock_ratio:.2f}:1")
        # The outer ring is the second shadow. It sits on the MUI AppBar
        # (grey 900 in dark mode, grey 100 in light mode), not on the page
        # background. The first shadow is a 1px gap in the page background
        # so the ring stays off the pad fill.
        lit_shadow = self._rule(".player-cue-pad-lit")["box-shadow"]
        lit_vars = re.findall(r"var\(\s*(--[A-Za-z0-9-]+)", lit_shadow)
        self.assertEqual(lit_vars, ["--color-bg", "--color-text"])
        app_bar = "#212121" if self.theme in {"serato-like", "dark-club"} else "#f5f5f5"
        lit_ratio = contrast(self.colors["--color-text"], app_bar)
        self.assertGreaterEqual(lit_ratio, 3, f".player-cue-pad-lit ring on the AppBar is {lit_ratio:.2f}:1")
        drop_ring = _paint(self._rule('.genre-family[data-drop="on"]')["outline"], self.colors)
        drop_ratio = contrast(drop_ring, self._surface("--color-card"))
        self.assertGreaterEqual(drop_ratio, 3, f"genre-family drop ring on the sheet is {drop_ratio:.2f}:1")
        active_mark = _paint(self._rule(".quick-open-option.is-active")["border-left"], self.colors)
        for background_name in ("--color-card", "--color-selection"):
            ratio = contrast(active_mark, self._surface(background_name))
            self.assertGreaterEqual(ratio, 3, f"quick-open selection on {background_name} is {ratio:.2f}:1")

        for selector, background_name, prop in _CONTROL_EDGE:
            value = self._rule(selector)[prop]
            self.assertIn("var(--color-control-edge)", value)
            ratio = contrast(_paint(value, self.colors), self._surface(background_name))
            self.assertGreaterEqual(ratio, 3, f"{selector} edge is {ratio:.2f}:1")

        pill = {selector: props for selector, props in self.token_rules}
        pill_pairs = (
            (".pill-preview", "--color-safe-bg", "color", 4.5),
            (".pill-preview", "--color-safe-bg", "border", 3),
            (".pill-preview.warn", "--color-warn-bg", "color", 4.5),
            (".pill-preview.warn", "--color-warn-bg", "border-color", 3),
            (".pill-preview.danger", "--color-card", "color", 4.5),
            (".pill-preview.danger", "--color-card", "border-color", 3),
        )
        for selector, background_name, prop, bar in pill_pairs:
            ratio = contrast(_paint(pill[selector][prop], self.colors), self._surface(background_name))
            self.assertGreaterEqual(ratio, bar, f"{selector} {prop} is {ratio:.2f}:1")

    def test_theme_token_values(self) -> None:
        """Keep four named themes. :root is Serato-like. Classic is walnut.

        Returns:
            None. The test fails if a role color or a theme block is missing.
        """
        serato = _theme_colors("serato-like")
        self.assertEqual(serato["--color-bg"], "#111111")
        self.assertEqual(serato["--color-card"], "#242424")
        self.assertEqual(serato["--color-text"], "#f0f0f0")
        self.assertEqual(serato["--color-primary"], "#ff6a00")
        self.assertEqual(serato["--color-rail-text"], "#f0f0f0")
        classic = _theme_colors("classic")
        self.assertEqual(
            {name: classic[name] for name in (
                "--color-bg",
                "--color-panel",
                "--color-card",
                "--color-button",
                "--color-text",
                "--color-text-muted",
                "--color-border",
                "--color-primary",
                "--color-danger",
                "--color-rail-text",
            )},
            {
                "--color-bg": "#231910",
                "--color-panel": "#32261c",
                "--color-card": "#f3ecdf",
                "--color-button": "#e7ddcc",
                "--color-text": "#1b140e",
                "--color-text-muted": "#6a6057",
                "--color-border": "#d9cfbf",
                "--color-primary": "#e23b16",
                "--color-danger": "#a33a32",
                "--color-rail-text": "#f3ecdf",
            },
        )
        sheet = TOKENS.read_text(encoding="utf-8")
        for theme in _THEMES:
            self.assertIn(f'html[data-colorway="{theme}"]', sheet)
        self.assertIn("Green = safe/undoable", sheet)
        self.assertIn("Amber = heads-up", sheet)
        self.assertIn("Red = data leaves the library", sheet)
        self.assertIn(".pill-preview", sheet)
        self.assertNotIn("#0d0f14", sheet)


if __name__ == "__main__":
    unittest.main()
